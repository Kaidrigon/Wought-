package com.wought.plus.engine.anizone

import com.wought.plus.engine.net.ProviderHeaderProfile

/**
 * Configuration for AniZone (`anizone.to`) grounded in `Anivexa-API/providers/anizone.js`.
 * HTML + JSON + Laravel Livewire pagination, HLS + WebVTT subtitles, zero crypto, zero wreq.
 * Currently sub-only (no English dub reported by upstream).
 */
data class AniZoneConfig(
    val baseUrl: String = DEFAULT_BASE_URL,
    val allowedApiHosts: Set<String> = setOf("anizone.to", "www.anizone.to"),
    val maxEpisodePages: Int = 10,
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
        const val PROVIDER_ID = "anizone"
        const val DISPLAY_NAME = "AniZone"
        const val DEFAULT_BASE_URL = "https://anizone.to"

        const val DEFAULT_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36"

        val DEFAULT_API_HEADERS: Map<String, String> = linkedMapOf(
            "User-Agent" to DEFAULT_UA,
            "Accept-Language" to "en-US,en;q=0.9",
            "Accept" to "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer" to "$DEFAULT_BASE_URL/",
        )

        val DEFAULT_MEDIA_HEADERS: Map<String, String> = linkedMapOf(
            "User-Agent" to DEFAULT_UA,
            "Referer" to "$DEFAULT_BASE_URL/",
        )
    }
}
