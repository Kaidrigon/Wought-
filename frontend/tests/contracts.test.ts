import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
    buildProgressRecordKey,
    computeDriftCorrection,
    computeEffectiveTimestampMs,
    computeNextRetryDelayMs,
    createCloudBackedEngineClient,
    createEngineError,
    createMigrationEventId,
    createProgressEventId,
    ENGINE_CONTRACT_VERSION,
    estimateClockOffsetMs,
    isContractVersionCompatible,
    isEngineOk,
    isPlaybackSourceExpired,
    resolveAckAction,
    validateWatchPartyClientMessage,
    validateWatchPartyServerMessage,
    WATCH_PARTY_PROTOCOL_VERSION,
    type CloudEngineRawProvider,
    type CloudEngineTransport,
    type MediaIdentity,
    type ProgressServerAck,
} from "../src/platform/index.ts";

const SAMPLE_ANIME_IDENTITY: MediaIdentity = {
    canonicalId: "anime:154587:e1",
    mediaSource: "anime",
    mediaType: "tv",
    anilistId: 154587,
    episode: 1,
    titles: ["Frieren"],
    year: 2023,
};

describe("engine contract validation & error classification", () => {
    it("checks contract version compatibility safely", () => {
        assert.equal(
            isContractVersionCompatible({ current: ENGINE_CONTRACT_VERSION, minSupported: 1, maxSupported: 2 }),
            true
        );
        assert.equal(
            isContractVersionCompatible({ current: ENGINE_CONTRACT_VERSION, minSupported: 2, maxSupported: 3 }),
            false
        );
    });

    it("keeps individual source and access failures from poisoning provider health", () => {
        const sourceErr = createEngineError({
            scope: "source",
            code: "not_found",
            message: "Mirror 404",
        });
        assert.equal(sourceErr.affectsProviderHealth, false);

        const accessErr = createEngineError({
            scope: "stream_access",
            code: "access_denied",
            message: "HTTP 403",
            httpStatus: 403,
        });
        assert.equal(accessErr.affectsProviderHealth, false);
        assert.equal(accessErr.retryable, false);

        const reqErr = createEngineError({
            scope: "provider_request",
            code: "timeout",
            message: "Timed out",
        });
        assert.equal(reqErr.affectsProviderHealth, true);
        assert.equal(reqErr.retryable, true);
    });
});

