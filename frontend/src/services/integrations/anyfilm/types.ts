export type AnyFilmHealthState =
    | "unknown"
    | "healthy"
    | "degraded"
    | "cooling_down"
    | "unhealthy"
    | "disabled";

export type AnyFilmMediaType = "movie" | "tv" | "anime";

export type AnyFilmStreamType = "hls" | "dash" | "mp4" | "iframe" | "unknown";

export type AnyFilmSubtitleFormat =
    | "vtt"
    | "srt"
    | "ass"
    | "ssa"
    | "hls"
    | "unknown";

export interface AnyFilmProviderCapabilities {
    movies: boolean;
    tv: boolean;
    anime: boolean;
    search: boolean;
    details: boolean;
    episodes: boolean;
    streams: boolean;
    multiple_servers: boolean;
    subtitles: boolean;
    multi_audio: boolean;
    skip_timestamps: boolean;
}

export interface AnyFilmProviderHealthStatus {
    provider_id: string;
    status: AnyFilmHealthState;
    consecutive_failures: number;
    successful_checks: number;
    last_checked_at: string | null;
    last_failure_at: string | null;
    last_success_at: string | null;
    cooling_down: boolean;
    message: string | null;
}

export interface AnyFilmProviderInfo {
    provider_id: string;
    provider_name: string;
    enabled: boolean;
    initialized: boolean;
    capabilities: AnyFilmProviderCapabilities;
    health_status: AnyFilmProviderHealthStatus;
}

export interface AnyFilmMediaItem {
    provider_id: string;
    external_id: string;
    title: string;
    media_type: AnyFilmMediaType;
    poster: string | null;
    backdrop: string | null;
    description: string | null;
    release_year: number | null;
    rating: number | null;
    genres: string[];
    available_languages: string[];
}

export interface AnyFilmEpisodeItem {
    external_id: string;
    season_number: number;
    episode_number: number;
    title: string | null;
    thumbnail: string | null;
    duration_seconds: number | null;
    is_filler: boolean | null;
    available_languages: string[];
}

export interface AnyFilmSeasonItem {
    season_number: number;
    name: string | null;
    episodes: AnyFilmEpisodeItem[];
}

export interface AnyFilmMediaDetails extends AnyFilmMediaItem {
    total_seasons: number | null;
    total_episodes: number | null;
    status: string | null;
    seasons: AnyFilmSeasonItem[];
}

export interface AnyFilmAudioTrack {
    language: string;
    label: string | null;
    is_default: boolean;
}

export interface AnyFilmSubtitleTrack {
    language: string;
    label: string | null;
    format: AnyFilmSubtitleFormat;
    url: string | null;
    is_default: boolean;
}

export interface AnyFilmSkipTimestamps {
    intro_start: number | null;
    intro_end: number | null;
    outro_start: number | null;
    outro_end: number | null;
}

export interface AnyFilmStreamSource {
    source_id: string;
    provider_id: string;
    server_name: string;
    stream_url: string;
    stream_type: AnyFilmStreamType;
    quality: string | null;
    language: string | null;
    audio_tracks: AnyFilmAudioTrack[];
    subtitles: AnyFilmSubtitleTrack[];
    required_headers: Record<string, string>;
    requires_proxy: boolean;
    expires_at: string | null;
    skip: AnyFilmSkipTimestamps | null;
}

export interface AnyFilmSearchResponse {
    provider_id: string;
    query: string;
    page: number;
    has_next_page: boolean;
    results: AnyFilmMediaItem[];
}

export interface AnyFilmEpisodesResponse {
    provider_id: string;
    external_id: string;
    season_number: number | null;
    episodes: AnyFilmEpisodeItem[];
}

export interface AnyFilmStreamsResponse {
    provider_id: string;
    external_id: string;
    season_number: number | null;
    episode_number: number | null;
    language: string | null;
    selected_source_id: string | null;
    sources: AnyFilmStreamSource[];
    subtitles: AnyFilmSubtitleTrack[];
    skip: AnyFilmSkipTimestamps | null;
}

export interface AnyFilmStatusResponse {
    enabled: boolean;
    namespace: string;
    registered_count: number;
    enabled_count: number;
}

export interface AnyFilmErrorPayload {
    error?: string;
    message?: string;
    provider_id?: string | null;
}

export interface AnyFilmNormalizedSubtitle {
    id: string;
    language: string;
    label: string;
    format: AnyFilmSubtitleFormat;
    url: string;
    isDefault: boolean;
}

export interface AnyFilmNormalizedSkip {
    introStart: number | null;
    introEnd: number | null;
    outroStart: number | null;
    outroEnd: number | null;
}

export interface AnyFilmPlaybackSource {
    sourceId: string;
    providerId: string;
    serverName: string;
    streamUrl: string;
    streamType: AnyFilmStreamType;
    quality: string | null;
    language: string | null;
    audioTracks: AnyFilmAudioTrack[];
    subtitles: AnyFilmNormalizedSubtitle[];
    skip: AnyFilmNormalizedSkip | null;
    expiresAt: string | null;
}

export interface AnyFilmResolvedEpisode {
    providerId: string;
    externalId: string;
    matchedTitle: string;
    season?: number;
    episode: number;
    language: string;
    selectedSource: AnyFilmPlaybackSource;
    sources: AnyFilmPlaybackSource[];
}

export type AnyFilmPlaybackEventStatus =
    | "playing"
    | "paused"
    | "completed"
    | "seeked"
    | "timeupdate"
    | "error";

export interface AnyFilmPlaybackEvent {
    providerId: string;
    sourceId: string;
    anilistId: number;
    episode: number;
    status: AnyFilmPlaybackEventStatus;
    currentTime: number;
    duration: number;
}
