package com.wought.plus.engine.net

/**
 * Immutable provider-scoped header profile kept strictly inside the native engine.
 * Never serialized across the Capacitor JS bridge or logged verbatim.
 */
data class ProviderHeaderProfile(
    val providerId: String,
    val defaultHeaders: Map<String, String> = emptyMap(),
    val allowedApiHosts: Set<String> = emptySet(),
    val maxRedirects: Int = 3,
    val maxResponseBytes: Int = 4 * 1024 * 1024,
)
