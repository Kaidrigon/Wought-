import { registerPlugin, type PluginListenerHandle } from "@capacitor/core";
import { detectPlatform } from "../platform.ts";
import {
    createEngineError,
    ENGINE_CONTRACT_VERSION,
    isContractVersionCompatible,
    type EngineAvailability,
    type EngineEventListener,
    type EngineResult,
    type LocalEngineClient,
    type NormalizedStreamSource,
    type ProviderDetails,
    type ProviderEpisode,
    type ProviderSearchPage,
    type ProviderSummary,
    type RefreshStreamRequest,
    type ResolveStreamsData,
    type ResolveStreamsRequest,
} from "./engineTypes.ts";
import type { PlaybackSessionEvent } from "../playback/playbackTypes.ts";

export type NativeEnginePluginBridge = {
    getStatus(): Promise<{
        available: boolean;
        contractVersion: number;
        minSupportedVersion: number;
        maxSupportedVersion: number;
        platform: string;
    }>;
    listProviders(options?: { requestId?: string }): Promise<EngineResult<ProviderSummary[]>>;
    search(options: {
        requestId: string;
        providerId: string;
        query: string;
        page?: number;
    }): Promise<EngineResult<ProviderSearchPage>>;
    getDetails(options: {
        requestId: string;
        providerId: string;
        externalId: string;
    }): Promise<EngineResult<ProviderDetails>>;
    getEpisodes(options: {
        requestId: string;
        providerId: string;
        externalId: string;
        season?: number;
    }): Promise<EngineResult<ProviderEpisode[]>>;
    resolveStreams(options: ResolveStreamsRequest): Promise<EngineResult<ResolveStreamsData>>;
    cancel(options: { requestId: string }): Promise<{ cancelled: boolean }>;
    startPlayback(options: {
        playbackSessionId: string;
        sourceId: string;
        title?: string;
        providerName?: string;
        audio?: string;
        format?: string;
        resumePositionMs?: number;
        autoPlay?: boolean;
        preferredSubtitleLang?: string;
        hasPrevEpisode?: boolean;
        hasNextEpisode?: boolean;
        useFallbackActivity?: boolean;
    }): Promise<EngineResult<{ playbackSessionId: string }>>;
    stopPlayback?(): Promise<{ stopped: boolean }>;
    addListener(
        eventName: "playbackEvent",
        listenerFunc: (event: PlaybackSessionEvent | Record<string, unknown>) => void
    ): Promise<PluginListenerHandle>;
};

let cachedPlugin: NativeEnginePluginBridge | null = null;

function getDefaultCapacitorBridge(): NativeEnginePluginBridge | null {
    if (detectPlatform() !== "android") {
        return null;
    }
    if (!cachedPlugin) {
        cachedPlugin = registerPlugin<NativeEnginePluginBridge>("WoughtEngine");
    }
    return cachedPlugin;
}

function unavailableAvailability(): EngineAvailability {
    return {
        available: false,
        engineKind: "iframe-only",
        versions: {
            current: ENGINE_CONTRACT_VERSION,
            minSupported: ENGINE_CONTRACT_VERSION,
            maxSupported: ENGINE_CONTRACT_VERSION,
        },
        implementedProviders: [],
        supportedFormats: ["iframe"],
        supportsHeaderInjection: false,
        supportsDash: false,
    };
}

export type NativePlaybackEvent =
    | PlaybackSessionEvent
    | {
        playbackSessionId: string;
        seq: number;
        timestampUtc: string;
        type: "navigate_episode";
        delta: number;
        positionMs?: number;
        durationMs?: number;
    };

export type AndroidNativeEngineClient = LocalEngineClient & {
    startPlayback(options: {
        playbackSessionId: string;
        sourceId: string;
        title?: string;
        providerName?: string;
        audio?: string;
        format?: string;
        resumePositionMs?: number;
        autoPlay?: boolean;
        preferredSubtitleLang?: string;
        hasPrevEpisode?: boolean;
        hasNextEpisode?: boolean;
        useFallbackActivity?: boolean;
    }): Promise<EngineResult<{ playbackSessionId: string }>>;
    stopPlayback(): Promise<{ stopped: boolean }>;
    subscribePlaybackEvents(
        listener: (event: NativePlaybackEvent) => void
    ): Promise<() => Promise<void>>;
};

/**
 * Android native Capacitor bridge client implementing the Step 1.1 `LocalEngineClient`
 * contract. Safe to import on desktop web: reports `available: false` outside Android.
 *
 * Strictly device-side: zero Render or Vercel streaming/proxy calls.
 */
