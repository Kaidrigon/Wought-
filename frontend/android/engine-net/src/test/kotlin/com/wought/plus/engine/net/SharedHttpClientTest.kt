package com.wought.plus.engine.net

import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.FailureScope
import kotlinx.coroutines.test.runTest
import okhttp3.Cookie
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class SharedHttpClientTest {

    private lateinit var serverA: MockWebServer
    private lateinit var serverB: MockWebServer
    private lateinit var client: SharedHttpClient

    @Before
    fun setUp() {
        serverA = MockWebServer().apply { start() }
        serverB = MockWebServer().apply { start() }
        client = SharedHttpClient(
            allowPrivateHostsForTesting = true,
            requireHttpsForTesting = false,
        )
    }

    @After
    fun tearDown() {
        client.close()
        serverA.shutdown()
        serverB.shutdown()
    }

    @Test
    fun stripsSensitiveHeadersOnCrossHostRedirect() = runTest {
        serverA.enqueue(
            MockResponse()
                .setResponseCode(302)
                .addHeader("Location", serverB.url("/target").toString())
        )
        serverB.enqueue(MockResponse().setResponseCode(200).setBody("{\"ok\":true}"))

        val profile = ProviderHeaderProfile(
            providerId = "test",
            defaultHeaders = mapOf(
                "Authorization" to "Bearer secret-token",
                "Cookie" to "sid=abc",
                "User-Agent" to "TestAgent/1.0",
            ),
            maxRedirects = 2,
        )
        val resp = client.getText(serverA.url("/start").toString(), profile)
        assertEquals(200, resp?.statusCode)

        val secondReq = serverB.takeRequest()
        assertEquals(null, secondReq.getHeader("Authorization"))
        assertEquals(null, secondReq.getHeader("Cookie"))
        assertEquals("TestAgent/1.0", secondReq.getHeader("User-Agent"))
    }

    @Test
    fun rejectsExcessiveRedirectsAndOversizedBodies() = runTest {
        repeat(4) {
            serverA.enqueue(
                MockResponse()
                    .setResponseCode(302)
                    .addHeader("Location", serverA.url("/loop").toString())
            )
        }
        val loopProfile = ProviderHeaderProfile(providerId = "test", maxRedirects = 2)
        val redirectErr = runCatching {
            client.getText(serverA.url("/start").toString(), loopProfile)
        }.exceptionOrNull() as EngineException
        assertEquals(EngineErrorCode.REDIRECT_BLOCKED, redirectErr.error.code)

        serverB.enqueue(MockResponse().setResponseCode(200).setBody("x".repeat(512)))
        val sizeProfile = ProviderHeaderProfile(providerId = "test", maxResponseBytes = 128)
        val sizeErr = runCatching {
            client.getText(serverB.url("/big").toString(), sizeProfile)
        }.exceptionOrNull() as EngineException
        assertEquals(EngineErrorCode.MALFORMED, sizeErr.error.code)
    }

    @Test
    fun mapsHttp403ToNonHealthPoisoningAccessDenied() = runTest {
        serverA.enqueue(MockResponse().setResponseCode(403).setBody("forbidden"))
        val profile = ProviderHeaderProfile(providerId = "anifam")
        val err = runCatching {
            client.getText(serverA.url("/denied").toString(), profile)
        }.exceptionOrNull() as EngineException
        assertEquals(FailureScope.STREAM_ACCESS, err.error.scope)
        assertEquals(EngineErrorCode.ACCESS_DENIED, err.error.code)
        assertEquals(403, err.error.httpStatus)
        assertFalse(err.error.affectsProviderHealth)
    }

    @Test
    fun domainCookieJarScopesCookiesToMatchingHost() {
        val jar = DomainCookieJar()
        val urlA = "https://alpha.example/page".toHttpUrl()
        val urlB = "https://beta.example/page".toHttpUrl()
        val cookie = Cookie.Builder()
            .name("session")
            .value("v1")
            .domain("alpha.example")
            .expiresAt(System.currentTimeMillis() + 60_000L)
            .build()
        jar.saveFromResponse(urlA, listOf(cookie))
        assertTrue(jar.loadForRequest(urlA).any { it.name == "session" })
        assertTrue(jar.loadForRequest(urlB).isEmpty())
    }
}
