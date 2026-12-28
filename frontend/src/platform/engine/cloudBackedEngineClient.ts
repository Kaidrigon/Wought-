import {
    createEngineError,
    ENGINE_CONTRACT_VERSION,
    type AudioMode,
    type EngineAvailability,
    type EngineError,
    type EngineEventListener,
    type EngineResult,
    type EngineStreamFormat,
    type EngineSubtitleFormat,
    type FallbackPolicy,
    type LocalEngineClient,
    type NormalizedStreamSource,
    type ProviderDetails,
    type ProviderEpisode,
    type ProviderSearchPage,
    type ProviderSummary,
    type RefreshStreamRequest,
    type ResolutionAttempt,
    type ResolveStreamsData,
    type ResolveStreamsRequest,
    type SubtitleAsset,
} from "./engineTypes.ts";

/**
 * Narrow transport interface so `CloudBackedEngineClient` can wrap Wought+'s
 * existing AnyFilm/Anivexa API services without breaking `WatchPage` /
 * `AnimeWatchPage` AND remain 100% testable in Node without live HTTP calls.
 */
export type CloudEngineRawProvider = {
    providerId: string;
    displayName: string;
    enabled: boolean;
    supportsMovies: boolean;
    supportsTv: boolean;
    supportsAnime: boolean;
    supportsSubtitles: boolean;
    supportsDub: boolean;
    requiresTlsImpersonation?: boolean;
    formats: EngineStreamFormat[];
    coolingDown?: boolean;
    consecutiveFailures?: number;
};

export type CloudEngineRawStream = {
    sourceId: string;
    providerId: string;
    serverName: string;
    url: string;
    format: EngineStreamFormat;
    quality?: string;
    audio?: AudioMode | null;
    requiresProxy: boolean;
    hasEngineManagedHeaders?: boolean;
    expiresAt?: string;
    subtitles?: Array<{
        id?: string;
        language: string;
        label?: string;
        format?: EngineSubtitleFormat;
        url: string;
        isDefault?: boolean;
    }>;
    skipWindows?: Array<{ startSec: number; endSec: number; kind: "intro" | "outro" | "recap" }>;
};

export type CloudEngineTransport = {
    listProviders(signal: AbortSignal): Promise<CloudEngineRawProvider[]>;
    search?(
        providerId: string,
        query: string,
        page: number,
        signal: AbortSignal
    ): Promise<ProviderSearchPage>;
    getDetails?(
        providerId: string,
        externalId: string,
        signal: AbortSignal
    ): Promise<ProviderDetails | null>;
    getEpisodes?(
        providerId: string,
        externalId: string,
        season: number | undefined,
        signal: AbortSignal
    ): Promise<ProviderEpisode[]>;
    getStreams(params: {
        providerId: string;
        externalId: string;
        season?: number;
        episode?: number;
        audio: AudioMode;
        signal: AbortSignal;
    }): Promise<CloudEngineRawStream[]>;
};

export type CloudEngineClientOptions = {
    transport?: CloudEngineTransport;
    defaultPolicy?: FallbackPolicy;
};

const DEFAULT_FALLBACK_POLICY: FallbackPolicy = {
    maxProviderAttempts: 3,
    maxSourcesPerProvider: 3,
    allowAudioFallback: false,
};

function isAbortError(error: unknown): boolean {
    return (
        error instanceof Error &&
        (error.name === "AbortError" || error.message.toLowerCase().includes("abort"))
    );
}