describe("CloudBackedEngineClient", () => {
    it("strictly preserves requested audio mode and never silently switches sub to dub", async () => {
        const providers: CloudEngineRawProvider[] = [
            {
                providerId: "castle",
                displayName: "Castle",
                enabled: true,
                supportsMovies: true,
                supportsTv: true,
                supportsAnime: true,
                supportsSubtitles: true,
                supportsDub: true,
                formats: ["hls"],
            },
        ];

        const transport: CloudEngineTransport = {
            listProviders: async () => providers,
            getStreams: async () => [
                {
                    sourceId: "dub-only",
                    providerId: "castle",
                    serverName: "Castle Dub",
                    url: "https://wought.onrender.com/integrations/anyfilm/proxy/hls/abc",
                    format: "hls",
                    audio: "dub",
                    requiresProxy: true,
                },
            ],
        };

        const client = createCloudBackedEngineClient({ transport });
        const res = await client.resolveStreams({
            requestId: "req-strict-audio",
            identity: SAMPLE_ANIME_IDENTITY,
            audio: "sub",
        });

        assert.equal(isEngineOk(res), false);
        if (!res.ok) {
            assert.equal(res.error.code, "no_source");
            assert.equal(res.error.affectsProviderHealth, false);
        }
    });

    it("falls back to next healthy provider when first fails and respects maxProviderAttempts", async () => {
        const providers: CloudEngineRawProvider[] = [
            {
                providerId: "anifam",
                displayName: "AniFam",
                enabled: true,
                supportsMovies: false,
                supportsTv: false,
                supportsAnime: true,
                supportsSubtitles: true,
                supportsDub: true,
                formats: ["hls"],
            },
            {
                providerId: "moviebox",
                displayName: "MovieBox",
                enabled: true,
                supportsMovies: true,
                supportsTv: true,
                supportsAnime: true,
                supportsSubtitles: false,
                supportsDub: false,
                formats: ["mp4"],
            },
        ];

        const called: string[] = [];
        const transport: CloudEngineTransport = {
            listProviders: async () => providers,
            getStreams: async ({ providerId }) => {
                called.push(providerId);
                if (providerId === "anifam") {
                    const err = new Error("Forbidden") as Error & { status: number };
                    err.status = 403;
                    throw err;
                }
                return [
                    {
                        sourceId: "mb-1",
                        providerId: "moviebox",
                        serverName: "MovieBox HD",
                        url: "https://wought.onrender.com/integrations/anyfilm/proxy/moviebox/tok1",
                        format: "mp4",
                        audio: "sub",
                        requiresProxy: true,
                    },
                ];
            },
        };

        const client = createCloudBackedEngineClient({ transport });
        const res = await client.resolveStreams({
            requestId: "req-fallback",
            identity: SAMPLE_ANIME_IDENTITY,
            audio: "sub",
            policy: { maxProviderAttempts: 2 },
        });

        assert.equal(res.ok, true);
        assert.deepEqual(called, ["anifam", "moviebox"]);
        if (res.ok) {
            assert.equal(res.data.selected.providerId, "moviebox");
            assert.equal(res.data.selected.headerInfo.hasEngineManagedHeaders, true);
        }

        // With maxProviderAttempts: 1, must NOT fall back to moviebox.
        called.length = 0;
        const limited = await client.resolveStreams({
            requestId: "req-limited",
            identity: SAMPLE_ANIME_IDENTITY,
            audio: "sub",
            policy: { maxProviderAttempts: 1 },
        });
        assert.equal(limited.ok, false);
        assert.deepEqual(called, ["anifam"]);
    });

    it("supports idempotent cancellation without poisoning provider health", async () => {
        let cancelEventId: string | null = null;
        const transport: CloudEngineTransport = {
            listProviders: async () => [
                {
                    providerId: "castle",
                    displayName: "Castle",
                    enabled: true,
                    supportsMovies: true,
                    supportsTv: true,
                    supportsAnime: true,
                    supportsSubtitles: true,
                    supportsDub: true,
                    formats: ["hls"],
                },
            ],
            getStreams: ({ signal }) =>
                new Promise((_resolve, reject) => {
                    signal.addEventListener("abort", () => {
                        const err = new Error("Aborted");
                        err.name = "AbortError";
                        reject(err);
                    });
                }),
        };

        const client = createCloudBackedEngineClient({ transport });
        const unsub = client.subscribe((event) => {
            if (event.type === "request_cancelled") {
                cancelEventId = event.requestId;
            }
        });

        const promise = client.resolveStreams({
            requestId: "req-cancel",
            identity: SAMPLE_ANIME_IDENTITY,
            audio: "sub",
        });
        await client.cancel("req-cancel");
        await client.cancel("req-cancel"); // idempotent second call
        const result = await promise;
        unsub();

        assert.equal(cancelEventId, "req-cancel");
        assert.equal(result.ok, false);
        if (!result.ok) {
            assert.equal(result.error.scope, "cancelled");
            assert.equal(result.error.code, "cancelled");
            assert.equal(result.error.affectsProviderHealth, false);
        }
    });
});

describe("playback contract helpers", () => {
    it("detects expired stream URLs with skew buffer", () => {
        const now = Date.parse("2026-12-28T12:00:00Z");
        assert.equal(isPlaybackSourceExpired(undefined, now), false);
        assert.equal(isPlaybackSourceExpired("2026-12-28T12:05:00Z", now), false);
        assert.equal(isPlaybackSourceExpired("2026-12-28T12:00:20Z", now, 30_000), true);
        assert.equal(isPlaybackSourceExpired("2026-12-28T11:55:00Z", now), true);
    });
});

