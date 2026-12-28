package com.wought.plus.engine.anizone

import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.EngineSubtitleFormat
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

class AniZoneProviderTest {

    private lateinit var server: MockWebServer
    private lateinit var http: SharedHttpClient
    private lateinit var provider: AniZoneProvider

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
        http = SharedHttpClient(
            allowPrivateHostsForTesting = true,
            requireHttpsForTesting = false,
        )
        provider = AniZoneProvider(
            httpClient = http,
            config = AniZoneConfig(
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
    fun parsesSearchAndDetailsFromHtml() = runTest {
        val searchHtml = """
            <html><body>
            <script>
            init({ items: JSON.parse('[{"slug":"frieren-2023","title_list":{"1":"Frieren: Beyond Journey\u0027s End"},"type":"tv","start_year":2023}]') });
            </script>
            </body></html>
        """.trimIndent()
        val detailsHtml = """
            <html><head><meta name="csrf-token" content="tok123"></head><body>
            <h1>Frieren: Beyond Journey&#039;s End</h1>
            <script>
            items: JSON.parse('[{"slug":"1","title_list":{"1":"The Journey End"},"videos_count":1}]')
            hasMore: false
            </script>
            </body></html>
        """.trimIndent()
        server.enqueue(MockResponse().setBody(searchHtml))
        server.enqueue(MockResponse().setBody(detailsHtml))

        val search = provider.search("Frieren")
        assertEquals(1, search.items.size)
        assertEquals("frieren-2023", search.items[0].externalId)
        assertEquals(2023, search.items[0].year)
        assertEquals(listOf("sub"), search.items[0].availableLanguages)

        val details = provider.getDetails("frieren-2023")!!
        assertEquals("Frieren: Beyond Journey's End", details.title)
        assertEquals(1, details.totalEpisodes)
        assertEquals(listOf("sub"), details.availableLanguages)
    }

    @Test
    fun paginatesEpisodesViaLivewireUpdateWithCsrfAndCookies() = runTest {
        val initialHtml = """
            <html>
            <head><meta name="csrf-token" content="csrf-abc"></head>
            <body>
            <div wire:snapshot="{&quot;memo&quot;:{&quot;name&quot;:&quot;pages.anime-detail&quot;}}"></div>
            <script>
            items: JSON.parse('[{"slug":"1","title_list":{"1":"Episode One"},"videos_count":1}]')
            nextCursor: 'cur-page-2',
            hasMore: true
            </script>
            </body></html>
        """.trimIndent()
        val livewireJson = """
            {
              "components": [
                {
                  "snapshot": "snap-2",
                  "effects": {
                    "dispatches": [
                      {
                        "name": "items-loaded",
                        "params": {
                          "items": [{"slug":"2","title_list":{"1":"Episode Two"},"videos_count":1}],
                          "nextCursor": null,
                          "hasMore": false
                        }
                      }
                    ]
                  }
                }
              ]
            }
        """.trimIndent()

        server.enqueue(
            MockResponse()
                .addHeader("Set-Cookie", "az_session=xyz; Path=/")
                .setBody(initialHtml)
        )
        server.enqueue(MockResponse().setBody(livewireJson))

        val episodes = provider.getEpisodes("frieren-2023")
        assertEquals(2, episodes.size)
        assertEquals(1, episodes[0].episodeNumber)
        assertEquals("Episode One", episodes[0].title)
        assertEquals(2, episodes[1].episodeNumber)
        assertEquals("Episode Two", episodes[1].title)

        server.takeRequest() // initial GET
        val livewireReq = server.takeRequest()
        assertEquals("POST", livewireReq.method)
        assertEquals("/livewire/update", livewireReq.path)
        assertEquals("csrf-abc", livewireReq.getHeader("X-CSRF-TOKEN"))
        assertTrue(livewireReq.getHeader("Cookie").orEmpty().contains("az_session=xyz"))
    }

    @Test
    fun extractsHlsWebVttSubtitlesAndStoryboardWithoutLeakingHeaders() = runTest {
        val watchHtml = """
            <html><body>
            <script>
            vidstackPlayer(JSON.parse('{"src":"https:\/\/cdn.anizone.to\/hls\/ep1\/master.m3u8","subtitles":[{"file":"https:\/\/cdn.anizone.to\/subs\/en.vtt","language":"en","title":"English","format":"vtt","default":true},{"file":"https:\/\/cdn.anizone.to\/subs\/es.ass","language":"es","title":"Spanish","format":"ass","default":false}],"storyboard":"https:\/\/cdn.anizone.to\/sb\/ep1.vtt","chapter":"https:\/\/cdn.anizone.to\/ch\/ep1.vtt"}'));
            </script>
            </body></html>
        """.trimIndent()

        val payload = AniZoneParser.parseWatchPayload(watchHtml)!!
        assertEquals("https://cdn.anizone.to/hls/ep1/master.m3u8", payload.hlsUrl)
        assertEquals("https://cdn.anizone.to/sb/ep1.vtt", payload.storyboardUrl)
        assertEquals("https://cdn.anizone.to/ch/ep1.vtt", payload.chaptersUrl)
        assertEquals(2, payload.subtitles.size)
        assertEquals(EngineSubtitleFormat.VTT, payload.subtitles[0].format)
        assertEquals(EngineSubtitleFormat.ASS, payload.subtitles[1].format)

        server.enqueue(MockResponse().setBody(
            """
            <html><head><meta name="csrf-token" content="csrf-tok"></head><body>
            <script>
            items: JSON.parse('[{"slug":"1","title_list":{"1":"Ep 1"},"videos_count":1}]')
            hasMore: false
            </script>
            </body></html>
            """.trimIndent()
        ))
        server.enqueue(MockResponse().setBody(watchHtml))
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
            externalId = "frieren-2023",
        )
        assertEquals(1, resolved.size)
        val src = resolved[0]
        assertEquals("https://cdn.anizone.to/hls/ep1/master.m3u8", src.realStreamUrl)
        assertEquals("https://anizone.to/", src.upstreamHeaders["Referer"])
        assertTrue(src.publicSource.url.startsWith("native://"))
        assertFalse(src.publicSource.url.contains("cdn.anizone.to"))
        assertTrue(src.publicSource.headerInfo.hasEngineManagedHeaders)
        assertEquals(EngineStreamFormat.HLS, src.publicSource.format)
        assertEquals(2, src.publicSource.subtitles.size)
    }

    @Test
    fun rejectsDubAndInvalidSlugsWithoutPoisoningHealth() = runTest {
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
                externalId = "frieren-2023",
            )
        }.exceptionOrNull() as? EngineException
        assertEquals(FailureScope.SOURCE, dubEx?.error?.scope)
        assertEquals(EngineErrorCode.NO_SOURCE, dubEx?.error?.code)
        assertFalse(dubEx?.error?.affectsProviderHealth ?: true)

