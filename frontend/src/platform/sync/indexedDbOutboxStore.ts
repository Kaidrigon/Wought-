import {
    resolveAckAction,
    type ProgressOutboxEvent,
    type ProgressOutboxState,
    type ProgressOutboxStore,
    type ProgressServerAck,
} from "./progressOutboxTypes.ts";

export const OUTBOX_DB_NAME = "wought_sync_v1";
export const OUTBOX_DB_VERSION = 1;
export const OUTBOX_STORE_NAME = "progress_outbox";
export const DEFAULT_MAX_ACKED_RETAINED = 50;
export const DEFAULT_MAX_TOTAL_EVENTS = 250;

export type ExtendedProgressOutboxStore = ProgressOutboxStore & {
    get(eventId: string): Promise<ProgressOutboxEvent | null>;
    listFailed(): Promise<ProgressOutboxEvent[]>;
    retryFailed(eventId: string): Promise<boolean>;
    prune(): Promise<number>;
};

export type OutboxStoreLimits = {
    maxAckedRetained?: number;
    maxTotalEvents?: number;
};

function pruneList(
    events: ProgressOutboxEvent[],
    maxAckedRetained: number,
    maxTotalEvents: number
): string[] {
    const deleteIds: string[] = [];

    const acked = events
        .filter((e) => e.state === "acked")
        .sort((a, b) => a.clientCreatedAt.localeCompare(b.clientCreatedAt));

    if (acked.length > maxAckedRetained) {
        const overflow = acked.length - maxAckedRetained;
        for (let i = 0; i < overflow; i += 1) {
            deleteIds.push(acked[i].eventId);
        }
    }

    const survivingCount = events.length - deleteIds.length;
    if (survivingCount > maxTotalEvents) {
        const deletedSet = new Set(deleteIds);
        // Never silently discard pending or in_flight events; trim remaining acked first.
        const extraAcked = acked.filter((e) => !deletedSet.has(e.eventId));
        for (const ev of extraAcked) {
            if (events.length - deleteIds.length <= maxTotalEvents) break;
            deleteIds.push(ev.eventId);
            deletedSet.add(ev.eventId);
        }
    }

    return deleteIds;
}

/**
 * Pure in-memory outbox store implementing the exact same contract as the
 * IndexedDB store. Used for unit tests and restricted environments without IDB.
 */
