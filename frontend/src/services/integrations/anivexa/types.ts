export type AnivexaAudioMode = "sub" | "dub";

export type AnivexaStreamType = "mp4" | "hls" | "dash" | "embed" | "unknown";

export type AnivexaSubtitleFormat = "vtt" | "srt" | "ass" | "ssa" | "ttml" | "unknown";

export interface AnivexaProviderInfo {
    provider: string;
    display_name: string;
    enabled: boolean;
    cooling_down: boolean;
    consecutive_failures: number;
    requires_wreq: boolean;
    primary_stream_types: AnivexaStreamType[];
    supports_dub: boolean;
    supports_subtitles: boolean;
    last_error: string | null;
}

export interface AnivexaProvidersResponse {
    enabled: boolean;
    providers: AnivexaProviderInfo[];
}

export interface AnivexaEpisode {
    episode_id: string;
    number: number;
    source_number: number | null;
    audio: AnivexaAudioMode;
    title: string | null;
    description: string | null;
    image: string | null;
    duration: number | null;
    is_filler: boolean | null;
    is_uncensored: boolean | null;
    air_date: string | null;
}

export interface AnivexaProviderEpisodes {
    provider: string;
    available: boolean;
    error: string | null;
    meta: Record<string, unknown>;
    sub: AnivexaEpisode[];
    dub: AnivexaEpisode[];
}

export interface AnivexaMapping {
    anilist_id: number;
    title: string | null;
    format: string | null;
    episodes: number | null;
    mal_id: number | null;
    kitsu_id: number | null;
    anidb_id: number | null;
    tmdb_id: number | null;
    tvdb_id: number | null;
    imdb_id: string | null;
    simkl_id: number | null;
    anime_planet_id: string | null;
    synonyms: string[];
}

export interface AnivexaEpisodesResponse {
    anilist_id: number;
    mappings: AnivexaMapping | null;
    providers: AnivexaProviderEpisodes[];
}

export interface AnivexaSingleProviderEpisodesResponse {
    anilist_id: number;
    provider: string;
    meta: Record<string, unknown>;
    sub: AnivexaEpisode[];
    dub: AnivexaEpisode[];
}

export interface AnivexaSubtitleTrack {
    url: string;
    label: string;
    language: string;
    format: AnivexaSubtitleFormat;
    is_default: boolean;
}

export interface AnivexaAudioTrack {
    language: string;
    label: string;
    codec: string;
    is_default: boolean;
}

export interface AnivexaSkipRange {
    start: number | null;
    end: number | null;
}

export interface AnivexaStreamSource {
    source_id: string;
    provider: string;
    server_name: string;
    stream_url: string;
    stream_type: AnivexaStreamType;
    is_direct: boolean;
    is_embed: boolean;
    quality: string | null;
    audio: AnivexaAudioMode | null;
    required_headers: Record<string, string>;
    requires_referer: boolean;
    requires_proxy: boolean;
    needs_manifest_decode: boolean;
    is_active: boolean;
    priority: number | null;
    download_url: string | null;
    embed_url: string | null;
    subtitles: AnivexaSubtitleTrack[];
    audio_tracks: AnivexaAudioTrack[];
}

export interface AnivexaFailedServer {
    name: string;
    type: string | null;
    error: string;
}

export interface AnivexaWatchResponse {
    provider: string;
    anilist_id: number;
    episode_id: string;
    episode_number: number | null;
    audio: AnivexaAudioMode;
    sources: AnivexaStreamSource[];
    subtitles: AnivexaSubtitleTrack[];
    audio_tracks: AnivexaAudioTrack[];
    intro: AnivexaSkipRange | null;
    outro: AnivexaSkipRange | null;
    failed_servers: AnivexaFailedServer[];
}
