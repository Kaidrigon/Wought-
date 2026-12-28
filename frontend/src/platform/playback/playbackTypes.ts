import type {
    EngineError,
    EngineResult,
    MediaIdentity,
    NormalizedStreamSource,
} from "../engine/engineTypes.ts";

/**
 * Lightweight shared playback contract for future platform-specific adapters
 * (Android Media3, macOS desktop player, Samsung Tizen receiver).
 *
 * Existing web players (`AnyFilmHlsPlayer`, `AnyFilmMp4Player`, iframe players)
 * remain unchanged in Milestone B and Step 1.1.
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

export type PlaybackSessionState =
    | PlaybackStatus
    | "recovering"
    | "background"
    | "disposed";

export type PlaybackSubtitleTrack = {
    id: string;
    label: string;
    language: string;
    url: string;
    format?: "vtt" | "srt" | "ass" | "ssa" | "ttml" | "unknown";
    isDefault?: boolean;
    hasEngineManagedHeaders?: boolean;
};

export type PlaybackMediaSource = {
    url: string;
    format: PlaybackFormat;
    mimeType?: string;
    title?: string;
    startAt?: number;
    expiresAt?: string;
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

/**
 * Extended Step 1.1 session-oriented playback contract (A1.1 / A1.2).
 *
 * Strictly separates playback lifecycle (load, play, replaceSource, recover,
 * audio focus, PiP, MediaSession, dispose) from provider resolution.
 */
export type PlaybackLoadRequest = {
    playbackSessionId: string;
    correlationId?: string;
    identity: MediaIdentity;
    source: NormalizedStreamSource;
    resumePositionMs?: number;
    autoPlay?: boolean;
    enableBackgroundAudio?: boolean;
    preferredSubtitleLang?: string;
    /** Strict: never silently switch between sub and dub tracks. */
    allowAudioFallback?: false;
};

export type PlaybackSessionEvent = {
    playbackSessionId: string;
    seq: number;
    timestampUtc: string;
} & (
    | { type: "statechange"; state: PlaybackSessionState }
    | { type: "timeupdate"; positionMs: number; durationMs: number; bufferedMs: number }
    | { type: "trackchange"; audioTrackId?: string; subtitleTrackId?: string | null }
    | { type: "url_expiring"; expiresAt: string; positionMs: number }
    | { type: "network_interrupted"; recovering: boolean; positionMs: number }
    | { type: "source_failed"; error: EngineError; positionMs: number }
    | { type: "fullscreenchange"; isFullscreen: boolean }
    | { type: "pipchange"; isInPip: boolean }
    | { type: "audio_focus"; state: "gained" | "lost" | "lost_transient" | "duck" }
    | { type: "ended"; positionMs: number; durationMs: number }
    | { type: "error"; error: EngineError }
    | { type: "disposed" }
);

export type PlaybackSessionEventListener = (event: PlaybackSessionEvent) => void;

export type PlaybackSessionAdapter = {
    readonly kind: PlaybackEngineKind;
    readonly capabilities: PlaybackAdapterCapabilities & {
        canPip: boolean;
        canBackgroundAudio: boolean;
        canReplaceSource: boolean;
        canSelectExternalSubtitles: boolean;
    };
    load(req: PlaybackLoadRequest): Promise<EngineResult<{ playbackSessionId: string }>>;
    replaceSource(req: {
        playbackSessionId: string;
        source: NormalizedStreamSource;
        preservePositionMs: number;
        resumePlaying: boolean;
    }): Promise<EngineResult<void>>;
    play(playbackSessionId: string): Promise<EngineResult<void>>;
    pause(playbackSessionId: string): Promise<EngineResult<void>>;
    seek(playbackSessionId: string, positionMs: number): Promise<EngineResult<void>>;
    setVolume(playbackSessionId: string, volume: number): Promise<EngineResult<void>>;
    selectSubtitle(playbackSessionId: string, trackId: string | null): Promise<EngineResult<void>>;
    selectAudio(playbackSessionId: string, trackId: string): Promise<EngineResult<void>>;
    setFullscreen(playbackSessionId: string, enabled: boolean): Promise<EngineResult<void>>;
    enterPip(playbackSessionId: string): Promise<EngineResult<void>>;
    dispose(playbackSessionId: string): Promise<void>;
    subscribe(listener: PlaybackSessionEventListener): () => void;
};

/**
 * Returns true if `expiresAt` is an ISO-8601 timestamp at or before `nowMs + skewMs`.
 */
export function isPlaybackSourceExpired(
    expiresAt: string | undefined | null,
    nowMs: number = Date.now(),
    skewMs: number = 30_000
): boolean {
    if (!expiresAt) {
        return false;
    }
    const parsedMs = Date.parse(expiresAt);
    if (!Number.isFinite(parsedMs)) {
        return false;
    }
    return parsedMs <= nowMs + skewMs;
}
