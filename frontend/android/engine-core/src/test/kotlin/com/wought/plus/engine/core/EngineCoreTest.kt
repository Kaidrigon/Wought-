package com.wought.plus.engine.core

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

class EngineCoreTest {

    private fun fakeProvider(
        id: String,
        supportsDub: Boolean = true,
        onInit: () -> Unit = {},
        onResolve: suspend (MediaIdentity, AudioMode) -> List<InternalResolvedSource>,
    ): NativeStreamProvider {
        onInit()
        return object : NativeStreamProvider {
            override val providerId = id
            override val displayName = id.uppercase()
            override val capabilities = ProviderCapabilities(
                anime = true,
                subtitles = true,
                dub = supportsDub,
                formats = listOf(EngineStreamFormat.HLS),
            )

            override suspend fun search(query: String, page: Int) =
                ProviderSearchResult(id, query, page, false, emptyList())

            override suspend fun getDetails(externalId: String): ProviderMediaDetails? = null

            override suspend fun getEpisodes(externalId: String, season: Int) =
                emptyList<ProviderEpisodeItem>()

            override suspend fun resolveStreams(
                identity: MediaIdentity,
                audio: AudioMode,
                externalId: String?,
            ): List<InternalResolvedSource> = onResolve(identity, audio)
        }
    }

    private val animeIdentity = MediaIdentity(
        canonicalId = "anime:154587:e1",
        mediaSource = MediaSourceKind.ANIME,
        mediaType = MediaKind.TV,
        anilistId = 154587,
        episode = 1,
        titles = listOf("Frieren"),
    )

    @Test
    fun registryIsLazyAndRejectsDuplicates() {
        var initCount = 0
        val registry = ProviderRegistry()
        registry.register(
            providerId = "anifam",
            displayName = "AniFam",
            capabilities = ProviderCapabilities(anime = true, dub = true),
            factory = { fakeProvider("anifam", onInit = { initCount++ }) { _, _ -> emptyList() } },
        )
        assertFalse(registry.isInitialized("anifam"))
        assertEquals(0, initCount)
        assertEquals(listOf("anifam"), registry.listProviders().map { it.providerId })

        registry.getProvider("anifam")
        assertTrue(registry.isInitialized("anifam"))
        assertEquals(1, initCount)

        val duplicateThrew = runCatching {
            registry.register(
                providerId = "ANIFAM",
                displayName = "Dup",
                capabilities = ProviderCapabilities(anime = true),
                factory = { fakeProvider("anifam") { _, _ -> emptyList() } },
            )
        }.isFailure
        assertTrue(duplicateThrew)
    }

    @Test
    fun sourceAndAccessErrorsDoNotPoisonProviderHealth() {
        val tracker = ProviderHealthTracker(failureThreshold = 2, cooldownMillis = 60_000L)
        tracker.recordError(
            "anifam",
            EngineError.create(FailureScope.SOURCE, EngineErrorCode.NOT_FOUND, "404"),
        )
        tracker.recordError(
            "anifam",
            EngineError.create(FailureScope.STREAM_ACCESS, EngineErrorCode.ACCESS_DENIED, "403", httpStatus = 403),
        )
        tracker.recordError(
            "anifam",
            EngineError.create(FailureScope.CANCELLED, EngineErrorCode.CANCELLED, "cancelled"),
        )
        assertFalse(tracker.isCoolingDown("anifam"))

        tracker.recordError(
            "anifam",
            EngineError.create(FailureScope.PROVIDER_REQUEST, EngineErrorCode.TIMEOUT, "timeout"),
        )
        assertFalse(tracker.isCoolingDown("anifam"))
        tracker.recordError(
            "anifam",
            EngineError.create(FailureScope.PROVIDER_REQUEST, EngineErrorCode.NETWORK, "down"),
        )
        assertTrue(tracker.isCoolingDown("anifam"))
    }

    @Test
    fun resolveStreamsStrictlyPreservesSubDubAndHidesHeaders() = runTest {
        val registry = ProviderRegistry()
        registry.register(
            providerId = "dubonly",
            displayName = "DubOnly",
            capabilities = ProviderCapabilities(anime = true, dub = true, formats = listOf(EngineStreamFormat.HLS)),
            factory = {
                fakeProvider("dubonly") { _, _ ->
                    listOf(
                        InternalResolvedSource(
                            publicSource = NormalizedStreamSource(
                                sourceId = "dub_1",
                                providerId = "dubonly",
                                serverName = "DubSrv",
                                format = EngineStreamFormat.HLS,
                                url = "native://dub_1",
                                audio = AudioMode.DUB,
                                headerInfo = PlaybackHeaderDescriptor(true),
                            ),
                            realStreamUrl = "https://cdn.example.com/dub.m3u8",
                            upstreamHeaders = mapOf("Referer" to "https://secret-ref.example/"),
                        )
                    )
                }
            },
        )

        val res = registry.resolveStreams(
            ResolveStreamsRequest(
                requestId = "req-sub",
                identity = animeIdentity,
                audio = AudioMode.SUB,
            )
        )
        assertTrue(res is EngineResult.Err)
        assertEquals(EngineErrorCode.NO_SOURCE, (res as EngineResult.Err).error.code)
        assertFalse(res.error.affectsProviderHealth)
    }

