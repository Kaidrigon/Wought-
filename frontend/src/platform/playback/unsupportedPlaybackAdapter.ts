import type {
    PlaybackAdapter,
    PlaybackEngineKind,
    PlaybackOperationResult,
    PlaybackStateSnapshot,
} from "./playbackTypes.ts";

export function unsupportedPlaybackOperation<T = void>(
    operation: string,
    kind: PlaybackEngineKind,
    reason?: string
): PlaybackOperationResult<T> {
    return {
        ok: false,
        code: "unsupported",
        message:
            reason ??
            `Playback operation "${operation}" is not supported by adapter "${kind}".`,
    };
}

/**
 * Explicit placeholder adapter for unimplemented engines (e.g. `native-media3`,
 * `native-desktop`, `tv-receiver`) or restricted iframe embeds.
 *
 * Returns structured `unsupported` results instead of throwing or faking playback.
 */
export function createUnsupportedPlaybackAdapter(
    kind: PlaybackEngineKind,
    reason?: string
): PlaybackAdapter {
    const state: PlaybackStateSnapshot = {
        status: "idle",
        currentTime: 0,
        duration: 0,
        volume: 1,
        muted: false,
        isFullscreen: false,
        error: reason ?? null,
    };

    const fail = (op: string): Promise<PlaybackOperationResult> =>
        Promise.resolve(unsupportedPlaybackOperation(op, kind, reason));

    return {
        kind,
        capabilities: {
            canSeek: false,
            canControlVolume: false,
            canControlFullscreen: false,
            canObserveProgress: false,
            supportedFormats: [],
        },
        load: () => fail("load"),
        play: () => fail("play"),
        pause: () => fail("pause"),
        seek: () => fail("seek"),
        setVolume: () => fail("setVolume"),
        getState: () => ({ ...state }),
        enterFullscreen: () => fail("enterFullscreen"),
        exitFullscreen: () => fail("exitFullscreen"),
        stop: () => fail("stop"),
        subscribe: () => () => {},
    };
}
