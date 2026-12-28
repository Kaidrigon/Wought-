export {
    detectPlatform,
    getCurrentPlatform,
    isImplementedPlatform,
    isNativePlatform,
} from "./platform.ts";
export {
    getDeviceCapabilities,
    hasCapability,
    UNSUPPORTED_CAPABILITIES,
} from "./capabilities.ts";
export {
    buildApiUrl,
    DEFAULT_API_BASE_URL,
    getApiBaseUrl,
    getPlatformConfig,
    resolveApiBaseUrl,
} from "./platformConfig.ts";
export {
    clearAuthToken,
    createWebStorageAdapter,
    credentialStorage,
    getAuthToken,
    setAuthToken,
    storage,
    STORAGE_KEYS,
} from "./storage/storage.ts";
export {
    createUnsupportedPlaybackAdapter,
    unsupportedPlaybackOperation,
} from "./playback/index.ts";
export {
    createBrowserNavigationAdapter,
    navigation,
} from "./navigation/index.ts";
export {
    isSafeExternalUrl,
    openExternalUrl,
} from "./links/externalLinks.ts";
export { initializeAndroidBridge } from "./android/androidBridge.ts";

export type {
    DeviceCapabilities,
    PlatformConfig,
    PlatformId,
    PlatformRuntimeHint,
} from "./platformTypes.ts";
export type { CapabilityEnvironment } from "./capabilities.ts";
export type {
    RawKeyValueStorage,
    StorageAdapter,
    StorageScope,
} from "./storage/storage.ts";
export type {
    PlaybackAdapter,
    PlaybackAdapterCapabilities,
    PlaybackEngineKind,
    PlaybackEvent,
    PlaybackEventListener,
    PlaybackFormat,
    PlaybackMediaSource,
    PlaybackOperationResult,
    PlaybackStateSnapshot,
    PlaybackStatus,
    PlaybackSubtitleTrack,
} from "./playback/index.ts";
export type {
    BackNavigationHandler,
    BrowserHistoryLike,
    BrowserWindowLike,
    NavigationAdapter,
} from "./navigation/index.ts";