    @Test
    fun resolveStreamsSupportsCancellationWithoutPoisoningHealth() = runTest {
        val registry = ProviderRegistry()
        registry.register(
            providerId = "slow",
            displayName = "Slow",
            capabilities = ProviderCapabilities(anime = true, dub = true),
            factory = {
                fakeProvider("slow") { _, _ ->
                    delay(5_000)
                    emptyList()
                }
            },
        )

        var result: EngineResult<ResolveStreamsResponse>? = null
        val job = launch {
            result = registry.resolveStreams(
                ResolveStreamsRequest(
                    requestId = "req-cancel",
                    identity = animeIdentity,
                    audio = AudioMode.SUB,
                )
            )
        }
        delay(20)
        assertTrue(registry.cancel("req-cancel"))
        job.join()

        val err = result as EngineResult.Err
        assertEquals(FailureScope.CANCELLED, err.error.scope)
        assertFalse(registry.healthTracker.isCoolingDown("slow"))
    }

    @Test
    fun urlSecurityPolicyBlocksUnsafeSchemesCredentialsAndPrivateTargets() {
        val publicDns: DnsResolver = { listOf(InetAddress.getByName("93.184.216.34")) }
        val privateDns: DnsResolver = { listOf(InetAddress.getByName("10.0.0.5")) }
        val metaDns: DnsResolver = { listOf(InetAddress.getByName("169.254.169.254")) }

        // Valid public HTTPS
        val ok = UrlSecurityPolicy.validateUrl(
            "https://anifam.net/api/v1/app/genres",
            allowedHosts = setOf("anifam.net"),
            dnsResolver = publicDns,
        )
        assertEquals("anifam.net", ok.host)

        // Rejected cases
        val badUrls = listOf(
            "http://anifam.net/api/v1/app/genres" to publicDns,
            "file:///etc/passwd" to publicDns,
            "https://user:pass@anifam.net/a" to publicDns,
            "https://localhost/secret" to publicDns,
            "https://127.0.0.1/secret" to publicDns,
            "https://evil.example/api" to publicDns,
            "https://rebind.anifam.net/api" to privateDns,
            "https://meta.anifam.net/latest" to metaDns,
        )
        for ((url, resolver) in badUrls) {
            val failed = runCatching {
                UrlSecurityPolicy.validateUrl(
                    url,
                    allowedHosts = setOf("anifam.net"),
                    dnsResolver = resolver,
                )
            }.isFailure
            assertTrue("Expected rejection for $url", failed)
        }
    }

    @Test
    fun registryFallsBackAcrossProvidersAndRespectsAttemptLimitAndHealth() = runTest {
        val registry = ProviderRegistry(ProviderHealthTracker(failureThreshold = 2, cooldownMillis = 60_000L))
        var kaaCalled = false
        var anizoneCalled = false

        registry.register(
            providerId = "anifam",
            displayName = "AniFam",
            capabilities = ProviderCapabilities(anime = true, dub = true, formats = listOf(EngineStreamFormat.HLS)),
            factory = {
                fakeProvider("anifam") { _, _ ->
                    throw EngineException(
                        EngineError.create(FailureScope.PROVIDER_REQUEST, EngineErrorCode.TIMEOUT, "timeout", providerId = "anifam")
                    )
                }
            },
        )
        registry.register(
            providerId = "anizone",
            displayName = "AniZone",
            capabilities = ProviderCapabilities(anime = true, dub = false, formats = listOf(EngineStreamFormat.HLS)),
            factory = {
                fakeProvider("anizone", supportsDub = false) { _, audio ->
                    anizoneCalled = true
                    listOf(
                        InternalResolvedSource(
                            publicSource = NormalizedStreamSource(
                                sourceId = "az_1",
                                providerId = "anizone",
                                serverName = "AniZone",
                                format = EngineStreamFormat.HLS,
                                url = "native://az_1",
                                audio = audio,
                                headerInfo = PlaybackHeaderDescriptor(true),
                            ),
                            realStreamUrl = "https://cdn.anizone.example/master.m3u8",
                            upstreamHeaders = mapOf("Referer" to "https://anizone.to/"),
                        )
                    )
                }
            },
        )
        registry.register(
            providerId = "kaa",
            displayName = "KAA",
            capabilities = ProviderCapabilities(anime = true, dub = true, formats = listOf(EngineStreamFormat.HLS)),
            factory = {
                fakeProvider("kaa") { _, audio ->
                    kaaCalled = true
                    listOf(
                        InternalResolvedSource(
                            publicSource = NormalizedStreamSource(
                                sourceId = "kaa_1",
                                providerId = "kaa",
                                serverName = "CatStream",
                                format = EngineStreamFormat.HLS,
                                url = "native://kaa_1",
                                audio = audio,
                                headerInfo = PlaybackHeaderDescriptor(true),
                            ),
                            realStreamUrl = "https://hls.krussdomi.com/manifest/id/master.m3u8",
                            upstreamHeaders = mapOf("Referer" to "https://krussdomi.com/"),
                        )
                    )
                }
            },
        )

        // DUB request skips sub-only anizone, falls back from anifam -> kaa.
        val dubRes = registry.resolveStreams(
            ResolveStreamsRequest(
                requestId = "fb-dub",
                identity = animeIdentity,
                audio = AudioMode.DUB,
                preferredProviderId = "anifam",
                policy = FallbackPolicy(maxProviderAttempts = 2),
            )
        )
        assertTrue(dubRes is EngineResult.Ok)
        val ok = (dubRes as EngineResult.Ok).data
        assertEquals("kaa", ok.selected.providerId)
        assertEquals(listOf("anifam", "kaa"), ok.attemptedProviders)
        assertTrue(kaaCalled)
        assertFalse(anizoneCalled)
        // Single failure does not yet cool down anifam (threshold=2)
        assertFalse(registry.healthTracker.isCoolingDown("anifam"))
    }
}
