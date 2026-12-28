/**
 * Lightweight shared playback contract for future platform-specific adapters
 * (Android Media3, macOS desktop player, Samsung Tizen receiver).
 *
 * Existing web players (`AnyFilmHlsPlayer`, `AnyFilmMp4Player`, iframe players)
 * remain unchanged in Milestone B.
 */

export type PlaybackFormat = "hls" | "mp4" | "dash" | "iframe" | "unknown";

export type PlaybackEngineKind =
    | "web-hls"
    | "web-mp4"
    | "web-iframe"
    | "native-media3"
    | "native-desktop"
    | "tv-receiver";

export type PlaybackStatus =
    | "idle"
    | "loading"
    | "ready"
    | "playing"
    | "paused"
    | "buffering"
    | "ended"
    | "error";

export type PlaybackSubtitleTrack = {
    id: string;
    label: string;
    language: string;
    url: string;
    format?: "vtt" | "srt" | "ass" | "ssa" | "unknown";
    isDefault?: boolean;
};

export type PlaybackMediaSource = {
    url: string;
    format: PlaybackFormat;
    title?: string;
    startAt?: number;
    subtitles?: PlaybackSubtitleTrack[];
    headers?: Record<string, string>;
};

export type PlaybackStateSnapshot = {
    status: PlaybackStatus;
    currentTime: number;
    duration: number;
    volume: number;
    muted: boolean;
    isFullscreen: boolean;
    error: string | null;
};

export type PlaybackEvent =
    | { type: "statechange"; state: PlaybackStateSnapshot }
    | { type: "timeupdate"; currentTime: number; duration: number }
    | { type: "ended" }
    | { type: "error"; message: string }
    | { type: "fullscreenchange"; isFullscreen: boolean };

export type PlaybackEventListener = (event: PlaybackEvent) => void;

export type PlaybackOperationResult<T = void> =
    | { ok: true; value: T }
    | { ok: false; code: "unsupported" | "not_ready" | "error"; message: string };

export type PlaybackAdapterCapabilities = {
    canSeek: boolean;
    canControlVolume: boolean;
    canControlFullscreen: boolean;
    canObserveProgress: boolean;
    supportedFormats: readonly PlaybackFormat[];
};

export type PlaybackAdapter = {
    readonly kind: PlaybackEngineKind;
    readonly capabilities: PlaybackAdapterCapabilities;
    load(source: PlaybackMediaSource): Promise<PlaybackOperationResult>;
    play(): Promise<PlaybackOperationResult>;
    pause(): Promise<PlaybackOperationResult>;
    seek(seconds: number): Promise<PlaybackOperationResult>;
    setVolume(volume: number): Promise<PlaybackOperationResult>;
    getState(): PlaybackStateSnapshot;
    enterFullscreen(): Promise<PlaybackOperationResult>;
    exitFullscreen(): Promise<PlaybackOperationResult>;
    stop(): Promise<PlaybackOperationResult>;
    subscribe(listener: PlaybackEventListener): () => void;
};