        val badSlug = runCatching { provider.getDetails("bad/slug") }.exceptionOrNull() as? EngineException
        assertEquals(EngineErrorCode.INVALID_URL, badSlug?.error?.code)
    }

    @Test
    fun matchesAlternateTitleListEntriesAndEmitsSanitizedDiagnostics() = runTest {
        val searchHtml = """
            <html><body><script>
            items: JSON.parse('[{"slug":"sousou-2023","title_list":{"1":"葬送のフリーレン","5":"Frieren: Beyond Journey\u0027s End"},"type":"tv","start_year":2023,"episode_count":28}]')
            </script></body></html>
        """.trimIndent()
        val (_, candidates) = AniZoneParser.parseSearchCandidates(searchHtml, "Frieren", 1)
        assertEquals(1, candidates.size)
        val score = AniZoneParser.scoreCandidate(
            candidate = candidates[0],
            targetTitles = listOf("Frieren: Beyond Journey's End"),
            expectedYear = 2023,
            expectedType = MediaKind.TV,
        )
        assertTrue("Expected high score for alternate title_list['5'], got $score", score >= 0.8)

        // Diagnostics must NEVER leak CSRF tokens or cookies.
        server.enqueue(
            MockResponse()
                .addHeader("Content-Type", "text/html; charset=utf-8")
                .addHeader("Set-Cookie", "az_secret=DO_NOT_LEAK; Path=/")
                .setBody("""<html><head><meta name="csrf-token" content="SECRET_CSRF_TOKEN"></head><body>Just a moment...</body></html>""")
        )
        val ex = runCatching {
            provider.getEpisodes("frieren-2023")
        }.exceptionOrNull() as? EngineException
        val msg = ex?.error?.message.orEmpty()
        assertTrue(msg.contains("HTTP 200"))
        assertTrue(msg.contains("type=text/html"))
        assertTrue(msg.contains("items=false"))
        assertTrue(msg.contains("challenge=true"))
        assertFalse(msg.contains("SECRET_CSRF_TOKEN"))
        assertFalse(msg.contains("DO_NOT_LEAK"))
    }
}