export function createInMemoryOutboxStore(
    limits: OutboxStoreLimits = {}
): ExtendedProgressOutboxStore {
    const maxAckedRetained = limits.maxAckedRetained ?? DEFAULT_MAX_ACKED_RETAINED;
    const maxTotalEvents = limits.maxTotalEvents ?? DEFAULT_MAX_TOTAL_EVENTS;
    const rows = new Map<string, ProgressOutboxEvent>();

    const clone = (ev: ProgressOutboxEvent): ProgressOutboxEvent => ({
        ...ev,
        payload: { ...ev.payload },
    });

    return {
        async enqueue(event: ProgressOutboxEvent): Promise<void> {
            // Preserve existing event if already stored (never overwrite stable eventId state blindly).
            if (!rows.has(event.eventId)) {
                rows.set(event.eventId, clone(event));
            }
            await this.prune();
        },

        async get(eventId: string): Promise<ProgressOutboxEvent | null> {
            const ev = rows.get(eventId);
            return ev ? clone(ev) : null;
        },

        async listByState(state: ProgressOutboxState): Promise<ProgressOutboxEvent[]> {
            return Array.from(rows.values())
                .filter((e) => e.state === state)
                .sort((a, b) => a.clientCreatedAt.localeCompare(b.clientCreatedAt))
                .map(clone);
        },

        async listFailed(): Promise<ProgressOutboxEvent[]> {
            return this.listByState("failed");
        },

        async markInFlight(eventId: string, sentAtUtc: string): Promise<void> {
            const ev = rows.get(eventId);
            if (!ev || ev.state !== "pending") return;
            rows.set(eventId, {
                ...ev,
                state: "in_flight",
                clientSentAt: sentAtUtc,
                payload: { ...ev.payload, client_sent_at: sentAtUtc },
            });
        },

        async recoverInFlight(): Promise<number> {
            let recovered = 0;
            for (const [id, ev] of rows.entries()) {
                if (ev.state === "in_flight") {
                    rows.set(id, {
                        ...ev,
                        state: "pending",
                        nextAttemptAt: null,
                    });
                    recovered += 1;
                }
            }
            return recovered;
        },

        async acknowledge(ack: ProgressServerAck): Promise<void> {
            const ev = rows.get(ack.eventId);
            if (!ev) return;
            const decision = resolveAckAction(ack);
            rows.set(ack.eventId, {
                ...ev,
                state: decision.markEventState,
                lastError: null,
                nextAttemptAt: null,
            });
            await this.prune();
        },

        async markFailed(
            eventId: string,
            error: string,
            nextAttemptAt: string | null
        ): Promise<void> {
            const ev = rows.get(eventId);
            if (!ev) return;
            const isPermanent = nextAttemptAt === null;
            rows.set(eventId, {
                ...ev,
                state: isPermanent ? "failed" : "pending",
                retryCount: ev.retryCount + 1,
                nextAttemptAt,
                lastError: error,
            });
        },

        async retryFailed(eventId: string): Promise<boolean> {
            const ev = rows.get(eventId);
            if (!ev || ev.state !== "failed") return false;
            rows.set(eventId, {
                ...ev,
                state: "pending",
                retryCount: 0,
                nextAttemptAt: null,
                lastError: null,
            });
            return true;
        },

        async prune(): Promise<number> {
            const toDelete = pruneList(
                Array.from(rows.values()),
                maxAckedRetained,
                maxTotalEvents
            );
            for (const id of toDelete) {
                rows.delete(id);
            }
            return toDelete.length;
        },
    };
}

/**
 * Browser-native IndexedDB persistent progress outbox (zero external dependencies).
 * Events survive reloads, restarts, and offline sessions.
 */
