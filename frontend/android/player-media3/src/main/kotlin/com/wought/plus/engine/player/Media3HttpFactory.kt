package com.wought.plus.engine.player

import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.UrlSecurityPolicy
import com.wought.plus.engine.net.SharedHttpClient
import okhttp3.OkHttpClient

/**
 * Shared OkHttp client factory for Media3 playback.
 * Reuses `SharedHttpClient`'s connection pool & cookie jar while attaching:
 * - Strict redirect validation (HTTPS, no credentials, no private/LAN/metadata targets,
 *   cross-host sensitive header stripping)
 * - Disguised MPEG-TS MIME normalization (`image/jpeg` -> `video/mp2t`)
 * - Provider-scoped headers kept strictly inside the native engine
 */
object Media3HttpFactory {
    fun buildPlaybackClient(
        sharedHttpClient: SharedHttpClient,
        source: InternalResolvedSource,
        maxRedirects: Int = 3,
    ): OkHttpClient {
        val headersSnapshot = source.upstreamHeaders.toMap()
        return sharedHttpClient.okHttpClient.newBuilder()
            .followRedirects(false)
            .followSslRedirects(false)
            .addInterceptor { chain ->
                val original = chain.request()
                var currentRequest = original.newBuilder().apply {
                    for ((k, v) in headersSnapshot) {
                        header(k, v)
                    }
                }.build()
                var prevUri = currentRequest.url.toUri()

                for (hop in 0..maxRedirects) {
                    val uri = UrlSecurityPolicy.validateUrl(
                        rawUrl = currentRequest.url.toString(),
                        requireHttps = true,
                        checkDns = true,
                        providerId = source.publicSource.providerId,
                    )
                    if (hop > 0 && !UrlSecurityPolicy.isSameHost(prevUri, uri)) {
                        val builder = currentRequest.newBuilder()
                        for (sensitive in UrlSecurityPolicy.sensitiveHeaderNames()) {
                            builder.removeHeader(sensitive)
                        }
                        currentRequest = builder.build()
                    }
                    val resp = chain.proceed(currentRequest)
                    if (resp.code in listOf(301, 302, 303, 307, 308)) {
                        val location = resp.header("Location")
                        resp.close()
                        if (location.isNullOrBlank() || hop >= maxRedirects) {
                            throw java.io.IOException("Blocked or excessive media redirect.")
                        }
                        val nextUrl = currentRequest.url.resolve(location)
                            ?: throw java.io.IOException("Malformed media redirect URL.")
                        prevUri = uri
                        currentRequest = currentRequest.newBuilder().url(nextUrl).build()
                        continue
                    }
                    return@addInterceptor resp
                }
                throw java.io.IOException("Exceeded media redirect limit.")
            }
            .addNetworkInterceptor(MpegTsMimeSniffer.createInterceptor())
            .build()
    }
}
