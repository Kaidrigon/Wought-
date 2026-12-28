/**
 * Typed platform identifiers and capability contracts for Wought+.
 *
 * Only `web` is implemented today. Other identifiers reserve clean boundaries
 * for future native/TV adapters without pretending they already exist.
 */

export type PlatformId =
    | "web"
    | "android"
    | "ios"
    | "desktop"
    | "tizen"
    | "unknown";

export type PlatformRuntimeHint = {
    /** Explicit platform override for tests or future native bootstraps. */
    overridePlatform?: PlatformId;
    /** Presence of browser window & document globals. */
    hasWindow?: boolean;
    hasDocument?: boolean;
    /** Future Capacitor bridge platform string (e.g. "android", "ios", "web"). */
    capacitorPlatform?: string | null;
    /** Future Tauri desktop runtime marker. */
    isTauri?: boolean;
    /** Future Samsung Tizen runtime marker (e.g. window.tizen). */
    isTizen?: boolean;
};

export type DeviceCapabilities = {
    nativePlayback: boolean;
    hlsPlayback: boolean;
    mp4Playback: boolean;
    webVttSubtitles: boolean;
    fullscreen: boolean;
    pictureInPicture: boolean;
    hardwareBackNavigation: boolean;
    nativeSecureStorage: boolean;
    localNetworkDiscovery: boolean;
    localHttpServer: boolean;
    remoteControl: boolean;
    nativeNotifications: boolean;
};

export type PlatformConfig = {
    platform: PlatformId;
    apiBaseUrl: string;
    isProductionDefaultApi: boolean;
    capabilities: DeviceCapabilities;
};
