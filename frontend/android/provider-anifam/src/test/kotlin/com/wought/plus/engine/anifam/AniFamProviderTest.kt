package com.wought.plus.engine.anifam

import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.EngineSubtitleFormat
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

class AniFamProviderTest {

    private lateinit var server: MockWebServer
    private lateinit var http: SharedHttpClient
    private lateinit var provider: AniFamProvider

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
        http = SharedHttpClient(
            allowPrivateHostsForTesting = true,
            requireHttpsForTesting = false,
        )
        provider = AniFamProvider(
            httpClient = http,
            config = AniFamConfig(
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
    fun parsesGenresSearchDetailsEpisodesAndSendsRequiredHeaders() = runTest {
        server.enqueue(
            MockResponse().setBody("""[{"id":1,"slug":"action","name":"Action","image":"/g/1.png"}]""")
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "data": [{"id":2824,"title":"Solo Leveling","poster":"/p/2824.jpg","type":"TV","sub":12,"dub":12,"score":8.6}],
                  "meta": {"page":1,"has_more":true}
                }
                """.trimIndent()
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "id":2824,"title":"Solo Leveling","synopsis":"Arise.","type":"TV",
                  "sub":12,"dub":12,"eps":12,"status":"FINISHED",
                  "genres":[{"id":1,"slug":"action","name":"Action"}]
                }
                """.trimIndent()
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "data":[{"id":36147,"number":1,"title":"I'm used to it","is_filler":0,"has_sub":1,"has_dub":"true"}]
                }
                """.trimIndent()
            )
        )

        val genres = provider.getGenres()
        assertEquals(1, genres.size)
        assertEquals("Action", genres[0].name)

        val search = provider.search("Solo Leveling", page = 1)
        assertTrue(search.hasNextPage)
        assertEquals("2824", search.items[0].externalId)
        assertEquals(listOf("sub", "dub"), search.items[0].availableLanguages)

        val details = provider.getDetails("2824")!!
        assertEquals("Solo Leveling", details.title)
        assertEquals(12, details.totalEpisodes)
        assertEquals(listOf("Action"), details.genres)

        val episodes = provider.getEpisodes("2824")
        assertEquals("36147", episodes[0].externalId)
        assertEquals(false, episodes[0].isFiller)
        assertEquals(listOf("sub", "dub"), episodes[0].availableLanguages)

        val firstReq = server.takeRequest()
        assertEquals("application/json", firstReq.getHeader("Accept"))
        assertEquals("20", firstReq.getHeader("x-app-version"))
        assertEquals("android", firstReq.getHeader("x-app-platform"))
        assertEquals("okhttp/4.12.0", firstReq.getHeader("User-Agent"))
    }

    @Test
    fun resolvesHlsSubtitlesSkipWindowsAndIsolatesHeaders() = runTest {
        // search -> episodes -> play(sub) -> play(dub best-effort subtitles)
        server.enqueue(
            MockResponse().setBody(
                """{"data":[{"id":2824,"title":"Solo Leveling","type":"TV","sub":12,"dub":12}],"meta":{"has_more":false}}"""
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """{"data":[{"id":36147,"number":1,"title":"Ep 1","has_sub":true,"has_dub":true}]}"""
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "episode_id": 36147,
                  "track": "sub",
                  "tracks": ["sub", "dub"],
                  "sources": [
                    {
                      "kind": "hls",
                      "server": "AniFam",
                      "url": "https://hls.dramahot.top/master.m3u8",
                      "qualities": [{"height": 1080}, {"height": 720}],
                      "subtitles": [
                        {"lang": "en", "label": "English (subtitled by group)", "url": "https://hc6kp.mysubsplay.com/en.vtt", "default": true}
                      ],
                      "skip": {"intro": [10, 95], "outro": [1325, 1414]}
                    }
                  ]
                }
                """.trimIndent()
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "episode_id": 36147,
                  "track": "dub",
                  "tracks": ["sub", "dub"],
                  "sources": [
                    {
                      "kind": "hls",
                      "server": "AniFam",
                      "url": "https://hls.dramahot.top/dub.m3u8",
                      "subtitles": [
                        {"lang": "en", "label": "English (subtitled by group)", "url": "https://hc6kp.mysubsplay.com/en.vtt", "default": true},
                        {"lang": "de", "label": "German", "url": "https://hc6kp.mysubsplay.com/de.vtt", "default": false}
                      ]
                    }
                  ]
                }
                """.trimIndent()
            )
        )

        val resolved = provider.resolveStreams(
            identity = MediaIdentity(
                canonicalId = "anime:151807:e1",
                mediaSource = MediaSourceKind.ANIME,
                mediaType = MediaKind.TV,
                anilistId = 151807,
                episode = 1,
                titles = listOf("Solo Leveling"),
            ),
            audio = AudioMode.SUB,
        )
        assertEquals(1, resolved.size)
        val src = resolved[0]
        // Public URL is opaque handle; real CDN URL & headers stay strictly native-side!
        assertEquals("https://hls.dramahot.top/master.m3u8", src.realStreamUrl)
        assertEquals("https://zokoanime.video/", src.upstreamHeaders["Referer"])
        assertTrue(src.publicSource.url.startsWith("native://"))
        assertFalse(src.publicSource.url.contains("dramahot"))
        assertTrue(src.publicSource.headerInfo.hasEngineManagedHeaders)
        assertEquals(EngineStreamFormat.HLS, src.publicSource.format)
        assertEquals("1080p", src.publicSource.quality)
        assertEquals(AudioMode.SUB, src.publicSource.audio)
        assertEquals(2, src.publicSource.subtitles.size)
        assertEquals("English", src.publicSource.subtitles[0].label)
        assertEquals(EngineSubtitleFormat.VTT, src.publicSource.subtitles[0].format)
        assertEquals(2, src.publicSource.skipWindows.size)
    }

    @Test
    fun stopsResolvingRemainingServersAfterAccessDenied() = runTest {
        server.enqueue(
            MockResponse().setBody("""{"data":[{"id":1,"number":1,"has_sub":true}]}""")
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "episode_id": 1,
                  "track": "sub",
                  "tracks": ["sub"],
                  "sources": [
                    {"kind": "iframe", "server": "S1", "server_id": 10},
                    {"kind": "iframe", "server": "S2", "server_id": 20}
                  ]
                }
                """.trimIndent()
            )
        )
        // First /resolve returns 403; S2 must NOT be called!
        server.enqueue(MockResponse().setResponseCode(403).setBody("denied"))

        val resolved = provider.resolveStreams(
            identity = MediaIdentity(
                canonicalId = "anime:99:e1",
                mediaSource = MediaSourceKind.ANIME,
                mediaType = MediaKind.TV,
                episode = 1,
                titles = listOf("Test"),
            ),
            audio = AudioMode.SUB,
            externalId = "42",
        )
        assertTrue(resolved.isEmpty())
        assertEquals(3, server.requestCount) // episodes + play + single /resolve(10)
    }
}
