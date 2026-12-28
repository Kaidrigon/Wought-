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
    isPlaybackSourceExpired,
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
export {
    androidNativeEngine,
    createAndroidNativeEngineClient,
    createCloudBackedEngineClient,
    createEngineError,
    ENGINE_CONTRACT_VERSION,
    isContractVersionCompatible,
    isEngineOk,
} from "./engine/index.ts";
export {
    buildProgressRecordKey,
    computeEffectiveTimestampMs,
    computeNextRetryDelayMs,
    createIndexedDbOutboxStore,
    createInMemoryOutboxStore,
    createMigrationEventId,
    createProgressEventId,
    createProgressOutboxWorker,
    DEFAULT_MAX_ACKED_RETAINED,
    DEFAULT_MAX_TOTAL_EVENTS,
    MAX_FUTURE_CLOCK_SKEW_MS,
    OUTBOX_DB_NAME,
    OUTBOX_DB_VERSION,
    OUTBOX_RETRY_DELAYS_MS,
    OUTBOX_STORE_NAME,
    PROGRESS_DEDUP_TTL_DAYS,
    resolveAckAction,
} from "./sync/index.ts";
export {
    computeDriftCorrection,
    estimateClockOffsetMs,
    validateWatchPartyClientMessage,
    validateWatchPartyServerMessage,
    WATCH_PARTY_PROTOCOL_VERSION,
} from "./watchParty/index.ts";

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
export type {
    AndroidNativeEngineClient,
    AudioMode,
    CloudEngineClientOptions,
    CloudEngineRawProvider,
    CloudEngineRawStream,
    CloudEngineTransport,
    CompatibilityRange,
    EngineAvailability,
    EngineContractVersion,
    EngineError,
    EngineErrorCode,
    EngineEvent,
    EngineEventListener,
    EngineResult,
    EngineStreamFormat,
    EngineSubtitleFormat,
    FailureScope,
    FallbackPolicy,
    LocalEngineClient,
    MediaIdentity,
    MediaKind,
    MediaSourceKind,
    NativeEnginePluginBridge,
    NormalizedStreamSource,
    PlaybackHeaderDescriptor,
    ProviderCapabilities,
    ProviderDetails,
    ProviderEpisode,
    ProviderExecutionTier,
    ProviderHealthSnapshot,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSummary,
    RefreshStreamRequest,
    ResolutionAttempt,
    ResolveStreamsData,
    ResolveStreamsRequest,
    SkipWindow,
    SubtitleAsset,
} from "./engine/index.ts";
export type {
    PlaybackLoadRequest,
    PlaybackSessionAdapter,
    PlaybackSessionEvent,
    PlaybackSessionEventListener,
    PlaybackSessionState,
} from "./playback/index.ts";
export type {
    ExtendedProgressOutboxStore,
    FlushSummary,
    OutboxStoreLimits,
    ProgressAckOutcome,
    ProgressEventAction,
    ProgressOutboxEvent,
    ProgressOutboxState,
    ProgressOutboxStore,
    ProgressOutboxWorkerOptions,
    ProgressRecordIdentity,
    ProgressServerAck,
    ProgressSyncPayload,
    ProgressSyncTransport,
} from "./sync/index.ts";
export type {
    ClockOffsetSample,
    DriftCorrection,
    ParticipantActionRequest,
    ParticipantResolveStatus,
    WatchPartyCheckpoint,
    WatchPartyClientMessage,
    WatchPartyErrorCode,
    WatchPartyParticipant,
    WatchPartyPlaybackState,
    WatchPartyProtocolVersion,
    WatchPartyRole,
    WatchPartyServerMessage,
} from "./watchParty/index.ts";
