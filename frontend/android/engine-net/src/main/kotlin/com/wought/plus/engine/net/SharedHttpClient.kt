package com.wought.plus.engine.net

import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.DnsResolver
import com.wought.plus.engine.core.UrlSecurityPolicy
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.URI
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

data class BoundedHttpResponse(
    val statusCode: Int,
    val finalUrl: String,
    val body: String,
    val contentType: String? = null,
) {
    /** Sanitized hostname only — never leaks paths, query strings, cookies, or tokens. */
    val finalHost: String
        get() = runCatching { URI(finalUrl).host.orEmpty() }.getOrDefault("")
}

/**
 * Single shared pooled OkHttpClient for all native providers and Media3 playback.
 *
 * Security invariants:
 * - `followRedirects(false)` with manual validation of every redirect hop.
 * - Rejects unsafe schemes, embedded credentials, loopback/private/metadata IPs
 *   (unless explicitly overridden for local unit tests via [allowPrivateHostsForTesting]).
 * - Strips `Authorization`, `Cookie`, and `Proxy-Authorization` across unrelated hosts.
 * - Enforces bounded response body size while streaming.
 * - Supports instant coroutine cancellation via `Call.cancel()`.
 */
class SharedHttpClient(
    val cookieJar: DomainCookieJar = DomainCookieJar(),
    private val dnsResolver: DnsResolver = UrlSecurityPolicy.defaultDnsResolver,
    private val allowPrivateHostsForTesting: Boolean = false,
    private val requireHttpsForTesting: Boolean = true,
    connectTimeoutSeconds: Long = 8L,
    readTimeoutSeconds: Long = 15L,
    writeTimeoutSeconds: Long = 15L,
) {
    val okHttpClient: OkHttpClient = OkHttpClient.Builder()
        .connectionPool(ConnectionPool(8, 5, TimeUnit.MINUTES))
        .cookieJar(cookieJar)
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(connectTimeoutSeconds, TimeUnit.SECONDS)
        .readTimeout(readTimeoutSeconds, TimeUnit.SECONDS)
        .writeTimeout(writeTimeoutSeconds, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    suspend fun getText(
        url: String,
        profile: ProviderHeaderProfile,
        extraHeaders: Map<String, String> = emptyMap(),
        allow404: Boolean = false,
    ): BoundedHttpResponse? = executeWithValidatedRedirects(
        initialMethod = "GET",
        initialUrl = url,
        jsonBody = null,
        profile = profile,
        extraHeaders = extraHeaders,
        allow404 = allow404,
    )

    suspend fun postJson(
        url: String,
        jsonBody: String,
        profile: ProviderHeaderProfile,
        extraHeaders: Map<String, String> = emptyMap(),
    ): BoundedHttpResponse = executeWithValidatedRedirects(
        initialMethod = "POST",
        initialUrl = url,
        jsonBody = jsonBody,
        profile = profile,
        extraHeaders = extraHeaders,
        allow404 = false,
    )!!

    private suspend fun executeWithValidatedRedirects(
        initialMethod: String,
        initialUrl: String,
        jsonBody: String?,
        profile: ProviderHeaderProfile,
        extraHeaders: Map<String, String>,
        allow404: Boolean,
    ): BoundedHttpResponse? {
        var currentMethod = initialMethod.uppercase()
        var currentUrl = initialUrl
        var currentBody = jsonBody
        val headers = linkedMapOf<String, String>().apply {
            putAll(profile.defaultHeaders)
            putAll(extraHeaders)
        }
        var previousUri: URI? = null

        for (hop in 0..profile.maxRedirects) {
            val validatedUri = UrlSecurityPolicy.validateUrl(
                rawUrl = currentUrl,
                allowedHosts = profile.allowedApiHosts.ifEmpty { null },
                requireHttps = requireHttpsForTesting,
                allowPrivateHosts = allowPrivateHostsForTesting,
                checkDns = !allowPrivateHostsForTesting,
                dnsResolver = dnsResolver,
                providerId = profile.providerId,
            )

            // Never forward sensitive headers across unrelated hosts.
            if (previousUri != null && !UrlSecurityPolicy.isSameHost(previousUri, validatedUri)) {
                val sensitive = UrlSecurityPolicy.sensitiveHeaderNames()
                headers.keys.removeAll { it.lowercase() in sensitive }
            }

            val reqBuilder = Request.Builder().url(validatedUri.toString())
            for ((k, v) in headers) {
                reqBuilder.header(k, v)
            }
            if (currentMethod == "POST") {
                val mediaType = "application/json; charset=utf-8".toMediaType()
                reqBuilder.post((currentBody ?: "{}").toRequestBody(mediaType))
            } else {
                reqBuilder.get()
            }

            val response = awaitCall(reqBuilder.build(), profile.providerId)
            val hopResult: Pair<String, String>? = response.use { resp ->
                val code = resp.code
                if (code in listOf(301, 302, 303, 307, 308)) {
                    if (hop >= profile.maxRedirects) {
                        throw EngineException(
                            EngineError.create(
                                scope = FailureScope.PROVIDER_REQUEST,
                                code = EngineErrorCode.REDIRECT_BLOCKED,
                                message = "${profile.providerId} exceeded redirect limit.",
                                providerId = profile.providerId,
                            )
                        )
                    }
                    val location = resp.header("Location")
                        ?: throw EngineException(
                            EngineError.create(
                                scope = FailureScope.PROVIDER_REQUEST,
                                code = EngineErrorCode.REDIRECT_BLOCKED,
                                message = "${profile.providerId} redirect missing Location header.",
                                providerId = profile.providerId,
                            )
                        )
                    val resolvedNext = validatedUri.toString().toHttpUrlOrNull()?.resolve(location)?.toString()
                        ?: throw EngineException(
                            EngineError.create(
                                scope = FailureScope.PROVIDER_REQUEST,
                                code = EngineErrorCode.INVALID_URL,
                                message = "Malformed redirect Location URL.",
                                providerId = profile.providerId,
                            )
                        )
                    val nextMethod = if (code == 303) "GET" else currentMethod
                    return@use resolvedNext to nextMethod
                }

                val respContentType = resp.header("Content-Type")?.substringBefore(';')?.trim()?.takeIf { it.isNotEmpty() }
                val respHost = resp.request.url.host
                val diagSuffix = buildString {
                    append("host=$respHost")
                    if (respContentType != null) append(", type=$respContentType")
                }

                if (allow404 && code == 404) {
                    return null
                }
                if (code == 401 || code == 403) {
                    throw EngineException(
                        EngineError.create(
                            scope = FailureScope.STREAM_ACCESS,
                            code = EngineErrorCode.ACCESS_DENIED,
                            message = "${profile.providerId} rejected the request (HTTP $code, $diagSuffix).",
                            providerId = profile.providerId,
                            httpStatus = code,
                        )
                    )
                }
                if (code == 429) {
                    throw EngineException(
                        EngineError.create(
                            scope = FailureScope.PROVIDER_REQUEST,
                            code = EngineErrorCode.RATE_LIMITED,
                            message = "${profile.providerId} rate-limited the request (HTTP 429, $diagSuffix).",
                            providerId = profile.providerId,
                            httpStatus = code,
                        )
                    )
                }
                if (code == 404) {
                    throw EngineException(
                        EngineError.create(
                            scope = FailureScope.SOURCE,
                            code = EngineErrorCode.NOT_FOUND,
                            message = "${profile.providerId} resource not found (HTTP 404, $diagSuffix).",
                            providerId = profile.providerId,
                            httpStatus = code,
                        )
                    )
                }
                if (code >= 400) {
                    throw EngineException(
                        EngineError.create(
                            scope = FailureScope.PROVIDER_REQUEST,
                            code = EngineErrorCode.NETWORK,
                            message = "${profile.providerId} HTTP error ($code, $diagSuffix).",
                            providerId = profile.providerId,
                            httpStatus = code,
                        )
                    )
                }

                val text = readBoundedUtf8(resp, profile.maxResponseBytes, profile.providerId)
                return BoundedHttpResponse(
                    statusCode = code,
                    finalUrl = resp.request.url.toString(),
                    body = text,
                    contentType = respContentType,
                )
            }
            if (hopResult != null) {
                previousUri = validatedUri
                currentUrl = hopResult.first
                if (hopResult.second == "GET" && currentMethod != "GET") {
                    currentMethod = "GET"
                    currentBody = null
                }
                continue
            }
        }

        throw EngineException(
            EngineError.create(
                scope = FailureScope.PROVIDER_REQUEST,
                code = EngineErrorCode.REDIRECT_BLOCKED,
                message = "${profile.providerId} exceeded redirect limit.",
                providerId = profile.providerId,
            )
        )
    }

    private fun readBoundedUtf8(response: Response, maxBytes: Int, providerId: String): String {
        val body = response.body ?: return ""
        body.byteStream().use { input ->
            val output = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            var total = 0
            while (true) {
                val read = input.read(buf)
                if (read == -1) break
                total += read
                if (total > maxBytes) {
                    throw EngineException(
                        EngineError.create(
                            scope = FailureScope.PROVIDER_REQUEST,
                            code = EngineErrorCode.MALFORMED,
                            message = "$providerId response exceeded maximum allowed size.",
                            providerId = providerId,
                        )
                    )
                }
                output.write(buf, 0, read)
            }
            return output.toString(Charsets.UTF_8.name())
        }
    }

    private suspend fun awaitCall(request: Request, providerId: String): Response =
        suspendCancellableCoroutine { cont ->
            val call = okHttpClient.newCall(request)
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    if (cont.isCancelled) return
                    val mapped = when (e) {
                        is SocketTimeoutException -> EngineError.create(
                            scope = FailureScope.PROVIDER_REQUEST,
                            code = EngineErrorCode.TIMEOUT,
                            message = "$providerId request timed out.",
                            providerId = providerId,
                        )
                        is SSLException -> EngineError.create(
                            scope = FailureScope.TLS_CAPABILITY,
                            code = EngineErrorCode.TLS_REJECTED,
                            message = "$providerId TLS handshake failed.",
                            providerId = providerId,
                        )
                        else -> EngineError.create(
                            scope = FailureScope.PROVIDER_REQUEST,
                            code = EngineErrorCode.NETWORK,
                            message = "Could not connect to $providerId.",
                            providerId = providerId,
                        )
                    }
                    cont.resumeWithException(EngineException(mapped, e))
                }

                override fun onResponse(call: Call, response: Response) {
                    cont.resume(response)
                }
            })
        }

    fun close() {
        okHttpClient.dispatcher.executorService.shutdown()
        okHttpClient.connectionPool.evictAll()
    }
}
