package com.wought.plus.engine.animeheaven

import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.MediaIdentity
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.MediaSourceKind
import com.wought.plus.engine.net.SharedHttpClient
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class AnimeHeavenProviderTest {

    private lateinit var server: MockWebServer
    private lateinit var http: SharedHttpClient
    private lateinit var provider: AnimeHeavenProvider

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
        http = SharedHttpClient(
            allowPrivateHostsForTesting = true,
            requireHttpsForTesting = false,
        )
        provider = AnimeHeavenProvider(
            httpClient = http,
            config = AnimeHeavenConfig(
                baseUrl = server.url("/").toString().trimEnd('/'),
                allowedApiHosts = emptySet(),
            ),
        )
    }

    @After
    fun tearDown() {
        http.close()
        server.shutdown()
    }

    @Test
    fun parsesSearchEpisodesAndResolvesMp4WithKeyCookie() = runTest {
        val searchHtml = """
            <a href="anime.php?abc12"><img src="/img.jpg" alt="Frieren"><div class="fastname">Frieren</div></a>
            <a href="anime.php?dub99"><div class="fastname">Frieren (Dub)</div></a>
        """.trimIndent()
        val seriesHtml = """
            <a href="gate.php" onclick="gateh('epKey123')"><div class="watch2">01</div></a>
            <a href="gate.php" onclick="gateh('epKey456')"><div class="watch2">02</div></a>
        """.trimIndent()
        val gateHtml = """
            <video controls>
              <source src="https://cdn.example.com/frieren/ep1.webm" type="video/webm">
              <source src="https://cdn.example.com/frieren/ep1.mp4" type="video/mp4">
            </video>
        """.trimIndent()

        server.enqueue(MockResponse().setBody(searchHtml))
        server.enqueue(MockResponse().setBody(seriesHtml))
        server.enqueue(MockResponse().setBody(gateHtml))

        val search = provider.search("Frieren")
        assertEquals(2, search.items.size)
        assertEquals("abc12", search.items[0].externalId)

        val resolved = provider.resolveStreams(
            identity = MediaIdentity(
                canonicalId = "anime:154587:e1",
                mediaSource = MediaSourceKind.ANIME,
                mediaType = MediaKind.TV,
                anilistId = 154587,
                episode = 1,
                titles = listOf("Frieren"),
            ),
            audio = AudioMode.SUB,
            externalId = "abc12",
        )

        assertEquals(2, resolved.size)
        // MP4 sorted ahead of WebM; opaque native:// handle hides real URL & Referer.
        assertEquals("https://cdn.example.com/frieren/ep1.mp4", resolved[0].realStreamUrl)
        assertEquals(EngineStreamFormat.MP4, resolved[0].publicSource.format)
        assertTrue(resolved[0].publicSource.url.startsWith("native://"))
        assertFalse(resolved[0].publicSource.url.contains("cdn.example.com"))
        assertTrue(resolved[0].publicSource.headerInfo.hasEngineManagedHeaders)

        server.takeRequest() // search
        server.takeRequest() // anime.php
        val gateReq = server.takeRequest()
        assertEquals("/gate.php", gateReq.path)
        assertTrue(gateReq.getHeader("Cookie").orEmpty().contains("key=epKey123"))
    }

    @Test
    fun rejectsDubAndInvalidIdsWithoutPoisoningHealth() = runTest {
        val dubEx = runCatching {
            provider.resolveStreams(
                identity = MediaIdentity(
                    canonicalId = "anime:154587:e1",
                    mediaSource = MediaSourceKind.ANIME,
                    mediaType = MediaKind.TV,
                    episode = 1,
                    titles = listOf("Frieren"),
                ),
                audio = AudioMode.DUB,
                externalId = "abc12",
            )
        }.exceptionOrNull() as? EngineException
        assertEquals(FailureScope.SOURCE, dubEx?.error?.scope)
        assertEquals(EngineErrorCode.NO_SOURCE, dubEx?.error?.code)
        assertFalse(dubEx?.error?.affectsProviderHealth ?: true)

        val badId = runCatching { provider.getDetails("../bad") }.exceptionOrNull() as? EngineException
        assertEquals(EngineErrorCode.INVALID_URL, badId?.error?.code)
    }
}
