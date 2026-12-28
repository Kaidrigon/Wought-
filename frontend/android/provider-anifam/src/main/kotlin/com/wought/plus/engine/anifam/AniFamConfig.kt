package com.wought.plus.engine.anifam

import com.wought.plus.engine.net.ProviderHeaderProfile

/**
 * Isolated configuration for AniFam grounded in Wought+ `backend/integrations/anyfilm/anifam/config.py`
 * and Phase 4.5 live verification (2026-12-25).
 */
data class AniFamConfig(
    val baseUrl: String = DEFAULT_BASE_URL,
    val maxResolveServers: Int = 3,
    val maxEpisodeCacheEntries: Int = 200,
    val allowedApiHosts: Set<String> = setOf("anifam.net"),
    val apiHeaders: Map<String, String> = DEFAULT_API_HEADERS,
) {
    fun toHeaderProfile(): ProviderHeaderProfile = ProviderHeaderProfile(
        providerId = PROVIDER_ID,
        defaultHeaders = apiHeaders,
        allowedApiHosts = allowedApiHosts,
        maxRedirects = 3,
        maxResponseBytes = 4 * 1024 * 1024,
    )

    companion object {
        const val PROVIDER_ID = "anifam"
        const val DISPLAY_NAME = "AniFam"
        const val DEFAULT_BASE_URL = "https://anifam.net"
        const val API_PREFIX = "/api/v1/app"

        val DEFAULT_API_HEADERS: Map<String, String> = linkedMapOf(
            "Accept" to "application/json",
            "x-app-version" to "20",
            "x-app-platform" to "android",
            "User-Agent" to "okhttp/4.12.0",
        )

        private val MEGAPLAY_MARKERS = listOf(
            "shiora",
            "embermeadow",
            "megaplay",
            "laggedduringcutscene",
            "imgnex",
        )

        private const val CHROME_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " +
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

        fun inferFallbackMediaHeaders(streamUrl: String): Map<String, String> {
            val lower = streamUrl.lowercase()
            return when {
                MEGAPLAY_MARKERS.any { lower.contains(it) } -> linkedMapOf(
                    "Referer" to "https://megaplay.buzz/",
                    "Origin" to "https://megaplay.buzz",
                    "User-Agent" to CHROME_UA,
                )
                lower.contains("anipixcdn") -> linkedMapOf(
                    "User-Agent" to "okhttp/4.12.0",
                )
                lower.contains("dramahot") || lower.contains("zokoanime") || lower.contains("drama1") -> linkedMapOf(
                    "Referer" to "https://zokoanime.video/",
                    "Origin" to "https://zokoanime.video",
                    "User-Agent" to "okhttp/4.12.0",
                )
                else -> emptyMap()
            }
        }
    }
}