export function createIndexedDbOutboxStore(
    limits: OutboxStoreLimits = {}
): ExtendedProgressOutboxStore {
    const maxAckedRetained = limits.maxAckedRetained ?? DEFAULT_MAX_ACKED_RETAINED;
    const maxTotalEvents = limits.maxTotalEvents ?? DEFAULT_MAX_TOTAL_EVENTS;
    let dbPromise: Promise<IDBDatabase> | null = null;

    const openDb = (): Promise<IDBDatabase> => {
        if (dbPromise) return dbPromise;
        if (typeof indexedDB === "undefined") {
            return Promise.reject(new Error("IndexedDB is unavailable in this environment."));
        }
        dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
            const request = indexedDB.open(OUTBOX_DB_NAME, OUTBOX_DB_VERSION);
            request.onupgradeneeded = () => {
                const db = request.result;
                if (!db.objectStoreNames.contains(OUTBOX_STORE_NAME)) {
                    const store = db.createObjectStore(OUTBOX_STORE_NAME, {
                        keyPath: "eventId",
                    });
                    store.createIndex("by_state", "state", { unique: false });
                }
            };
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => {
                dbPromise = null;
                reject(request.error ?? new Error("Failed to open IndexedDB outbox."));
            };
        });
        return dbPromise;
    };

    const runTx = async <T>(
        mode: IDBTransactionMode,
        fn: (store: IDBObjectStore) => Promise<T>
    ): Promise<T> => {
        const db = await openDb();
        return new Promise<T>((resolve, reject) => {
            const tx = db.transaction(OUTBOX_STORE_NAME, mode);
            const store = tx.objectStore(OUTBOX_STORE_NAME);
            let result: T;
            fn(store)
                .then((val) => {
                    result = val;
                })
                .catch((err) => {
                    tx.abort();
                    reject(err);
                });
            tx.oncomplete = () => resolve(result);
            tx.onerror = () => reject(tx.error ?? new Error("IndexedDB transaction failed."));
            tx.onabort = () => reject(tx.error ?? new Error("IndexedDB transaction aborted."));
        });
    };

    const reqPromise = <T>(req: IDBRequest<T>): Promise<T> =>
        new Promise<T>((resolve, reject) => {
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(req.error ?? new Error("IndexedDB request failed."));
        });

    return {
        async enqueue(event: ProgressOutboxEvent): Promise<void> {
            await runTx("readwrite", async (store) => {
                const existing = await reqPromise<ProgressOutboxEvent | undefined>(
                    store.get(event.eventId)
                );
                if (!existing) {
                    await reqPromise(store.put(event));
                }
            });
            await this.prune();
        },

        async get(eventId: string): Promise<ProgressOutboxEvent | null> {
            return runTx("readonly", async (store) => {
                const found = await reqPromise<ProgressOutboxEvent | undefined>(
                    store.get(eventId)
                );
                return found ?? null;
            });
        },

        async listByState(state: ProgressOutboxState): Promise<ProgressOutboxEvent[]> {
            return runTx("readonly", async (store) => {
                const index = store.index("by_state");
                const items = await reqPromise<ProgressOutboxEvent[]>(index.getAll(state));
                return items.sort((a, b) => a.clientCreatedAt.localeCompare(b.clientCreatedAt));
            });
        },

        async listFailed(): Promise<ProgressOutboxEvent[]> {
            return this.listByState("failed");
        },

        async markInFlight(eventId: string, sentAtUtc: string): Promise<void> {
            await runTx("readwrite", async (store) => {
                const ev = await reqPromise<ProgressOutboxEvent | undefined>(store.get(eventId));
                if (!ev || ev.state !== "pending") return;
                await reqPromise(
                    store.put({
                        ...ev,
                        state: "in_flight",
                        clientSentAt: sentAtUtc,
                        payload: { ...ev.payload, client_sent_at: sentAtUtc },
                    })
                );
            });
        },

        async recoverInFlight(): Promise<number> {
            return runTx("readwrite", async (store) => {
                const index = store.index("by_state");
                const stuck = await reqPromise<ProgressOutboxEvent[]>(index.getAll("in_flight"));
                for (const ev of stuck) {
                    await reqPromise(
                        store.put({
                            ...ev,
                            state: "pending",
                            nextAttemptAt: null,
                        })
                    );
                }
                return stuck.length;
            });
        },

        async acknowledge(ack: ProgressServerAck): Promise<void> {
            await runTx("readwrite", async (store) => {
                const ev = await reqPromise<ProgressOutboxEvent | undefined>(store.get(ack.eventId));
                if (!ev) return;
                const decision = resolveAckAction(ack);
                await reqPromise(
                    store.put({
                        ...ev,
                        state: decision.markEventState,
                        lastError: null,
                        nextAttemptAt: null,
                    })
                );
            });
            await this.prune();
        },

        async markFailed(
            eventId: string,
            error: string,
            nextAttemptAt: string | null
        ): Promise<void> {
            await runTx("readwrite", async (store) => {
                const ev = await reqPromise<ProgressOutboxEvent | undefined>(store.get(eventId));
                if (!ev) return;
                await reqPromise(
                    store.put({
                        ...ev,
                        state: nextAttemptAt === null ? "failed" : "pending",
                        retryCount: ev.retryCount + 1,
                        nextAttemptAt,
                        lastError: error,
                    })
                );
            });
        },

        async retryFailed(eventId: string): Promise<boolean> {
            return runTx("readwrite", async (store) => {
                const ev = await reqPromise<ProgressOutboxEvent | undefined>(store.get(eventId));
                if (!ev || ev.state !== "failed") return false;
                await reqPromise(
                    store.put({
                        ...ev,
                        state: "pending",
                        retryCount: 0,
                        nextAttemptAt: null,
                        lastError: null,
                    })
                );
                return true;
            });
        },

        async prune(): Promise<number> {
            return runTx("readwrite", async (store) => {
                const all = await reqPromise<ProgressOutboxEvent[]>(store.getAll());
                const deleteIds = pruneList(all, maxAckedRetained, maxTotalEvents);
                for (const id of deleteIds) {
                    await reqPromise(store.delete(id));
                }
                return deleteIds.length;
            });
        },
    };
}