describe("progress outbox contract", () => {
    it("builds stable record keys matching existing cinema and anime schemas", () => {
        assert.equal(
            buildProgressRecordKey({
                mediaSource: "cinema",
                mediaType: "movie",
                mediaId: "550",
                season: null,
                episode: null,
            }),
            "cinema:movie:550"
        );
        assert.equal(
            buildProgressRecordKey({
                mediaSource: "anime",
                mediaType: "tv",
                mediaId: "154587",
                season: 1,
                episode: 3,
            }),
            "anime:tv:154587:s1:e3"
        );
    });

    it("generates unique UUIDv4 normal event IDs and deterministic migration IDs", () => {
        const e1 = createProgressEventId();
        const e2 = createProgressEventId();
        assert.match(e1, /^evt_[0-9a-f-]{36}$/i);
        assert.notEqual(e1, e2);

        const m1 = createMigrationEventId({
            deviceId: "dev-1",
            recordKey: "cinema:movie:550",
            clientUpdatedAt: "2026-12-28T10:00:00Z",
            completed: false,
        });
        const m2 = createMigrationEventId({
            deviceId: "dev-1",
            recordKey: "cinema:movie:550",
            clientUpdatedAt: "2026-12-28T10:00:00Z",
            completed: false,
        });
        const m3 = createMigrationEventId({
            deviceId: "dev-1",
            recordKey: "cinema:movie:550",
            clientUpdatedAt: "2026-12-28T10:00:00Z",
            completed: true,
        });
        assert.match(m1, /^mig_[0-9a-f]{16}$/);
        assert.equal(m1, m2);
        assert.notEqual(m1, m3);
    });

    it("handles duplicate, stale, and stale-epoch acknowledgements cleanly", () => {
        const dupAck: ProgressServerAck = {
            eventId: "evt_1",
            outcome: "duplicate_ignored",
            serverVersion: 4,
            recordEpoch: 1,
            serverNowUtc: "2026-12-28T12:00:00Z",
            authoritativeRecord: null,
        };
        assert.deepEqual(resolveAckAction(dupAck), {
            markEventState: "acked",
            applyAuthoritativeRecord: false,
        });

        const staleEpochAck: ProgressServerAck = {
            ...dupAck,
            outcome: "stale_epoch",
            recordEpoch: 2,
        };
        assert.equal(resolveAckAction(staleEpochAck).markEventState, "acked");
    });

    it("clamps skewed client clocks and applies bounded retry delays", () => {
        const serverNow = Date.parse("2026-12-28T12:00:00Z");
        // Offline 60s ago using send/create delta:
        const eff = computeEffectiveTimestampMs({
            serverNowMs: serverNow,
            clientCreatedAtUtc: "2099-01-01T00:00:00Z",
            clientSentAtUtc: "2099-01-01T00:01:00Z",
        });
        assert.equal(eff, serverNow - 60_000);

        // Retry schedule caps at 15 minutes.
        assert.equal(computeNextRetryDelayMs(0), 5_000);
        assert.equal(computeNextRetryDelayMs(1), 30_000);
        assert.equal(computeNextRetryDelayMs(99), 900_000);
    });
});

describe("Watch Party protocol contract", () => {
    it("validates client and server protocol envelopes", () => {
        assert.equal(
            validateWatchPartyClientMessage({
                v: WATCH_PARTY_PROTOCOL_VERSION,
                msgId: "m1",
                type: "HOST_SEEK",
                mediaTimeSec: 42.5,
            }).ok,
            true
        );
        assert.equal(
            validateWatchPartyClientMessage({
                v: 99,
                msgId: "m2",
                type: "HOST_PLAY",
                mediaTimeSec: 0,
            }).ok,
            false
        );
        assert.equal(
            validateWatchPartyClientMessage({
                v: WATCH_PARTY_PROTOCOL_VERSION,
                msgId: "m3",
                type: "HOST_SEEK",
                mediaTimeSec: -5,
            }).ok,
            false
        );
        assert.equal(
            validateWatchPartyServerMessage({
                v: WATCH_PARTY_PROTOCOL_VERSION,
                msgId: "s1",
                type: "CHECKPOINT",
            }).ok,
            true
        );
    });

    it("estimates clock offset and selects drift correction actions accurately", () => {
        const offset = estimateClockOffsetMs({
            t0: 1000,
            t1: 1100,
            serverNowMs: 2050,
        });
        assert.equal(offset, 1000);

        const baseCheckpoint = {
            seq: 1,
            state: "playing" as const,
            identity: SAMPLE_ANIME_IDENTITY,
            mediaTimeSec: 100,
            playbackRate: 1,
            serverAnchorMs: 10_000,
        };

        assert.equal(
            computeDriftCorrection({
                checkpoint: baseCheckpoint,
                estimatedServerNowMs: 10_300,
                localPositionSec: 100.1,
            }).action,
            "none"
        );
        assert.deepEqual(
            computeDriftCorrection({
                checkpoint: baseCheckpoint,
                estimatedServerNowMs: 11_000,
                localPositionSec: 100.0,
            }),
            { action: "nudge_rate", driftSec: 1, targetRate: 1.05 }
        );
        assert.equal(
            computeDriftCorrection({
                checkpoint: baseCheckpoint,
                estimatedServerNowMs: 15_000,
                localPositionSec: 100.0,
            }).action,
            "hard_seek"
        );
    });
});
