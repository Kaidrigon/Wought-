package com.wought.plus.engine.kaa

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

class KaaProviderTest {

    private lateinit var server: MockWebServer
    private lateinit var http: SharedHttpClient
    private lateinit var provider: KaaProvider

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
        http = SharedHttpClient(
            allowPrivateHostsForTesting = true,
            requireHttpsForTesting = false,
        )
        provider = KaaProvider(
            httpClient = http,
            config = KaaConfig(
                baseUrl = server.url("/").toString().trimEnd('/'),
                hlsBaseUrl = "https://hls.krussdomi.com/manifest",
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
    fun parsesSearchDetailsAndPaginatedEpisodes() = runTest {
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "result": [
                    {"slug":"frieren-beyond","title":"Sousou no Frieren","title_en":"Frieren: Beyond Journey's End","year":2023,"type":"tv","locales":["ja-JP","en-US"]}
                  ]
                }
                """.trimIndent()
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "slug":"frieren-beyond","title_en":"Frieren: Beyond Journey's End","synopsis":"After the demon king.",
                  "type":"tv","status":"finished","year":2023,"genres":["Adventure","Fantasy"],"locales":["ja-JP","en-US"]
                }
                """.trimIndent()
            )
        )
        // getEpisodes calls showInfo -> page 1 -> page 2
        server.enqueue(
            MockResponse().setBody(
                """{"slug":"frieren-beyond","title_en":"Frieren","type":"tv","locales":["ja-JP","en-US"]}"""
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "result": [{"slug":"aaa111","episode_number":1,"title":"The Journey's End"}],
                  "pages": [{"eps":[1]}, {"eps":[2]}]
                }
                """.trimIndent()
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "result": [{"slug":"bbb222","episode_number":2,"title":"It Didn't Have to Be Magic"}],
                  "pages": [{"eps":[1]}, {"eps":[2]}]
                }
                """.trimIndent()
            )
        )

        val search = provider.search("Frieren")
        assertEquals(1, search.items.size)
        assertEquals("frieren-beyond", search.items[0].externalId)
        assertEquals(listOf("sub", "dub"), search.items[0].availableLanguages)

        val details = provider.getDetails("frieren-beyond")!!
        assertEquals("Frieren: Beyond Journey's End", details.title)
        assertEquals(listOf("Adventure", "Fantasy"), details.genres)

        val episodes = provider.getEpisodes("frieren-beyond")
        assertEquals(2, episodes.size)
        assertEquals("ep-1-aaa111", episodes[0].externalId)
        assertEquals("ep-2-bbb222", episodes[1].externalId)

        val searchReq = server.takeRequest()
        assertEquals("POST", searchReq.method)
        assertEquals("/api/fsearch", searchReq.path)
    }

    @Test
    fun resolvesHlsStreamAndIsolatesRefererHeader() = runTest {
        // showInfo (once!) -> episodes -> episode servers
        val showJson = """{"slug":"frieren-beyond","title_en":"Frieren","type":"tv","locales":["ja-JP","en-US"]}"""
        server.enqueue(MockResponse().setBody(showJson))
        server.enqueue(
            MockResponse().setBody(
                """{"result":[{"slug":"abc123","episode_number":1,"title":"Ep 1"}],"pages":[{"eps":[1]}]}"""
            )
        )
        server.enqueue(
            MockResponse().setBody(
                """{"servers":[{"name":"CatStream","src":"https://krussdomi.com/vidstreaming/player.php?id=67890abcd&ln=ja-JP"}]}"""
            )
        )

        val resolved = provider.resolveStreams(
            identity = MediaIdentity(
                canonicalId = "anime:154587:e1",
                mediaSource = MediaSourceKind.ANIME,
                mediaType = MediaKind.TV,
                anilistId = 154587,
                episode = 1,
                titles = listOf("Frieren"),
            ),
            audio = AudioMode.DUB,
            externalId = "frieren-beyond",
        )

        assertEquals(1, resolved.size)
        val src = resolved[0]
        assertEquals("https://hls.krussdomi.com/manifest/67890abcd/master.m3u8", src.realStreamUrl)
        assertEquals("https://krussdomi.com/", src.upstreamHeaders["Referer"])
        assertTrue(src.publicSource.url.startsWith("native://"))
        assertFalse(src.publicSource.url.contains("krussdomi"))
        assertTrue(src.publicSource.headerInfo.hasEngineManagedHeaders)
        assertEquals(EngineStreamFormat.HLS, src.publicSource.format)
        assertEquals(AudioMode.DUB, src.publicSource.audio)
    }

    @Test
    fun rejectsDubWhenEnglishLocaleMissing() = runTest {
        server.enqueue(
            MockResponse().setBody(
                """{"slug":"sub-only-show","title_en":"Sub Only","type":"tv","locales":["ja-JP"]}"""
            )
        )
        val ex = runCatching {
            provider.resolveStreams(
                identity = MediaIdentity(
                    canonicalId = "anime:1:e1",
                    mediaSource = MediaSourceKind.ANIME,
                    mediaType = MediaKind.TV,
                    episode = 1,
                    titles = listOf("Sub Only"),
                ),
                audio = AudioMode.DUB,
                externalId = "sub-only-show",
            )
        }.exceptionOrNull() as? EngineException

        assertEquals(FailureScope.SOURCE, ex?.error?.scope)
        assertEquals(EngineErrorCode.NO_SOURCE, ex?.error?.code)
        assertFalse(ex?.error?.affectsProviderHealth ?: true)
    }

    @Test
    fun handlesMoviesFromWatchUri() {
        val show = KaaShowInfo(
            slug = "your-name",
            title = null,
            titleEn = "Your Name",
            synopsis = null,
            type = "movie",
            status = null,
            year = 2016,
            genres = emptyList(),
            locales = listOf("ja-JP", "en-US"),
            watchUri = "/your-name/ep-1-deadbeef",
        )
        val eps = KaaParser.parseEpisodes(show, emptyList())
        assertEquals(1, eps.size)
        assertEquals("ep-1-deadbeef", eps[0].externalId)
        assertEquals(1, eps[0].episodeNumber)
    }

    @Test
    fun ignoresPosterArrayAndMalformedOptionalFieldsWithoutCrashingSearch() = runTest {
        server.enqueue(
            MockResponse().setBody(
                """
                {
                  "result": [
                    {
                      "slug": "frieren-beyond",
                      "title": "Sousou no Frieren",
                      "title_en": "Frieren: Beyond Journey's End",
                      "year": "2023",
                      "type": "tv",
                      "poster": [],
                      "locales": ["ja-JP", "en-US"]
                    },
                    {
                      "slug": "second-show",
                      "title_en": "Second Show",
                      "poster": ["https://bad.example/a.jpg"],
                      "year": {"invalid": true},
                      "type": "tv",
                      "locales": ["ja-JP"]
                    }
                  ]
                }
                """.trimIndent()
            )
        )
        val search = provider.search("Frieren")
        assertEquals(2, search.items.size)
        assertEquals("frieren-beyond", search.items[0].externalId)
        assertEquals(2023, search.items[0].year)
        assertEquals(listOf("sub", "dub"), search.items[0].availableLanguages)
        assertEquals("second-show", search.items[1].externalId)
        assertEquals(null, search.items[1].year)
    }

    @Test
    fun rejectsInvalidSlugAndClassifies403AsAccessDenied() = runTest {
        val badSlug = runCatching { provider.getDetails("../etc/passwd") }.exceptionOrNull() as? EngineException
        assertEquals(EngineErrorCode.INVALID_URL, badSlug?.error?.code)

        server.enqueue(MockResponse().setResponseCode(403).setBody("forbidden"))
        val denied = runCatching { provider.getDetails("valid-slug") }.exceptionOrNull() as? EngineException
        assertEquals(EngineErrorCode.ACCESS_DENIED, denied?.error?.code)
        assertFalse(denied?.error?.affectsProviderHealth ?: true)
    }
}
