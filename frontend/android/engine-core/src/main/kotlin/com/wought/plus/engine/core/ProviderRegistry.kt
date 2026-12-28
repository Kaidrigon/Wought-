package com.wought.plus.engine.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

/**
 * Thread-safe, lazy native provider registry implementing:
 * - Lazy initialization (providers instantiate only on first use)
 * - In-memory native session store keeping upstream headers strictly native-side
 * - Strict sub/dub preservation
 * - Bounded fallback across healthy providers
 * - Request cancellation by `requestId`
 */
class ProviderRegistry(
    val healthTracker: ProviderHealthTracker = ProviderHealthTracker(),
    private val maxStoredSources: Int = 256,
) {
    private data class Entry(
        val providerId: String,
        val displayName: String,
        val capabilities: ProviderCapabilities,
        val enabled: Boolean,
        val providerGroup: String,
        val factory: () -> NativeStreamProvider,
    )

    private val entries = ConcurrentHashMap<String, Entry>()
    private val instances = ConcurrentHashMap<String, NativeStreamProvider>()
    private val activeJobs = ConcurrentHashMap<String, Job>()
    private val internalSources = LinkedHashMap<String, InternalResolvedSource>(64, 0.75f, true)
    private val sourceLock = Any()
    private val sourceCounter = AtomicInteger(1)

    fun register(
        providerId: String,
        displayName: String,
        capabilities: ProviderCapabilities,
        enabled: Boolean = true,
        providerGroup: String = "native",
        factory: () -> NativeStreamProvider,
    ) {
        val key = providerId.trim().lowercase()
        require(key.isNotEmpty()) { "providerId cannot be blank" }
        require(!entries.containsKey(key)) { "Provider '$key' is already registered" }
        entries[key] = Entry(key, displayName, capabilities, enabled, providerGroup, factory)
    }

    fun isInitialized(providerId: String): Boolean =
        instances.containsKey(providerId.trim().lowercase())

    fun listProviders(includeDisabled: Boolean = false): List<ProviderDescriptor> {
        return entries.values
            .sortedBy { it.providerId }
            .filter { includeDisabled || it.enabled }
            .map { entry ->
                val (health, failures, cooldown) = healthTracker.snapshot(entry.providerId, entry.enabled)
                ProviderDescriptor(
                    providerId = entry.providerId,
                    displayName = entry.displayName,
                    executionTier = "native",
                    providerGroup = entry.providerGroup,
                    enabled = entry.enabled,
                    capabilities = entry.capabilities,
                    health = health,
                    consecutiveFailures = failures,
                    cooldownUntilUtc = cooldown,
                )
            }
    }

    fun getProvider(providerId: String): NativeStreamProvider {
        val key = providerId.trim().lowercase()
        val entry = entries[key]
            ?: throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_HEALTH,
                    code = EngineErrorCode.NOT_FOUND,
                    message = "Provider '$key' is not registered.",
                    providerId = key,
                )
            )
        if (!entry.enabled) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_HEALTH,
                    code = EngineErrorCode.DISABLED,
                    message = "Provider '$key' is disabled.",
                    providerId = key,
                )
            )
        }
        return instances.computeIfAbsent(key) { entry.factory() }
    }

    fun getInternalSource(sourceId: String): InternalResolvedSource? =
        synchronized(sourceLock) { internalSources[sourceId] }

    private fun storeInternalSource(source: InternalResolvedSource): InternalResolvedSource {
        val scopedId = "${source.publicSource.sourceId}::${sourceCounter.getAndIncrement()}"
        val publicWithScopedId = source.publicSource.copy(
            sourceId = scopedId,
            headerInfo = PlaybackHeaderDescriptor(
                hasEngineManagedHeaders = source.upstreamHeaders.isNotEmpty() ||
                    source.subtitleHeaders.isNotEmpty(),
            ),
        )
        val stored = source.copy(publicSource = publicWithScopedId)
        synchronized(sourceLock) {
            internalSources[scopedId] = stored
            while (internalSources.size > maxStoredSources) {
                val eldest = internalSources.entries.iterator().next().key
                internalSources.remove(eldest)
            }
        }
        return stored
    }

    fun cancel(requestId: String): Boolean {
        val job = activeJobs.remove(requestId) ?: return false
        job.cancel()
        return true
    }

    suspend fun resolveStreams(request: ResolveStreamsRequest): EngineResult<ResolveStreamsResponse> {
        val job = Job()
        activeJobs[request.requestId] = job
        return try {
            withContext(job) {
                coroutineScope {
                    executeResolve(request)
                }
            }
        } catch (_: CancellationException) {
            EngineResult.Err(
                requestId = request.requestId,
                correlationId = request.correlationId,
                error = EngineError.create(
                    scope = FailureScope.CANCELLED,
                    code = EngineErrorCode.CANCELLED,
                    message = "Stream resolution cancelled.",
                ),
            )
        } finally {
            activeJobs.remove(request.requestId, job)
        }
    }

    private suspend fun executeResolve(request: ResolveStreamsRequest): EngineResult<ResolveStreamsResponse> {
        val candidates = selectOrderedProviders(request)
            .take(request.policy.maxProviderAttempts.coerceAtLeast(1))

        if (candidates.isEmpty()) {
            return EngineResult.Err(
                requestId = request.requestId,
                correlationId = request.correlationId,
                error = EngineError.create(
                    scope = FailureScope.PROVIDER_HEALTH,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "No compatible native providers are available for this title.",
                ),
            )
        }

        val attempted = mutableListOf<String>()
        val warnings = mutableListOf<String>()
        var lastError: EngineError? = null

        for (entry in candidates) {
            attempted.add(entry.providerId)
            try {
                val provider = getProvider(entry.providerId)
                val rawSources = provider.resolveStreams(request.identity, request.audio)

                // Strict audio mode preservation: NEVER silently switch sub <-> dub.
                val matching = rawSources.filter { it.publicSource.audio == request.audio }
                if (matching.isEmpty()) {
                    lastError = EngineError.create(
                        scope = FailureScope.SOURCE,
                        code = EngineErrorCode.NO_SOURCE,
                        message = "No ${request.audio.wire} sources returned by ${entry.displayName}.",
                        providerId = entry.providerId,
                    )
                    warnings.add("${entry.displayName}: no ${request.audio.wire} source available.")
                    continue
                }

                healthTracker.recordSuccess(entry.providerId)
                val stored = matching
                    .take(request.policy.maxSourcesPerProvider.coerceAtLeast(1))
                    .map(::storeInternalSource)
                    .map { it.publicSource }

                return EngineResult.Ok(
                    requestId = request.requestId,
                    correlationId = request.correlationId,
                    data = ResolveStreamsResponse(
                        selected = stored.first(),
                        candidates = stored,
                        attemptedProviders = attempted,
                        warnings = warnings,
                    ),
                )
            } catch (ce: CancellationException) {
                throw ce
            } catch (ee: EngineException) {
                healthTracker.recordError(entry.providerId, ee.error)
                lastError = ee.error
                warnings.add("${entry.displayName}: ${ee.error.message}")
            } catch (ex: Exception) {
                val err = EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INTERNAL,
                    message = ex.message ?: "Unexpected error in ${entry.displayName}.",
                    providerId = entry.providerId,
                )
                healthTracker.recordError(entry.providerId, err)
                lastError = err
                warnings.add("${entry.displayName}: ${err.message}")
            }
        }

        return EngineResult.Err(
            requestId = request.requestId,
            correlationId = request.correlationId,
            error = lastError ?: EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NO_SOURCE,
                message = "No compatible sources found.",
            ),
        )
    }

    private fun selectOrderedProviders(request: ResolveStreamsRequest): List<Entry> {
        val eligible = entries.values.filter { entry ->
            entry.enabled &&
                !healthTracker.isCoolingDown(entry.providerId) &&
                when (request.identity.mediaSource) {
                    MediaSourceKind.ANIME -> entry.capabilities.anime
                    MediaSourceKind.CINEMA ->
                        if (request.identity.mediaType == MediaKind.MOVIE) entry.capabilities.movies
                        else entry.capabilities.tv
                } &&
                (request.audio != AudioMode.DUB || entry.capabilities.dub)
        }
        val preferred = request.preferredProviderId?.trim()?.lowercase()
        return eligible.sortedWith(
            compareByDescending<Entry> { it.providerId == preferred }
                .thenBy { it.providerId }
        )
    }

    fun closeAll() {
        instances.values.forEach { runCatching { it.close() } }
        instances.clear()
        synchronized(sourceLock) { internalSources.clear() }
    }
}