function classifyCloudError(error: unknown, providerId?: string): EngineError {
    if (isAbortError(error)) {
        return createEngineError({
            scope: "cancelled",
            code: "cancelled",
            message: "Request cancelled.",
            providerId,
            retryable: false,
            affectsProviderHealth: false,
        });
    }

    const maybeObj =
        error && typeof error === "object"
            ? (error as { status?: number; code?: string; message?: string })
            : {};
    const status = typeof maybeObj.status === "number" ? maybeObj.status : undefined;
    const rawCode = (maybeObj.code ?? "").toLowerCase();
    const message =
        maybeObj.message ||
        (error instanceof Error ? error.message : "Cloud provider request failed.");

    if (status === 401 || status === 403 || rawCode === "upstream_access_denied") {
        return createEngineError({
            scope: "stream_access",
            code: "access_denied",
            message,
            providerId,
            httpStatus: status,
            retryable: false,
            canRefreshSource: false,
            affectsProviderHealth: false,
        });
    }
    if (status === 404 || rawCode === "media_not_found") {
        return createEngineError({
            scope: "source",
            code: "not_found",
            message,
            providerId,
            httpStatus: status,
            retryable: false,
            affectsProviderHealth: false,
        });
    }
    if (status === 429) {
        return createEngineError({
            scope: "provider_request",
            code: "rate_limited",
            message,
            providerId,
            httpStatus: status,
            retryable: true,
            affectsProviderHealth: true,
        });
    }
    if (rawCode === "timeout" || message.toLowerCase().includes("timeout")) {
        return createEngineError({
            scope: "provider_request",
            code: "timeout",
            message,
            providerId,
            httpStatus: status,
            retryable: true,
            affectsProviderHealth: true,
        });
    }
    if (rawCode === "provider_disabled" || rawCode === "integrations_disabled") {
        return createEngineError({
            scope: "provider_request",
            code: "disabled",
            message,
            providerId,
            httpStatus: status,
            retryable: false,
            affectsProviderHealth: false,
        });
    }
    return createEngineError({
        scope: "provider_request",
        code: status && status >= 500 ? "network" : "internal",
        message,
        providerId,
        httpStatus: status,
        retryable: Boolean(status && status >= 500),
        affectsProviderHealth: Boolean(status && status >= 500),
    });
}

function toNormalizedSource(
    raw: CloudEngineRawStream,
    fallbackAudio: AudioMode
): NormalizedStreamSource {
    const subtitles: SubtitleAsset[] = (raw.subtitles ?? []).map((sub, index) => ({
        id: sub.id ?? `${sub.language}-${index}`,
        language: sub.language || "und",
        label: sub.label || sub.language || `Subtitle ${index + 1}`,
        format: sub.format ?? "vtt",
        url: sub.url,
        isDefault: Boolean(sub.isDefault),
        hasEngineManagedHeaders: Boolean(raw.hasEngineManagedHeaders ?? raw.requiresProxy),
    }));

    return {
        sourceId: raw.sourceId,
        providerId: raw.providerId,
        serverName: raw.serverName,
        format: raw.format,
        url: raw.url,
        quality: raw.quality,
        audio: raw.audio ?? fallbackAudio,
        headerInfo: {
            hasEngineManagedHeaders: Boolean(raw.hasEngineManagedHeaders ?? raw.requiresProxy),
        },
        requiresProxy: raw.requiresProxy,
        refreshable: true,
        expiresAt: raw.expiresAt,
        subtitles,
        skipWindows: raw.skipWindows ?? [],
        supportsSeek: raw.format === "hls" || raw.format === "mp4" || raw.format === "dash",
        supportsExternalSubtitles: raw.format === "hls" || raw.format === "mp4" || raw.format === "dash",
    };
}

function isAudioAllowed(
    sourceAudio: AudioMode | null | undefined,
    requestedAudio: AudioMode,
    allowAudioFallback: FallbackPolicy["allowAudioFallback"]
): boolean {
    if (!sourceAudio || sourceAudio === requestedAudio) {
        return true;
    }
    if (allowAudioFallback === false) {
        return false;
    }
    return allowAudioFallback.includes(sourceAudio);
}

function createNoopTransport(): CloudEngineTransport {
    return {
        listProviders: async () => [],
        getStreams: async () => [],
    };
}

/**
 * Browser/cloud-backed implementation of `LocalEngineClient`.
 *
 * Designed as the drop-in web implementation while native Kotlin (Android) and
 * Rust (macOS) engines are implemented in later milestones. Does NOT modify or
 * replace existing iframe players, `WatchPage`, or `AnimeWatchPage`.
 */
