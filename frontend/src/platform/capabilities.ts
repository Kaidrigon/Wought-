import { getCurrentPlatform } from "./platform.ts";
import type { DeviceCapabilities, PlatformId } from "./platformTypes.ts";

export type CapabilityEnvironment = {
    canPlayMp4?: boolean;
    canPlayHls?: boolean;
    supportsWebVtt?: boolean;
    supportsFullscreen?: boolean;
    supportsPictureInPicture?: boolean;
};

/** Baseline capability snapshot where every unimplemented capability is false. */
export const UNSUPPORTED_CAPABILITIES: Readonly<DeviceCapabilities> = Object.freeze({
    nativePlayback: false,
    hlsPlayback: false,
    mp4Playback: false,
    webVttSubtitles: false,
    fullscreen: false,
    pictureInPicture: false,
    hardwareBackNavigation: false,
    nativeSecureStorage: false,
    localNetworkDiscovery: false,
    localHttpServer: false,
    remoteControl: false,
    nativeNotifications: false,
});

function probeWebCapabilities(): CapabilityEnvironment {
    if (typeof window === "undefined" || typeof document === "undefined") {
        return {
            canPlayMp4: false,
            canPlayHls: false,
            supportsWebVtt: false,
            supportsFullscreen: false,
            supportsPictureInPicture: false,
        };
    }

    let canPlayMp4: boolean;
    let canPlayNativeHls: boolean;
    let supportsWebVtt: boolean;

    try {
        const video = document.createElement("video");
        canPlayMp4 =
            typeof video.canPlayType === "function" &&
            video.canPlayType("video/mp4") !== "";
        canPlayNativeHls =
            typeof video.canPlayType === "function" &&
            video.canPlayType("application/vnd.apple.mpegurl") !== "";
        supportsWebVtt = typeof HTMLTrackElement !== "undefined";
    } catch {
        canPlayMp4 = false;
        canPlayNativeHls = false;
        supportsWebVtt = false;
    }

    const hasMediaSource =
        typeof MediaSource !== "undefined" ||
        typeof (window as Window & { ManagedMediaSource?: unknown }).ManagedMediaSource !== "undefined";

    const doc = document as Document & {
        fullscreenEnabled?: boolean;
        pictureInPictureEnabled?: boolean;
    };

    return {
        canPlayMp4,
        canPlayHls: canPlayNativeHls || hasMediaSource,
        supportsWebVtt,
        supportsFullscreen: Boolean(doc.fullscreenEnabled),
        supportsPictureInPicture: Boolean(doc.pictureInPictureEnabled),
    };
}

/**
 * Returns honest, runtime-verified device capabilities.
 *
 * Non-web platforms (`android`, `ios`, `desktop`, `tizen`, `unknown`) do not
 * have implemented native adapters in Milestone B, so their capabilities
 * strictly report `false`.
 */
export function getDeviceCapabilities(
    platform: PlatformId = getCurrentPlatform(),
    envOverride?: CapabilityEnvironment
): DeviceCapabilities {
    // Capacitor Android shell supports hardware back button via @capacitor/app.
    // All other native capabilities (Media3, Keystore, LAN server, etc.) remain false.
    if (platform === "android") {
        return {
            ...UNSUPPORTED_CAPABILITIES,
            hardwareBackNavigation: true,
        };
    }

    if (platform !== "web") {
        return { ...UNSUPPORTED_CAPABILITIES };
    }

    const env = envOverride ?? probeWebCapabilities();

    return {
        ...UNSUPPORTED_CAPABILITIES,
        hlsPlayback: Boolean(env.canPlayHls),
        mp4Playback: Boolean(env.canPlayMp4),
        webVttSubtitles: Boolean(env.supportsWebVtt),
        fullscreen: Boolean(env.supportsFullscreen),
        pictureInPicture: Boolean(env.supportsPictureInPicture),
    };
}

export function hasCapability(
    key: keyof DeviceCapabilities,
    platform: PlatformId = getCurrentPlatform(),
    envOverride?: CapabilityEnvironment
): boolean {
    return getDeviceCapabilities(platform, envOverride)[key];
}
