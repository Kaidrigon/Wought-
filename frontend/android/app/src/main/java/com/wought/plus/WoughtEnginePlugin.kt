package com.wought.plus

import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.wought.plus.engine.anifam.AniFamConfig
import com.wought.plus.engine.anifam.AniFamProvider
import com.wought.plus.engine.animeheaven.AnimeHeavenConfig
import com.wought.plus.engine.animeheaven.AnimeHeavenProvider
import com.wought.plus.engine.anizone.AniZoneConfig
import com.wought.plus.engine.anizone.AniZoneProvider
import com.wought.plus.engine.bridge.EngineBridgeSerializer
import com.wought.plus.engine.core.ENGINE_CONTRACT_VERSION
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.ProviderRegistry
import com.wought.plus.engine.kaa.KaaConfig
import com.wought.plus.engine.kaa.KaaProvider
import com.wought.plus.engine.net.SharedHttpClient
import com.wought.plus.engine.player.Media3PlaybackActivity
import com.wought.plus.engine.player.Media3PlaybackBus
import com.wought.plus.engine.player.WoughtPlayerLaunchConfig
import com.wought.plus.engine.player.WoughtPlayerOverlay
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Capacitor 8 plugin bridging React (`AndroidNativeEngineClient`) to the shared
 * Kotlin native streaming engine (`engine-core`, `engine-net`, `provider-anifam`,
 * `player-media3`).
 *
 * Strictly device-side: zero Render or Vercel streaming/proxy calls.
 * Upstream headers and cookies remain inside Kotlin and never cross to JS.
 */
@CapacitorPlugin(name = "WoughtEngine")
class WoughtEnginePlugin : Plugin(), Media3PlaybackBus.Listener {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var httpClient: SharedHttpClient
    private lateinit var registry: ProviderRegistry
    private var activeOverlay: WoughtPlayerOverlay? = null

    override fun load() {
        httpClient = SharedHttpClient()
        registry = ProviderRegistry()
        registry.register(
            providerId = AniFamConfig.PROVIDER_ID,
            displayName = AniFamConfig.DISPLAY_NAME,
            capabilities = AniFamProvider.CAPABILITIES,
            enabled = true,
            providerGroup = "native",
            factory = { AniFamProvider(httpClient) },
        )
        registry.register(
            providerId = KaaConfig.PROVIDER_ID,
            displayName = KaaConfig.DISPLAY_NAME,
            capabilities = KaaProvider.CAPABILITIES,
            enabled = true,
            providerGroup = "anivexa",
            factory = { KaaProvider(httpClient) },
        )
        registry.register(
            providerId = AniZoneConfig.PROVIDER_ID,
            displayName = AniZoneConfig.DISPLAY_NAME,
            capabilities = AniZoneProvider.CAPABILITIES,
            enabled = true,
            providerGroup = "anivexa",
            factory = { AniZoneProvider(httpClient) },
        )
        registry.register(
            providerId = AnimeHeavenConfig.PROVIDER_ID,
            displayName = AnimeHeavenConfig.DISPLAY_NAME,
            capabilities = AnimeHeavenProvider.CAPABILITIES,
            enabled = true,
            providerGroup = "anivexa",
            factory = { AnimeHeavenProvider(httpClient) },
        )
        Media3PlaybackBus.addListener(this)
    }

    override fun onPlaybackEvent(event: Media3PlaybackBus.PlaybackEventPayload) {
        notifyListeners("playbackEvent", EngineBridgeSerializer.playbackEventToJson(event))
    }

    @PluginMethod
    fun getStatus(call: PluginCall) {
        val status = JSObject().apply {
            put("available", true)
            put("contractVersion", ENGINE_CONTRACT_VERSION)
            put("minSupportedVersion", 1)
            put("maxSupportedVersion", 1)
            put("platform", "android")
        }
        call.resolve(status)
    }

    @PluginMethod
    fun listProviders(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "list-${System.currentTimeMillis()}"
        val arr = JSArray().apply {
            registry.listProviders(includeDisabled = false).forEach {
                put(EngineBridgeSerializer.providerToJson(it))
            }
        }
        call.resolve(EngineBridgeSerializer.okEnvelope(reqId, arr))
    }

