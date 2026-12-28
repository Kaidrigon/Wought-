import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
    createInMemoryOutboxStore,
    createProgressEventId,
    createProgressOutboxWorker,
    type ProgressOutboxEvent,
    type ProgressServerAck,
} from "../src/platform/index.ts";

function makeEvent(overrides: Partial<ProgressOutboxEvent> = {}): ProgressOutboxEvent {
    const eventId = overrides.eventId ?? createProgressEventId();
    return {
        eventId,
        recordKey: "cinema:movie:550",
        action: "upsert",
        recordEpoch: 0,
        baseServerVersion: null,
        localVersion: 1,
        clientCreatedAt: "2026-12-28T12:00:00.000Z",
        clientSentAt: null,
        payload: {
            media_id: "movie:550",
            media_type: "movie",
            media_source: "cinema",
            title: "Fight Club",
            poster: null,
            current_time: 180,
            duration: 600,
            completed: false,
            episode: null,
            season: null,
            total_episodes: null,
            event_id: eventId,
        },
        state: "pending",
        retryCount: 0,
        nextAttemptAt: null,
        ...overrides,
    };
}

describe("persistent progress outbox store & worker", () => {
    it("persists events, preserves stable eventId across retries, and backs off properly", async () => {
        const store = createInMemoryOutboxStore();
        const ev = makeEvent({ eventId: "evt_stable_1" });
        await store.enqueue(ev);

        let now = Date.parse("2026-12-28T12:00:00.000Z");
        const seenIds: string[] = [];
        let attempts = 0;

        const worker = createProgressOutboxWorker({
            store,
            now: () => now,
            transport: {
                async submitEvent(submitted): Promise<ProgressServerAck> {
                    seenIds.push(submitted.eventId);
                    attempts += 1;
                    if (attempts === 1) {
                        throw new Error("Temporary network blip");
                    }
                    return {
                        eventId: submitted.eventId,
                        outcome: "applied",
                        serverVersion: 1,
                        recordEpoch: 0,
                        serverNowUtc: new Date(now).toISOString(),
                        authoritativeRecord: submitted.payload,
                    };
                },
            },
        });

        const first = await worker.flush();
        assert.equal(first.retried, 1);
        assert.equal(first.acked, 0);

        // Immediately retrying should respect backoff and skip.
        const tooEarly = await worker.flush();
        assert.equal(tooEarly.submitted, 0);

        // Advance past 5s backoff -> retries with exact same eventId and succeeds.
        now += 6_000;
        const second = await worker.flush();
        assert.equal(second.acked, 1);
        assert.deepEqual(seenIds, ["evt_stable_1", "evt_stable_1"]);
    });

    it("recovers abandoned in_flight events after crash/reload", async () => {
        const store = createInMemoryOutboxStore();
        await store.enqueue(makeEvent({ eventId: "evt_crash_1" }));
        await store.markInFlight("evt_crash_1", "2026-12-28T12:00:01.000Z");

        assert.equal((await store.listByState("in_flight")).length, 1);
        const recovered = await store.recoverInFlight();
        assert.equal(recovered, 1);
        const pending = await store.listByState("pending");
        assert.equal(pending.length, 1);
        assert.equal(pending[0].eventId, "evt_crash_1");
    });

    it("skips flushing while offline and prevents concurrent duplicate submissions", async () => {
        const store = createInMemoryOutboxStore();
        await store.enqueue(makeEvent({ eventId: "evt_offline_1" }));

        let online = false;
        let submitCount = 0;

        const worker = createProgressOutboxWorker({
            store,
            isOnline: () => online,
            transport: {
                async submitEvent(ev) {
                    submitCount += 1;
                    await new Promise((r) => setTimeout(r, 20));
                    return {
                        eventId: ev.eventId,
                        outcome: "applied",
                        serverVersion: 1,
                        recordEpoch: 0,
                        serverNowUtc: "2026-12-28T12:00:00.000Z",
                        authoritativeRecord: ev.payload,
                    };
                },
            },
        });

        const offlineFlush = await worker.flush();
        assert.equal(offlineFlush.skippedOffline, true);
        assert.equal(submitCount, 0);

        online = true;
        const [r1, r2] = await Promise.all([worker.flush(), worker.flush()]);
        assert.equal(submitCount, 1);
        assert.equal(r1.skippedConcurrent || r2.skippedConcurrent, true);
    });

    it("moves permanent failures to failed state and supports inspection + manual retry", async () => {
        const store = createInMemoryOutboxStore();
        await store.enqueue(makeEvent({ eventId: "evt_perm_1" }));

        let shouldFail = true;
        const worker = createProgressOutboxWorker({
            store,
            transport: {
                async submitEvent(ev) {
                    if (shouldFail) {
                        const err = new Error("Bad Request") as Error & { status: number };
                        err.status = 400;
                        throw err;
                    }
                    return {
                        eventId: ev.eventId,
                        outcome: "duplicate_ignored",
                        serverVersion: 2,
                        recordEpoch: 0,
                        serverNowUtc: "2026-12-28T12:00:00.000Z",
                        authoritativeRecord: null,
                    };
                },
            },
        });

        const res1 = await worker.flush();
        assert.equal(res1.failed, 1);
        const failedList = await store.listFailed();
        assert.equal(failedList.length, 1);
        assert.equal(failedList[0].eventId, "evt_perm_1");

        shouldFail = false;
        assert.equal(await store.retryFailed("evt_perm_1"), true);
        const res2 = await worker.flush();
        assert.equal(res2.acked, 1);
        assert.equal((await store.listFailed()).length, 0);
    });

    it("prunes oldest acked events without discarding pending events", async () => {
        const store = createInMemoryOutboxStore({ maxAckedRetained: 2, maxTotalEvents: 4 });
        for (let i = 0; i < 4; i += 1) {
            const id = `evt_ack_${i}`;
            await store.enqueue(
                makeEvent({
                    eventId: id,
                    clientCreatedAt: `2026-12-28T12:00:0${i}.000Z`,
                })
            );
            await store.acknowledge({
                eventId: id,
                outcome: "applied",
                serverVersion: i + 1,
                recordEpoch: 0,
                serverNowUtc: "2026-12-28T12:01:00.000Z",
                authoritativeRecord: null,
            });
        }
        await store.enqueue(makeEvent({ eventId: "evt_keep_pending" }));

        const acked = await store.listByState("acked");
        const pending = await store.listByState("pending");
        assert.equal(acked.length, 2);
        assert.deepEqual(
            acked.map((e) => e.eventId),
            ["evt_ack_2", "evt_ack_3"]
        );
        assert.equal(pending.length, 1);
        assert.equal(pending[0].eventId, "evt_keep_pending");
    });
});
