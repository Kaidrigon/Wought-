/**
 * Hardened Progress Outbox & Synchronization contracts (A1.2 specification).
 *
 * Guarantees (contract level — backend ACID transactions arrive in Step 1.2):
 * - Normal events use random UUIDv4 IDs (`evt_<uuid4>`) preserved across retries.
 * - Guest-to-account migration uses deterministic IDs (`mig_<hash>`).
 * - `recordEpoch` protects against stale replays even after the 30-day dedup TTL.
 * - Completed state is sticky within an epoch unless `explicitReset: true`.
 * - Backward-compatible with existing `POST /progress` fields.
 */

export const PROGRESS_DEDUP_TTL_DAYS = 30;
export const MAX_FUTURE_CLOCK_SKEW_MS = 5 * 60 * 1000;
export const OUTBOX_RETRY_DELAYS_MS = Object.freeze([
    5_000,
    30_000,
    120_000,
    900_000,
]);

export type ProgressEventAction = "upsert" | "complete" | "reset";

export type ProgressOutboxState =
    | "pending"
    | "in_flight"
    | "acked"
    | "failed";

export type ProgressAckOutcome =
    | "applied"
    | "duplicate_ignored"
    | "stale_ignored"
    | "stale_epoch";

export type ProgressRecordIdentity = {
    mediaSource: "cinema" | "anime";
    mediaType: "movie" | "tv";
    mediaId: string;
    season: number | null;
    episode: number | null;
};

/** Wire-compatible with existing backend `POST /progress` payload. */
export type ProgressSyncPayload = {
    media_id: string;
    media_type: "movie" | "tv";
    media_source: "cinema" | "anime";
    title: string;
    poster: string | null;
    current_time: number;
    duration: number;
    completed: boolean;
    episode: number | null;
    season: number | null;
    total_episodes: number | null;
    // Optional Step 1.2+ fields (omitted cleanly by legacy clients):
    event_id?: string;
    record_epoch?: number;
    base_server_version?: number | null;
    client_created_at?: string;
    client_sent_at?: string;
    explicit_reset?: boolean;
};

export type ProgressOutboxEvent = {
    /** Stable ID generated once at creation and reused verbatim across retries. */
    eventId: string;
    recordKey: string;
    action: ProgressEventAction;
    recordEpoch: number;
    baseServerVersion: number | null;
    localVersion: number;
    clientCreatedAt: string;
    clientSentAt: string | null;
    payload: ProgressSyncPayload;
    state: ProgressOutboxState;
    retryCount: number;
    nextAttemptAt: string | null;
    lastError?: string | null;
};

export type ProgressServerAck = {
    eventId: string;
    outcome: ProgressAckOutcome;
    serverVersion: number;
    recordEpoch: number;
    serverNowUtc: string;
    authoritativeRecord: ProgressSyncPayload | null;
};

export type ProgressOutboxStore = {
    enqueue(event: ProgressOutboxEvent): Promise<void>;
    listByState(state: ProgressOutboxState): Promise<ProgressOutboxEvent[]>;
    markInFlight(eventId: string, sentAtUtc: string): Promise<void>;
    recoverInFlight(): Promise<number>;
    acknowledge(ack: ProgressServerAck): Promise<void>;
    markFailed(eventId: string, error: string, nextAttemptAt: string | null): Promise<void>;
};

export function buildProgressRecordKey(identity: ProgressRecordIdentity): string {
    const season = identity.mediaType === "tv" ? (identity.season ?? 0) : 0;
    const episode = identity.mediaType === "tv" ? (identity.episode ?? 0) : 0;
    if (identity.mediaType === "movie") {
        return `${identity.mediaSource}:movie:${identity.mediaId}`;
    }
    return `${identity.mediaSource}:tv:${identity.mediaId}:s${season}:e${episode}`;
}

/** Generates a random UUIDv4 event ID prefixed with `evt_`. */
export function createProgressEventId(): string {
    if (typeof globalThis.crypto?.randomUUID === "function") {
        return `evt_${globalThis.crypto.randomUUID()}`;
    }
    // RFC4122 v4 fallback for environments lacking randomUUID.
    const bytes = new Uint8Array(16);
    if (typeof globalThis.crypto?.getRandomValues === "function") {
        globalThis.crypto.getRandomValues(bytes);
    } else {
        for (let i = 0; i < bytes.length; i += 1) {
            bytes[i] = Math.floor(Math.random() * 256);
        }
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `evt_${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/**
 * Computes a deterministic migration event ID so interrupted guest-to-account
 * migrations never create duplicates across retries.
 */
export function createMigrationEventId(params: {
    deviceId: string;
    recordKey: string;
    clientUpdatedAt: string;
    completed: boolean;
}): string {
    const input = [
        params.deviceId.trim(),
        params.recordKey.trim(),
        params.clientUpdatedAt.trim(),
        params.completed ? "1" : "0",
    ].join("|");

    // Pure synchronous FNV-1a double-64 bit hash (zero deps, deterministic across runtimes).
    let h1 = 0x811c9dc5;
    let h2 = 0x01000193;
    for (let i = 0; i < input.length; i += 1) {
        const ch = input.charCodeAt(i);
        h1 ^= ch;
        h1 = Math.imul(h1, 0x01000193) >>> 0;
        h2 ^= ch ^ (i & 0xff);
        h2 = Math.imul(h2, 0x85ebca6b) >>> 0;
    }
    return `mig_${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}`;
}

export function computeNextRetryDelayMs(retryCount: number): number {
    const idx = Math.max(0, Math.min(retryCount, OUTBOX_RETRY_DELAYS_MS.length - 1));
    return OUTBOX_RETRY_DELAYS_MS[idx];
}

/**
 * Computes server-bounded effective timestamp age to mitigate skewed device clocks.
 */
export function computeEffectiveTimestampMs(params: {
    serverNowMs: number;
    clientCreatedAtUtc: string;
    clientSentAtUtc?: string | null;
}): number {
    const createdMs = Date.parse(params.clientCreatedAtUtc);
    if (!Number.isFinite(createdMs)) {
        return params.serverNowMs;
    }

    if (params.clientSentAtUtc) {
        const sentMs = Date.parse(params.clientSentAtUtc);
        if (Number.isFinite(sentMs)) {
            const elapsedMs = Math.max(0, sentMs - createdMs);
            return Math.max(0, params.serverNowMs - elapsedMs);
        }
    }

    return Math.min(createdMs, params.serverNowMs + MAX_FUTURE_CLOCK_SKEW_MS);
}

/**
 * Contract-level rule deciding how a client handles a server ack:
 * `duplicate_ignored`, `stale_ignored`, and `stale_epoch` all safely resolve
 * the pending event as `acked` without re-sending forever.
 */
export function resolveAckAction(ack: ProgressServerAck): {
    markEventState: ProgressOutboxState;
    applyAuthoritativeRecord: boolean;
} {
    switch (ack.outcome) {
        case "applied":
            return { markEventState: "acked", applyAuthoritativeRecord: true };
        case "duplicate_ignored":
            return {
                markEventState: "acked",
                applyAuthoritativeRecord: ack.authoritativeRecord !== null,
            };
        case "stale_ignored":
        case "stale_epoch":
            return {
                markEventState: "acked",
                applyAuthoritativeRecord: ack.authoritativeRecord !== null,
            };
    }
}
