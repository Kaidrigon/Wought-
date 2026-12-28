/**
 * Universal, platform-independent Local Engine contract (v1).
 *
 * Shared by:
 * - Browser / cloud-backed adapter (`CloudBackedEngineClient`)
 * - Future Android Kotlin engine (Capacitor plugin bridge)
 * - Future macOS Rust engine (Tauri invoke bridge)
 *
 * Provider-specific fields must NOT leak into these shared contracts.
 */

export const ENGINE_CONTRACT_VERSION = 1 as const;
export type EngineContractVersion = typeof ENGINE_CONTRACT_VERSION;

export type CompatibilityRange = {
    current: EngineContractVersion;
    minSupported: number;
    maxSupported: number;
};

export type FailureScope =
    | "provider_health"
    | "provider_request"
    | "source"
    | "stream_access"
    | "tls_capability"
    | "stream_expired"
    | "playback_engine"
    | "cancelled";

export type EngineErrorCode =
    | "disabled"
    | "incompatible_version"
    | "unsupported"
    | "cancelled"
    | "timeout"
    | "network"
    | "access_denied"
    | "rate_limited"
    | "not_found"
    | "no_source"
    | "tls_rejected"
    | "geo_blocked"
    | "drm_protected"
    | "unsupported_codec"
    | "stream_expired"
    | "redirect_blocked"
    | "invalid_url"
    | "malformed"
    | "internal";

export type EngineError = {
    scope: FailureScope;
    code: EngineErrorCode;
    message: string;
    providerId?: string;
    sourceId?: string;
    retryable: boolean;
    canRefreshSource?: boolean;
    /** Explicit flag so one broken source never poisons overall provider health. */
    affectsProviderHealth: boolean;
    httpStatus?: number;
};

export type EngineResult<T> =
    | {
        ok: true;
        contractVersion: EngineContractVersion;
        requestId: string;
        correlationId?: string;
        data: T;
    }
    | {
        ok: false;
        contractVersion: EngineContractVersion;
        requestId: string;
        correlationId?: string;
        error: EngineError;
    };

export type MediaSourceKind = "cinema" | "anime";
export type MediaKind = "movie" | "tv";
export type AudioMode = "sub" | "dub" | "original";
export type EngineStreamFormat = "hls" | "mp4" | "dash" | "iframe" | "unknown";
export type EngineSubtitleFormat = "vtt" | "srt" | "ass" | "ssa" | "ttml" | "unknown";
export type ProviderExecutionTier = "native" | "cloud-proxy" | "iframe";

/** Stable Wought+ canonical media identity — independent of any provider ID. */
export type MediaIdentity = {
    canonicalId: string;
    mediaSource: MediaSourceKind;
    mediaType: MediaKind;
    tmdbId?: number;
    anilistId?: number;
    imdbId?: string;
    season?: number;
    episode?: number;
    titles?: string[];
    year?: number;
};

export type FallbackPolicy = {
    maxProviderAttempts: number;
    maxSourcesPerProvider: number;
    /** Strict by default (`false`): never silently switch between sub and dub. */
    allowAudioFallback: false | AudioMode[];
    stopOnScopes?: FailureScope[];
};

export type PlaybackHeaderDescriptor = {
    /** True when sensitive playback headers stay strictly inside the native engine or backend proxy. */
    hasEngineManagedHeaders: boolean;
    /** Optional non-secret playback headers safe for a trusted player/proxy boundary. */
    publicHeaders?: {
        Referer?: string;
        Origin?: string;
        "User-Agent"?: string;
    };
};

export type SubtitleAsset = {
    id: string;
    language: string;
    label: string;
    format: EngineSubtitleFormat;
    url: string;
    isDefault: boolean;
    hasEngineManagedHeaders?: boolean;
};

export type SkipWindow = {
    startSec: number;
    endSec: number;
    kind: "intro" | "outro" | "recap";
};

export type NormalizedStreamSource = {
    sourceId: string;
    providerId: string;
    serverName: string;
    format: EngineStreamFormat;
    /** Direct HTTPS URL or opaque engine/proxy reference token. */
    url: string;
    mimeType?: string;
    quality?: string;
    audio: AudioMode;
    headerInfo: PlaybackHeaderDescriptor;
    requiresProxy: boolean;
    refreshable: boolean;
    /** ISO-8601 UTC timestamp when the resolved URL expires, if known. */
    expiresAt?: string;
    subtitles: SubtitleAsset[];
    skipWindows: SkipWindow[];
    supportsSeek: boolean;
    supportsExternalSubtitles: boolean;
    /** Optional opaque token passed back to `refreshStream()` without UI inspection. */
    opaqueRefreshToken?: string;
};

export type ProviderCapabilities = {
    movies: boolean;
    tv: boolean;
    anime: boolean;
    search: boolean;
    details: boolean;
    episodes: boolean;
    streams: boolean;
    subtitles: boolean;
    audioModes: AudioMode[];
    formats: EngineStreamFormat[];
};

export type ProviderHealthSnapshot = {
    status: "unknown" | "healthy" | "degraded" | "cooling_down" | "unhealthy" | "disabled";
    consecutiveFailures: number;
    coolingDown: boolean;
    lastCheckedAt: string | null;
    lastErrorCode?: EngineErrorCode;
};

