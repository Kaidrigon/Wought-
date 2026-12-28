package com.wought.plus.engine.core

/**
 * Common interface implemented by every device-native Kotlin provider.
 * Adding a new compatible provider requires ONLY implementing this interface
 * and registering its factory in `ProviderRegistry`.
 */
interface NativeStreamProvider {
    val providerId: String
    val displayName: String
    val capabilities: ProviderCapabilities

    suspend fun getGenres(): List<GenreItem> = emptyList()

    suspend fun search(query: String, page: Int = 1): ProviderSearchResult

    suspend fun getDetails(externalId: String): ProviderMediaDetails?

    suspend fun getEpisodes(externalId: String, season: Int = 1): List<ProviderEpisodeItem>

    /**
     * Resolve streams strictly matching [audio]. Implementations MUST NOT
     * silently substitute `dub` for `sub` (or vice versa).
     */
    suspend fun resolveStreams(
        identity: MediaIdentity,
        audio: AudioMode,
        externalId: String? = null,
    ): List<InternalResolvedSource>

    fun close() {}
}
