package com.wought.plus.engine.kaa

import com.wought.plus.engine.net.ProviderHeaderProfile

/**
 * Configuration for Kickassanime (KAA) grounded in `Anivexa-API/providers/kickassanime.js`.
 * Pure JSON REST API, zero crypto, zero cookies, zero wreq.
 */
data class KaaConfig(
    val baseUrl: String = DEFAULT_BASE_URL,
    val hlsBaseUrl: String = DEFAULT_HLS_BASE_URL,
    val allowedApiHosts: Set<String> = setOf("kaa.al"),
    val apiHeaders: Map<String, String> = DEFAULT_API_HEADERS,
    val mediaHeaders: Map<String, String> = DEFAULT_MEDIA_HEADERS,
) {
    fun toHeaderProfile(): ProviderHeaderProfile = ProviderHeaderProfile(
        providerId = PROVIDER_ID,
        defaultHeaders = apiHeaders,
        allowedApiHosts = allowedApiHosts,
        maxRedirects = 3,
        maxResponseBytes = 4 * 1024 * 1024,
    )

    companion object {
        const val PROVIDER_ID = "kaa"
        const val DISPLAY_NAME = "KAA"
        const val DEFAULT_BASE_URL = "https://kaa.al"
        const val DEFAULT_HLS_BASE_URL = "https://hls.krussdomi.com/manifest"

        const val DEFAULT_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

        val DEFAULT_API_HEADERS: Map<String, String> = linkedMapOf(
            "User-Agent" to DEFAULT_UA,
            "Accept" to "application/json",
        )

        val DEFAULT_MEDIA_HEADERS: Map<String, String> = linkedMapOf(
            "Referer" to "https://krussdomi.com/",
            "User-Agent" to DEFAULT_UA,
        )
    }
}