export function createCloudBackedEngineClient(
    options: CloudEngineClientOptions = {}
): LocalEngineClient {
    const transport = options.transport ?? createNoopTransport();
    const defaultPolicy: FallbackPolicy = {
        ...DEFAULT_FALLBACK_POLICY,
        ...options.defaultPolicy,
    };

    const inFlight = new Map<string, AbortController>();
    const listeners = new Set<EngineEventListener>();

    const emit = (event: Parameters<EngineEventListener>[0]) => {
        for (const listener of listeners) {
            try {
                listener(event);
            } catch {
                // Isolate subscriber errors.
            }
        }
    };

    const track = (requestId: string): AbortController => {
        const prev = inFlight.get(requestId);
        if (prev) {
            prev.abort();
        }
        const controller = new AbortController();
        inFlight.set(requestId, controller);
        return controller;
    };

    const untrack = (requestId: string, controller: AbortController) => {
        if (inFlight.get(requestId) === controller) {
            inFlight.delete(requestId);
        }
    };

    return {
        async getAvailability(): Promise<EngineAvailability> {
            const controller = new AbortController();
            let providers: CloudEngineRawProvider[];
            try {
                providers = await transport.listProviders(controller.signal);
            } catch {
                providers = [];
            }

            const enabled = providers.filter((p) => p.enabled);
            const formats = Array.from(
                new Set(enabled.flatMap((p) => p.formats))
            );

            return {
                available: enabled.length > 0,
                engineKind: enabled.length > 0 ? "cloud-proxy" : "iframe-only",
                versions: {
                    current: ENGINE_CONTRACT_VERSION,
                    minSupported: 1,
                    maxSupported: ENGINE_CONTRACT_VERSION,
                },
                implementedProviders: enabled.map((p) => p.providerId),
                supportedFormats: formats,
                supportsHeaderInjection: false,
                supportsDash: false,
            };
        },

        async listProviders(requestId = "list-providers"): Promise<EngineResult<ProviderSummary[]>> {
            const controller = track(requestId);
            try {
                const raw = await transport.listProviders(controller.signal);
                if (controller.signal.aborted) {
                    return {
                        ok: false,
                        contractVersion: ENGINE_CONTRACT_VERSION,
                        requestId,
                        error: createEngineError({
                            scope: "cancelled",
                            code: "cancelled",
                            message: "Request cancelled.",
                            retryable: false,
                            affectsProviderHealth: false,
                        }),
                    };
                }
                const summaries: ProviderSummary[] = raw.map((p) => ({
                    providerId: p.providerId,
                    displayName: p.displayName,
                    enabled: p.enabled,
                    executionTier: "cloud-proxy",
                    requiresTlsImpersonation: Boolean(p.requiresTlsImpersonation),
                    capabilities: {
                        movies: p.supportsMovies,
                        tv: p.supportsTv,
                        anime: p.supportsAnime,
                        search: true,
                        details: true,
                        episodes: true,
                        streams: true,
                        subtitles: p.supportsSubtitles,
                        audioModes: p.supportsDub ? ["sub", "dub"] : ["sub"],
                        formats: p.formats,
                    },
                    health: {
                        status: !p.enabled
                            ? "disabled"
                            : p.coolingDown
                                ? "cooling_down"
                                : "healthy",
                        consecutiveFailures: p.consecutiveFailures ?? 0,
                        coolingDown: Boolean(p.coolingDown),
                        lastCheckedAt: null,
                    },
                }));
                return {
                    ok: true,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId,
                    data: summaries,
                };
            } catch (error) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId,
                    error: classifyCloudError(error),
                };
            } finally {
                untrack(requestId, controller);
            }
        },

        async search(req): Promise<EngineResult<ProviderSearchPage>> {
            if (!transport.search) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: createEngineError({
                        scope: "provider_request",
                        code: "unsupported",
                        message: "Cloud transport does not expose search.",
                        providerId: req.providerId,
                        retryable: false,
                        affectsProviderHealth: false,
                    }),
                };
            }
            const controller = track(req.requestId);
            try {
                const page = await transport.search(
                    req.providerId,
                    req.query,
                    req.page ?? 1,
                    controller.signal
                );
                return {
                    ok: true,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    data: page,
                };
            } catch (error) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: classifyCloudError(error, req.providerId),
                };
            } finally {
                untrack(req.requestId, controller);
            }
        },

        async getDetails(req): Promise<EngineResult<ProviderDetails>> {
            if (!transport.getDetails) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: createEngineError({
                        scope: "provider_request",
                        code: "unsupported",
                        message: "Cloud transport does not expose details.",
                        providerId: req.providerId,
                        retryable: false,
                        affectsProviderHealth: false,
                    }),
                };
            }
            const controller = track(req.requestId);
            try {
                const details = await transport.getDetails(
                    req.providerId,
                    req.externalId,
                    controller.signal
                );
                if (!details) {
                    return {
                        ok: false,
                        contractVersion: ENGINE_CONTRACT_VERSION,
                        requestId: req.requestId,
                        correlationId: req.correlationId,
                        error: createEngineError({
                            scope: "source",
                            code: "not_found",
                            message: "Media details not found.",
                            providerId: req.providerId,
                            retryable: false,
                            affectsProviderHealth: false,
                        }),
                    };
                }
                return {
                    ok: true,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    data: details,
                };
            } catch (error) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: classifyCloudError(error, req.providerId),
                };
            } finally {
                untrack(req.requestId, controller);
            }
        },

        async getEpisodes(req): Promise<EngineResult<ProviderEpisode[]>> {
            if (!transport.getEpisodes) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: createEngineError({
                        scope: "provider_request",
                        code: "unsupported",
                        message: "Cloud transport does not expose episodes.",
                        providerId: req.providerId,
                        retryable: false,
                        affectsProviderHealth: false,
                    }),
                };
            }
            const controller = track(req.requestId);
            try {
                const episodes = await transport.getEpisodes(
                    req.providerId,
                    req.externalId,
                    req.season,
                    controller.signal
                );
                return {
                    ok: true,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    data: episodes,
                };
            } catch (error) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: classifyCloudError(error, req.providerId),
                };
            } finally {
                untrack(req.requestId, controller);
            }
        },

        async resolveStreams(req: ResolveStreamsRequest): Promise<EngineResult<ResolveStreamsData>> {
            const controller = track(req.requestId);
            const policy: FallbackPolicy = {
                maxProviderAttempts:
                    req.policy?.maxProviderAttempts ?? defaultPolicy.maxProviderAttempts,
                maxSourcesPerProvider:
                    req.policy?.maxSourcesPerProvider ?? defaultPolicy.maxSourcesPerProvider,
                allowAudioFallback:
                    req.policy?.allowAudioFallback ?? defaultPolicy.allowAudioFallback,
                stopOnScopes: req.policy?.stopOnScopes ?? defaultPolicy.stopOnScopes,
            };

            const attempts: ResolutionAttempt[] = [];
            try {
                const providers = (await transport.listProviders(controller.signal)).filter(
                    (p) => p.enabled && !p.coolingDown
                );

                const ordered = req.preferredProviderId
                    ? [
                        ...providers.filter((p) => p.providerId === req.preferredProviderId),
                        ...providers.filter((p) => p.providerId !== req.preferredProviderId),
                    ]
                    : providers;

                const externalId =
                    req.providerExternalId ??
                    String(req.identity.anilistId ?? req.identity.tmdbId ?? req.identity.canonicalId);

                const budget = Math.max(1, policy.maxProviderAttempts);
                for (const provider of ordered.slice(0, budget)) {
                    if (controller.signal.aborted) {
                        return {
                            ok: false,
                            contractVersion: ENGINE_CONTRACT_VERSION,
                            requestId: req.requestId,
                            correlationId: req.correlationId,
                            error: createEngineError({
                                scope: "cancelled",
                                code: "cancelled",
                                message: "Stream resolution cancelled.",
                                retryable: false,
                                affectsProviderHealth: false,
                            }),
                        };
                    }

                    try {
                        const rawStreams = await transport.getStreams({
                            providerId: provider.providerId,
                            externalId,
                            season: req.identity.season,
                            episode: req.identity.episode,
                            audio: req.audio,
                            signal: controller.signal,
                        });

                        if (controller.signal.aborted) {
                            return {
                                ok: false,
                                contractVersion: ENGINE_CONTRACT_VERSION,
                                requestId: req.requestId,
                                correlationId: req.correlationId,
                                error: createEngineError({
                                    scope: "cancelled",
                                    code: "cancelled",
                                    message: "Stream resolution cancelled.",
                                    retryable: false,
                                    affectsProviderHealth: false,
                                }),
                            };
                        }

                        const eligible = rawStreams
                            .filter((s) =>
                                isAudioAllowed(s.audio, req.audio, policy.allowAudioFallback)
                            )
                            .slice(0, Math.max(1, policy.maxSourcesPerProvider))
                            .map((s) => toNormalizedSource(s, req.audio));

                        if (eligible.length > 0) {
                            attempts.push({
                                providerId: provider.providerId,
                                sourceId: eligible[0].sourceId,
                            });
                            return {
                                ok: true,
                                contractVersion: ENGINE_CONTRACT_VERSION,
                                requestId: req.requestId,
                                correlationId: req.correlationId,
                                data: {
                                    selected: eligible[0],
                                    candidates: eligible,
                                    attempts,
                                },
                            };
                        }

                        attempts.push({
                            providerId: provider.providerId,
                            error: createEngineError({
                                scope: "source",
                                code: "no_source",
                                message: "No matching stream found for requested audio mode.",
                                providerId: provider.providerId,
                                retryable: false,
                                affectsProviderHealth: false,
                            }),
                        });
                    } catch (error) {
                        const classified = classifyCloudError(error, provider.providerId);
                        attempts.push({ providerId: provider.providerId, error: classified });
                        if (classified.scope === "cancelled") {
                            return {
                                ok: false,
                                contractVersion: ENGINE_CONTRACT_VERSION,
                                requestId: req.requestId,
                                correlationId: req.correlationId,
                                error: classified,
                            };
                        }
                    }
                }

                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: createEngineError({
                        scope: "source",
                        code: "no_source",
                        message: "No compatible cloud-backed stream source was available.",
                        retryable: false,
                        affectsProviderHealth: false,
                    }),
                };
            } catch (error) {
                return {
                    ok: false,
                    contractVersion: ENGINE_CONTRACT_VERSION,
                    requestId: req.requestId,
                    correlationId: req.correlationId,
                    error: classifyCloudError(error),
                };
            } finally {
                untrack(req.requestId, controller);
            }
        },

        async refreshStream(req: RefreshStreamRequest): Promise<EngineResult<NormalizedStreamSource>> {
            const resolved = await this.resolveStreams({
                requestId: req.requestId,
                correlationId: req.correlationId,
                identity: req.identity,
                audio: req.previousSource.audio,
                preferredProviderId: req.previousSource.providerId,
                policy: { maxProviderAttempts: 1 },
            });
            if (!resolved.ok) {
                return resolved;
            }
            const match =
                resolved.data.candidates.find(
                    (c) => c.sourceId === req.previousSource.sourceId
                ) ?? resolved.data.selected;
            return {
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: req.requestId,
                correlationId: req.correlationId,
                data: match,
            };
        },

        async cancel(requestId: string): Promise<void> {
            const controller = inFlight.get(requestId);
            if (!controller) {
                return;
            }
            inFlight.delete(requestId);
            controller.abort();
            emit({ type: "request_cancelled", requestId });
        },

        subscribe(listener: EngineEventListener): () => void {
            listeners.add(listener);
            return () => {
                listeners.delete(listener);
            };
        },
    };
}
