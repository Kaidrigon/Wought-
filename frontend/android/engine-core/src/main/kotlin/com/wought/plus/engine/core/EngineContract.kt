package com.wought.plus.engine.core

/**
 * Universal, platform-independent Local Engine contract (v1).
 * Mirrors `frontend/src/platform/engine/engineTypes.ts` verbatim.
 */
const val ENGINE_CONTRACT_VERSION = 1

enum class FailureScope(val wire: String) {
    PROVIDER_HEALTH("provider_health"),
    PROVIDER_REQUEST("provider_request"),
    SOURCE("source"),
    STREAM_ACCESS("stream_access"),
    TLS_CAPABILITY("tls_capability"),
    STREAM_EXPIRED("stream_expired"),
    PLAYBACK_ENGINE("playback_engine"),
    CANCELLED("cancelled"),
}

enum class EngineErrorCode(val wire: String) {
    DISABLED("disabled"),
    INCOMPATIBLE_VERSION("incompatible_version"),
    UNSUPPORTED("unsupported"),
    CANCELLED("cancelled"),
    TIMEOUT("timeout"),
    NETWORK("network"),
    ACCESS_DENIED("access_denied"),
    RATE_LIMITED("rate_limited"),
    NOT_FOUND("not_found"),
    NO_SOURCE("no_source"),
    TLS_REJECTED("tls_rejected"),
    GEO_BLOCKED("geo_blocked"),
    DRM_PROTECTED("drm_protected"),
    UNSUPPORTED_CODEC("unsupported_codec"),
    STREAM_EXPIRED("stream_expired"),
    REDIRECT_BLOCKED("redirect_blocked"),
    INVALID_URL("invalid_url"),
    MALFORMED("malformed"),
    INTERNAL("internal"),
}

data class EngineError(
    val scope: FailureScope,
    val code: EngineErrorCode,
    val message: String,
    val providerId: String? = null,
    val sourceId: String? = null,
    val retryable: Boolean,
    val canRefreshSource: Boolean = false,
    /** Explicit flag so one broken source never poisons overall provider health. */
    val affectsProviderHealth: Boolean,
    val httpStatus: Int? = null,
) {
    companion object {
        fun create(
            scope: FailureScope,
            code: EngineErrorCode,
            message: String,
            providerId: String? = null,
            sourceId: String? = null,
            httpStatus: Int? = null,
            retryable: Boolean? = null,
            canRefreshSource: Boolean = false,
        ): EngineError {
            val affectsHealth =
                scope == FailureScope.PROVIDER_HEALTH || scope == FailureScope.PROVIDER_REQUEST
            val defaultRetryable = when (scope) {
                FailureScope.CANCELLED,
                FailureScope.STREAM_ACCESS,
                FailureScope.TLS_CAPABILITY -> false
                FailureScope.STREAM_EXPIRED -> true
                else -> code == EngineErrorCode.TIMEOUT ||
                    code == EngineErrorCode.NETWORK ||
                    code == EngineErrorCode.RATE_LIMITED
            }
            return EngineError(
                scope = scope,
                code = code,
                message = message,
                providerId = providerId,
                sourceId = sourceId,
                retryable = retryable ?: defaultRetryable,
                canRefreshSource = canRefreshSource,
                affectsProviderHealth = affectsHealth,
                httpStatus = httpStatus,
            )
        }
    }
}

sealed class EngineResult<out T> {
    abstract val requestId: String
    abstract val correlationId: String?
    val contractVersion: Int = ENGINE_CONTRACT_VERSION

    data class Ok<T>(
        override val requestId: String,
        val data: T,
        override val correlationId: String? = null,
    ) : EngineResult<T>()

    data class Err(
        override val requestId: String,
        val error: EngineError,
        override val correlationId: String? = null,
    ) : EngineResult<Nothing>()
}

enum class MediaSourceKind(val wire: String) {
    CINEMA("cinema"),
    ANIME("anime"),
}

enum class MediaKind(val wire: String) {
    MOVIE("movie"),
    TV("tv"),
}

enum class AudioMode(val wire: String) {
    SUB("sub"),
    DUB("dub"),
    ORIGINAL("original");

    companion object {
        fun fromWire(value: String?): AudioMode? = when (value?.trim()?.lowercase()) {
            "sub" -> SUB
            "dub" -> DUB
            "original" -> ORIGINAL
            else -> null
        }
    }
}

enum class EngineStreamFormat(val wire: String) {
    HLS("hls"),
    MP4("mp4"),
    DASH("dash"),
    IFRAME("iframe"),
    UNKNOWN("unknown"),
}

enum class EngineSubtitleFormat(val wire: String) {
    VTT("vtt"),
    SRT("srt"),
    ASS("ass"),
    SSA("ssa"),
    TTML("ttml"),
    UNKNOWN("unknown"),
}

data class MediaIdentity(
    val canonicalId: String,
    val mediaSource: MediaSourceKind,
    val mediaType: MediaKind,
    val tmdbId: Int? = null,
    val anilistId: Int? = null,
    val imdbId: String? = null,
    val season: Int? = null,
    val episode: Int? = null,
    val titles: List<String> = emptyList(),
    val year: Int? = null,
)