export type ProviderSummary = {
    providerId: string;
    displayName: string;
    enabled: boolean;
    executionTier: ProviderExecutionTier;
    /** Optional UI grouping: `"native"` (e.g. AniFam) or `"anivexa"` (Anivexa hub). */
    providerGroup?: "native" | "anivexa";
    requiresTlsImpersonation: boolean;
    capabilities: ProviderCapabilities;
    health: ProviderHealthSnapshot;
};

export type ProviderSearchItem = {
    providerId: string;
    externalId: string;
    title: string;
    mediaType: "movie" | "tv" | "anime";
    posterUrl: string | null;
    year: number | null;
    availableLanguages: string[];
};

export type ProviderSearchPage = {
    providerId: string;
    query: string;
    page: number;
    hasNextPage: boolean;
    items: ProviderSearchItem[];
};

export type ProviderEpisode = {
    externalId: string;
    seasonNumber: number | null;
    episodeNumber: number;
    title: string | null;
    durationSeconds: number | null;
    availableLanguages: string[];
};

export type ProviderDetails = {
    providerId: string;
    externalId: string;
    title: string;
    mediaType: "movie" | "tv" | "anime";
    totalSeasons: number | null;
    totalEpisodes: number | null;
    episodes: ProviderEpisode[];
};

export type ResolutionAttempt = {
    providerId: string;
    sourceId?: string;
    error?: EngineError;
};

export type ResolveStreamsRequest = {
    requestId: string;
    correlationId?: string;
    identity: MediaIdentity;
    audio: AudioMode;
    preferredProviderId?: string;
    providerExternalId?: string;
    policy?: Partial<FallbackPolicy>;
};

export type ResolveStreamsData = {
    selected: NormalizedStreamSource;
    candidates: NormalizedStreamSource[];
    attempts: ResolutionAttempt[];
};

export type RefreshStreamRequest = {
    requestId: string;
    correlationId?: string;
    identity: MediaIdentity;
    previousSource: Pick<
        NormalizedStreamSource,
        "providerId" | "sourceId" | "audio" | "opaqueRefreshToken"
    >;
};

export type EngineAvailability = {
    available: boolean;
    engineKind: "native-kotlin" | "native-rust" | "cloud-proxy" | "iframe-only";
    versions: CompatibilityRange;
    implementedProviders: string[];
    supportedFormats: EngineStreamFormat[];
    supportsHeaderInjection: boolean;
    supportsDash: boolean;
};

export type EngineEvent =
    | { type: "availability_changed"; availability: EngineAvailability }
    | { type: "provider_health_changed"; providerId: string; health: ProviderHealthSnapshot }
    | { type: "request_cancelled"; requestId: string };

export type EngineEventListener = (event: EngineEvent) => void;

export type LocalEngineClient = {
    getAvailability(): Promise<EngineAvailability>;
    listProviders(requestId?: string): Promise<EngineResult<ProviderSummary[]>>;
    search(req: {
        requestId: string;
        correlationId?: string;
        providerId: string;
        query: string;
        page?: number;
    }): Promise<EngineResult<ProviderSearchPage>>;
    getDetails(req: {
        requestId: string;
        correlationId?: string;
        providerId: string;
        externalId: string;
    }): Promise<EngineResult<ProviderDetails>>;
    getEpisodes(req: {
        requestId: string;
        correlationId?: string;
        providerId: string;
        externalId: string;
        season?: number;
    }): Promise<EngineResult<ProviderEpisode[]>>;
    resolveStreams(req: ResolveStreamsRequest): Promise<EngineResult<ResolveStreamsData>>;
    refreshStream(req: RefreshStreamRequest): Promise<EngineResult<NormalizedStreamSource>>;
    /** Idempotent. Discards late results and MUST NOT record provider failure. */
    cancel(requestId: string): Promise<void>;
    subscribe(listener: EngineEventListener): () => void;
};

export function createEngineError(
    params: Pick<EngineError, "scope" | "code" | "message"> &
        Partial<Omit<EngineError, "scope" | "code" | "message">>
): EngineError {
    const affectsProviderHealth =
        params.affectsProviderHealth ??
        (params.scope === "provider_health" || params.scope === "provider_request");
    const retryable =
        params.retryable ??
        (params.code === "timeout" ||
            params.code === "network" ||
            params.code === "rate_limited");

    return {
        scope: params.scope,
        code: params.code,
        message: params.message,
        providerId: params.providerId,
        sourceId: params.sourceId,
        retryable,
        canRefreshSource: params.canRefreshSource,
        affectsProviderHealth,
        httpStatus: params.httpStatus,
    };
}

export function isEngineOk<T>(
    result: EngineResult<T>
): result is Extract<EngineResult<T>, { ok: true }> {
    return result.ok;
}

export function isContractVersionCompatible(
    range: CompatibilityRange,
    clientVersion: number = ENGINE_CONTRACT_VERSION
): boolean {
    return clientVersion >= range.minSupported && clientVersion <= range.maxSupported;
}