    @PluginMethod
    fun getGenres(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "genres-${System.currentTimeMillis()}"
        val providerId = call.getString("providerId") ?: AniFamConfig.PROVIDER_ID
        scope.launch {
            try {
                val genres = registry.getProvider(providerId).getGenres()
                val arr = JSArray().apply {
                    genres.forEach { put(EngineBridgeSerializer.genreToJson(it)) }
                }
                call.resolve(EngineBridgeSerializer.okEnvelope(reqId, arr))
            } catch (ee: EngineException) {
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, ee.error))
            } catch (ex: Exception) {
                val err = EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INTERNAL,
                    message = ex.message ?: "Failed to load genres.",
                    providerId = providerId,
                )
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            }
        }
    }

    @PluginMethod
    fun search(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "search-${System.currentTimeMillis()}"
        val providerId = call.getString("providerId") ?: AniFamConfig.PROVIDER_ID
        val query = call.getString("query")?.trim().orEmpty()
        val page = call.getInt("page", 1) ?: 1
        if (query.isEmpty()) {
            val err = EngineError.create(
                scope = FailureScope.PROVIDER_REQUEST,
                code = EngineErrorCode.INVALID_URL,
                message = "Search query cannot be empty.",
                providerId = providerId,
            )
            call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            return
        }
        scope.launch {
            try {
                val result = registry.getProvider(providerId).search(query, page)
                call.resolve(
                    EngineBridgeSerializer.okEnvelope(
                        reqId,
                        EngineBridgeSerializer.searchResultToJson(result),
                    )
                )
            } catch (ee: EngineException) {
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, ee.error))
            } catch (ex: Exception) {
                val err = EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INTERNAL,
                    message = ex.message ?: "Search failed.",
                    providerId = providerId,
                )
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            }
        }
    }

    @PluginMethod
    fun getDetails(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "details-${System.currentTimeMillis()}"
        val providerId = call.getString("providerId") ?: AniFamConfig.PROVIDER_ID
        val externalId = call.getString("externalId")?.trim().orEmpty()
        scope.launch {
            try {
                val details = registry.getProvider(providerId).getDetails(externalId)
                if (details == null) {
                    val err = EngineError.create(
                        scope = FailureScope.SOURCE,
                        code = EngineErrorCode.NOT_FOUND,
                        message = "Title not found on $providerId.",
                        providerId = providerId,
                    )
                    call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
                } else {
                    call.resolve(
                        EngineBridgeSerializer.okEnvelope(
                            reqId,
                            EngineBridgeSerializer.detailsToJson(details),
                        )
                    )
                }
            } catch (ee: EngineException) {
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, ee.error))
            } catch (ex: Exception) {
                val err = EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INTERNAL,
                    message = ex.message ?: "Details lookup failed.",
                    providerId = providerId,
                )
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            }
        }
    }

    @PluginMethod
    fun getEpisodes(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "episodes-${System.currentTimeMillis()}"
        val providerId = call.getString("providerId") ?: AniFamConfig.PROVIDER_ID
        val externalId = call.getString("externalId")?.trim().orEmpty()
        val season = call.getInt("season", 1) ?: 1
        scope.launch {
            try {
                val episodes = registry.getProvider(providerId).getEpisodes(externalId, season)
                val arr = JSArray().apply {
                    episodes.forEach { put(EngineBridgeSerializer.episodeToJson(it)) }
                }
                call.resolve(EngineBridgeSerializer.okEnvelope(reqId, arr))
            } catch (ee: EngineException) {
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, ee.error))
            } catch (ex: Exception) {
                val err = EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INTERNAL,
                    message = ex.message ?: "Episodes lookup failed.",
                    providerId = providerId,
                )
                call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            }
        }
    }

    @PluginMethod
    fun resolveStreams(call: PluginCall) {
        val reqId = call.getString("requestId") ?: "resolve-${System.currentTimeMillis()}"
        val request = try {
            EngineBridgeSerializer.parseResolveRequest(call.data)
        } catch (ex: Exception) {
            val err = EngineError.create(
                scope = FailureScope.PROVIDER_REQUEST,
                code = EngineErrorCode.MALFORMED,
                message = ex.message ?: "Invalid resolveStreams request.",
            )
            call.resolve(EngineBridgeSerializer.errEnvelope(reqId, err))
            return
        }
        scope.launch {
            val res = registry.resolveStreams(request)
            call.resolve(EngineBridgeSerializer.resolveResultToJson(res))
        }
    }

    @PluginMethod
    fun cancel(call: PluginCall) {
        val reqId = call.getString("requestId").orEmpty()
        val cancelled = registry.cancel(reqId)
        call.resolve(JSObject().apply { put("cancelled", cancelled) })
    }

    @PluginMethod
    fun startPlayback(call: PluginCall) {
        val sessionId = call.getString("playbackSessionId") ?: "pb-${System.currentTimeMillis()}"
        val sourceId = call.getString("sourceId").orEmpty()
        val resolved = registry.getInternalSource(sourceId)
        if (resolved == null) {
            val err = EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "Resolved stream handle expired or not found.",
            )
            call.resolve(EngineBridgeSerializer.errEnvelope(sessionId, err))
            return
        }

        val title = call.getString("title") ?: "Wought+"
        val resumeMs = (call.getDouble("resumePositionMs") ?: 0.0).toLong().coerceAtLeast(0L)
        val autoPlay = call.getBoolean("autoPlay", true) ?: true
        val preferredSubLang = call.getString("preferredSubtitleLang")
        val providerName = call.getString("providerName") ?: resolved.publicSource.serverName
        val audioMode = call.getString("audio") ?: resolved.publicSource.audio.wire
        val formatLabel = call.getString("format") ?: resolved.publicSource.format.wire
        val hasPrevEpisode = call.getBoolean("hasPrevEpisode", false) ?: false
        val hasNextEpisode = call.getBoolean("hasNextEpisode", true) ?: true
        val useFallbackActivity = call.getBoolean("useFallbackActivity", false) ?: false

        val act = activity
        if (act == null) {
            val err = EngineError.create(
                scope = FailureScope.PLAYBACK_ENGINE,
                code = EngineErrorCode.INTERNAL,
                message = "Android activity is unavailable for Media3 playback.",
            )
            call.resolve(EngineBridgeSerializer.errEnvelope(sessionId, err))
            return
        }

        // Default: cohesive in-app TextureView-backed Wought+ Media3 overlay inside MainActivity.
        if (!useFallbackActivity) {
            val launchConfig = WoughtPlayerLaunchConfig(
                sessionId = sessionId,
                title = title,
                providerName = providerName,
                audioMode = audioMode,
                formatLabel = formatLabel,
                resumePositionMs = resumeMs,
                autoPlay = autoPlay,
                preferredSubtitleLang = preferredSubLang,
                hasPrevEpisode = hasPrevEpisode,
                hasNextEpisode = hasNextEpisode,
            )
            act.runOnUiThread {
                activeOverlay?.closeOverlay()
                val overlay = WoughtPlayerOverlay(
                    activity = act,
                    resolved = resolved,
                    config = launchConfig,
                    sharedHttpClient = httpClient,
                    onDismissed = { activeOverlay = null },
                )
                activeOverlay = overlay
                overlay.showAndStart()
            }
            call.resolve(
                EngineBridgeSerializer.okEnvelope(
                    sessionId,
                    JSObject().apply { put("playbackSessionId", sessionId) },
                )
            )
            return
        }

        // Internal fallback: standalone Media3PlaybackActivity.
        Media3PlaybackBus.activeSource = resolved
        Media3PlaybackBus.activeSessionId = sessionId
        Media3PlaybackBus.activeTitle = title
        Media3PlaybackBus.activeResumeMs = resumeMs
        Media3PlaybackBus.activeAutoPlay = autoPlay
        Media3PlaybackBus.activePreferredSubLang = preferredSubLang
        Media3PlaybackBus.sharedHttpClient = httpClient

        act.runOnUiThread {
            val intent = Media3PlaybackActivity.createIntent(act)
            act.startActivity(intent)
        }
        call.resolve(
            EngineBridgeSerializer.okEnvelope(
                sessionId,
                JSObject().apply { put("playbackSessionId", sessionId) },
            )
        )
    }

    @PluginMethod
    fun stopPlayback(call: PluginCall) {
        val act = activity
        if (act != null) {
            act.runOnUiThread { activeOverlay?.closeOverlay() }
        } else {
            activeOverlay = null
        }
        call.resolve(JSObject().apply { put("stopped", true) })
    }

    override fun handleOnPause() {
        val overlay = activeOverlay
        if (overlay != null) {
            activity?.runOnUiThread { overlay.pauseForHostLifecycle() }
        }
        super.handleOnPause()
    }

    override fun handleOnDestroy() {
        activity?.runOnUiThread { activeOverlay?.closeOverlay() }
        activeOverlay = null
        Media3PlaybackBus.removeListener(this)
        scope.cancel()
        registry.closeAll()
        httpClient.close()
        super.handleOnDestroy()
    }
}