export function createAndroidNativeEngineClient(
    injectedBridge?: NativeEnginePluginBridge | null
): AndroidNativeEngineClient {
    const resolveBridge = (): NativeEnginePluginBridge | null =>
        injectedBridge !== undefined ? injectedBridge : getDefaultCapacitorBridge();

    const listeners = new Set<EngineEventListener>();
    const cancelledIds = new Set<string>();

    const unavailableResult = <T>(requestId: string, correlationId?: string): EngineResult<T> => ({
        ok: false,
        contractVersion: ENGINE_CONTRACT_VERSION,
        requestId,
        correlationId,
        error: createEngineError({
            scope: "provider_health",
            code: "unsupported",
            message: "Native Android engine is unavailable on this platform.",
            affectsProviderHealth: false,
            retryable: false,
        }),
    });

    return {
        async getAvailability(): Promise<EngineAvailability> {
            const bridge = resolveBridge();
            if (!bridge) {
                return unavailableAvailability();
            }
            try {
                const status = await bridge.getStatus();
                const versions = {
                    current: ENGINE_CONTRACT_VERSION,
                    minSupported: status.minSupportedVersion,
                    maxSupported: status.maxSupportedVersion,
                };
                if (!status.available || !isContractVersionCompatible(versions)) {
                    return unavailableAvailability();
                }
                const listed = await bridge.listProviders({ requestId: "availability-list" });
                const providerIds = listed.ok ? listed.data.map((p) => p.providerId) : [];
                return {
                    available: true,
                    engineKind: "native-kotlin",
                    versions,
                    implementedProviders: providerIds,
                    supportedFormats: ["hls", "mp4", "iframe"],
                    supportsHeaderInjection: true,
                    supportsDash: false,
                };
            } catch {
                return unavailableAvailability();
            }
        },

        async listProviders(requestId = `list-${Date.now()}`): Promise<EngineResult<ProviderSummary[]>> {
            const bridge = resolveBridge();
            if (!bridge) return unavailableResult(requestId);
            return bridge.listProviders({ requestId });
        },

        async search(req): Promise<EngineResult<ProviderSearchPage>> {
            const bridge = resolveBridge();
            if (!bridge) return unavailableResult(req.requestId, req.correlationId);
            return bridge.search({
                requestId: req.requestId,
                providerId: req.providerId,
                query: req.query,
                page: req.page,
            });
        },

        async getDetails(req): Promise<EngineResult<ProviderDetails>> {
            const bridge = resolveBridge();
            if (!bridge) return unavailableResult(req.requestId, req.correlationId);
            return bridge.getDetails({
                requestId: req.requestId,
                providerId: req.providerId,
                externalId: req.externalId,
            });
        },

        async getEpisodes(req): Promise<EngineResult<ProviderEpisode[]>> {
            const bridge = resolveBridge();
            if (!bridge) return unavailableResult(req.requestId, req.correlationId);
            return bridge.getEpisodes({
                requestId: req.requestId,
                providerId: req.providerId,
                externalId: req.externalId,
                season: req.season,
            });
        },

        async resolveStreams(req: ResolveStreamsRequest): Promise<EngineResult<ResolveStreamsData>> {
            const bridge = resolveBridge();
            if (!bridge) return unavailableResult(req.requestId, req.correlationId);
            cancelledIds.delete(req.requestId);
            const res = await bridge.resolveStreams(req);
            if (cancelledIds.delete(req.requestId)) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: createEngineError({
                        scope: "cancelled",
                        code: "cancelled",
                        message: "Stream resolution cancelled.",
                        affectsProviderHealth: false,
                        retryable: false,
                    }),
                };
            }
            return res;
        },

        async refreshStream(req: RefreshStreamRequest): Promise<EngineResult<NormalizedStreamSource>> {
            const resolved = await this.resolveStreams({
                requestId: req.requestId,
                correlationId: req.correlationId,
                identity: req.identity,
                audio: req.previousSource.audio,
                preferredProviderId: req.previousSource.providerId,
            });
            if (!resolved.ok) {
                return resolved;
            }
            const matching = resolved.data.candidates.find(
                (src) => src.providerId === req.previousSource.providerId
            );
            return {
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: req.requestId,
                correlationId: req.correlationId,
                data: matching ?? resolved.data.selected,
            };
        },

        async cancel(requestId: string): Promise<void> {
            cancelledIds.add(requestId);
            const bridge = resolveBridge();
            if (bridge) {
                await bridge.cancel({ requestId }).catch(() => undefined);
            }
            for (const listener of listeners) {
                listener({ type: "request_cancelled", requestId });
            }
        },

        subscribe(listener: EngineEventListener): () => void {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },

        async startPlayback(options) {
            const bridge = resolveBridge();
            if (!bridge) {
                return unavailableResult(options.playbackSessionId);
            }
            return bridge.startPlayback(options);
        },

        async stopPlayback() {
            const bridge = resolveBridge();
            if (!bridge || !bridge.stopPlayback) {
                return { stopped: false };
            }
            return bridge.stopPlayback();
        },

        async subscribePlaybackEvents(listener) {
            const bridge = resolveBridge();
            if (!bridge) {
                return async () => undefined;
            }
            const handle = await bridge.addListener("playbackEvent", (evt) => {
                listener(evt as NativePlaybackEvent);
            });
            return async () => {
                await handle.remove();
            };
        },
    };
}

export const androidNativeEngine = createAndroidNativeEngineClient();
