import {
    computeNextRetryDelayMs,
    type ProgressOutboxEvent,
    type ProgressServerAck,
} from "./progressOutboxTypes.ts";
import type { ExtendedProgressOutboxStore } from "./indexedDbOutboxStore.ts";

export type ProgressSyncTransport = {
    submitEvent(event: ProgressOutboxEvent): Promise<ProgressServerAck>;
};

export type ProgressOutboxWorkerOptions = {
    store: ExtendedProgressOutboxStore;
    transport: ProgressSyncTransport;
    maxRetries?: number;
    now?: () => number;
    isOnline?: () => boolean;
    onAuthoritativeUpdate?: (ack: ProgressServerAck) => void;
};

export type FlushSummary = {
    skippedOffline: boolean;
    skippedConcurrent: boolean;
    submitted: number;
    acked: number;
    retried: number;
    failed: number;
};

const PERMANENT_HTTP_STATUSES = new Set([400, 401, 403, 422]);

function isPermanentError(error: unknown): boolean {
    if (error && typeof error === "object" && "status" in error) {
        const status = (error as { status?: unknown }).status;
        if (typeof status === "number" && PERMANENT_HTTP_STATUSES.has(status)) {
            return true;
        }
    }
    return false;
}

/**
 * Single-flight progress outbox sync worker.
 *
 * - Never drops pending events while offline.
 * - Prevents concurrent `flush()` calls from double-submitting the same event.
 * - Reuses the exact `eventId` across retries with bounded backoff.
 * - Marks unrecoverable or max-retry events as `failed` for inspection & manual retry.
 */
export function createProgressOutboxWorker(options: ProgressOutboxWorkerOptions) {
    const maxRetries = options.maxRetries ?? 8;
    const nowMs = options.now ?? (() => Date.now());
    const isOnline =
        options.isOnline ??
        (() => (typeof navigator === "undefined" ? true : navigator.onLine !== false));

    let flushing = false;
    const activeEventIds = new Set<string>();

    return {
        async recover(): Promise<number> {
            return options.store.recoverInFlight();
        },

        async flush(): Promise<FlushSummary> {
            if (!isOnline()) {
                return {
                    skippedOffline: true,
                    skippedConcurrent: false,
                    submitted: 0,
                    acked: 0,
                    retried: 0,
                    failed: 0,
                };
            }

            if (flushing) {
                return {
                    skippedOffline: false,
                    skippedConcurrent: true,
                    submitted: 0,
                    acked: 0,
                    retried: 0,
                    failed: 0,
                };
            }

            flushing = true;
            const summary: FlushSummary = {
                skippedOffline: false,
                skippedConcurrent: false,
                submitted: 0,
                acked: 0,
                retried: 0,
                failed: 0,
            };

            try {
                const pending = await options.store.listByState("pending");
                const currentMs = nowMs();

                for (const event of pending) {
                    if (!isOnline()) {
                        break;
                    }
                    if (activeEventIds.has(event.eventId)) {
                        continue;
                    }
                    if (event.nextAttemptAt) {
                        const dueMs = Date.parse(event.nextAttemptAt);
                        if (Number.isFinite(dueMs) && dueMs > currentMs) {
                            continue;
                        }
                    }

                    activeEventIds.add(event.eventId);
                    summary.submitted += 1;

                    try {
                        const sentAtUtc = new Date(nowMs()).toISOString();
                        await options.store.markInFlight(event.eventId, sentAtUtc);

                        const ack = await options.transport.submitEvent({
                            ...event,
                            state: "in_flight",
                            clientSentAt: sentAtUtc,
                            payload: {
                                ...event.payload,
                                event_id: event.eventId,
                                record_epoch: event.recordEpoch,
                                base_server_version: event.baseServerVersion,
                                client_created_at: event.clientCreatedAt,
                                client_sent_at: sentAtUtc,
                            },
                        });

                        await options.store.acknowledge(ack);
                        options.onAuthoritativeUpdate?.(ack);
                        summary.acked += 1;
                    } catch (err) {
                        const message =
                            err instanceof Error ? err.message : "Progress sync failed.";
                        const exhausted = event.retryCount + 1 >= maxRetries;
                        if (isPermanentError(err) || exhausted) {
                            await options.store.markFailed(event.eventId, message, null);
                            summary.failed += 1;
                        } else {
                            const delayMs = computeNextRetryDelayMs(event.retryCount);
                            const nextAt = new Date(nowMs() + delayMs).toISOString();
                            await options.store.markFailed(event.eventId, message, nextAt);
                            summary.retried += 1;
                        }
                    } finally {
                        activeEventIds.delete(event.eventId);
                    }
                }
            } finally {
                flushing = false;
            }

            return summary;
        },
    };
}