data class FallbackPolicy(
    val maxProviderAttempts: Int = 2,
    val maxSourcesPerProvider: Int = 4,
    /** Strict by default: never silently switch between sub and dub. */
    val allowAudioFallback: Boolean = false,
)

data class PlaybackHeaderDescriptor(
    val hasEngineManagedHeaders: Boolean,
)

data class SubtitleAsset(
    val id: String,
    val language: String,
    val label: String,
    val format: EngineSubtitleFormat,
    val url: String,
    val isDefault: Boolean = false,
    val hasEngineManagedHeaders: Boolean = false,
)

data class SkipWindow(
    val startSec: Int,
    val endSec: Int,
    val kind: String,
)

/**
 * Safe public source model serialized across the Capacitor bridge to JS.
 * NEVER contains `Referer`, `Origin`, `User-Agent`, `Cookie`, or `Authorization`.
 */
data class NormalizedStreamSource(
    val sourceId: String,
    val providerId: String,
    val serverName: String,
    val format: EngineStreamFormat,
    val url: String,
    val mimeType: String? = null,
    val quality: String? = null,
    val audio: AudioMode,
    val headerInfo: PlaybackHeaderDescriptor,
    val requiresProxy: Boolean = false,
    val refreshable: Boolean = false,
    val expiresAt: String? = null,
    val subtitles: List<SubtitleAsset> = emptyList(),
    val skipWindows: List<SkipWindow> = emptyList(),
    val supportsSeek: Boolean = true,
    val supportsExternalSubtitles: Boolean = true,
    val opaqueRefreshToken: String? = null,
)

/**
 * Native-only playback bundle holding the real stream URL and internal headers.
 * MUST NEVER be serialized directly across the JS bridge.
 */
data class InternalResolvedSource(
    val publicSource: NormalizedStreamSource,
    val realStreamUrl: String,
    val upstreamHeaders: Map<String, String> = emptyMap(),
    val subtitleHeaders: Map<String, String> = emptyMap(),
)

data class ProviderCapabilities(
    val movies: Boolean = false,
    val tv: Boolean = false,
    val anime: Boolean = false,
    val search: Boolean = true,
    val details: Boolean = true,
    val episodes: Boolean = true,
    val streams: Boolean = true,
    val subtitles: Boolean = false,
    val dub: Boolean = false,
    val skipTimestamps: Boolean = false,
    val requiresTlsImpersonation: Boolean = false,
    val formats: List<EngineStreamFormat> = emptyList(),
)

enum class ProviderHealthState(val wire: String) {
    HEALTHY("healthy"),
    DEGRADED("degraded"),
    COOLDOWN("cooldown"),
    DISABLED("disabled"),
    UNKNOWN("unknown"),
}

data class ProviderDescriptor(
    val providerId: String,
    val displayName: String,
    val executionTier: String = "native",
    /** Optional UI grouping: `"native"` (e.g. AniFam) or `"anivexa"` (Anivexa hub). */
    val providerGroup: String = "native",
    val enabled: Boolean = true,
    val capabilities: ProviderCapabilities,
    val health: ProviderHealthState = ProviderHealthState.UNKNOWN,
    val consecutiveFailures: Int = 0,
    val cooldownUntilUtc: String? = null,
)

data class GenreItem(
    val id: Int,
    val slug: String,
    val name: String,
    val image: String? = null,
)

data class ProviderSearchItem(
    val providerId: String,
    val externalId: String,
    val title: String,
    val mediaType: MediaKind,
    val posterUrl: String? = null,
    val year: Int? = null,
    val rating: Double? = null,
    val availableLanguages: List<String> = emptyList(),
)

data class ProviderSearchResult(
    val providerId: String,
    val query: String,
    val page: Int,
    val hasNextPage: Boolean,
    val items: List<ProviderSearchItem>,
)

data class ProviderEpisodeItem(
    val externalId: String,
    val seasonNumber: Int,
    val episodeNumber: Int,
    val title: String? = null,
    val isFiller: Boolean? = null,
    val availableLanguages: List<String> = emptyList(),
)

data class ProviderMediaDetails(
    val providerId: String,
    val externalId: String,
    val title: String,
    val mediaType: MediaKind,
    val description: String? = null,
    val posterUrl: String? = null,
    val backdropUrl: String? = null,
    val rating: Double? = null,
    val status: String? = null,
    val genres: List<String> = emptyList(),
    val totalSeasons: Int? = null,
    val totalEpisodes: Int? = null,
    val availableLanguages: List<String> = emptyList(),
)

data class ResolveStreamsRequest(
    val requestId: String,
    val identity: MediaIdentity,
    val audio: AudioMode,
    val preferredProviderId: String? = null,
    val preferredSourceId: String? = null,
    val policy: FallbackPolicy = FallbackPolicy(),
    val correlationId: String? = null,
)

data class ResolveStreamsResponse(
    val selected: NormalizedStreamSource,
    val candidates: List<NormalizedStreamSource>,
    val attemptedProviders: List<String>,
    val warnings: List<String> = emptyList(),
)

class EngineException(val error: EngineError, cause: Throwable? = null) :
    RuntimeException(error.message, cause)
