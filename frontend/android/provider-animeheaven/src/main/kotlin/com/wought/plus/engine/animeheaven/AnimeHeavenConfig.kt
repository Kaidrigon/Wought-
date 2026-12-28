package com.wought.plus.engine.animeheaven

import com.wought.plus.engine.net.ProviderHeaderProfile

/**
 * Configuration for AnimeHeaven (`animeheaven.me`) grounded in
 * `Anivexa-API/providers/animeheaven.js`.
 * Pure HTML + `key` cookie on `/gate.php` returning direct MP4 URLs.
 * Sub-only, zero crypto, zero wreq.
 */
data class AnimeHeavenConfig(
    val baseUrl: String = DEFAULT_BASE_URL,
    val allowedApiHosts: Set<String> = setOf("animeheaven.me", "www.animeheaven.me"),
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
        const val PROVIDER_ID = "animeheaven"
        const val DISPLAY_NAME = "AnimeHeaven"
        const val DEFAULT_BASE_URL = "https://animeheaven.me"

        const val DEFAULT_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

        val DEFAULT_API_HEADERS: Map<String, String> = linkedMapOf(
            "User-Agent" to DEFAULT_UA,
            "Accept" to "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language" to "en-US,en;q=0.9",
            "Referer" to "$DEFAULT_BASE_URL/",
        )

        val DEFAULT_MEDIA_HEADERS: Map<String, String> = linkedMapOf(
            "User-Agent" to DEFAULT_UA,
            "Referer" to "$DEFAULT_BASE_URL/",
        )
    }
}
