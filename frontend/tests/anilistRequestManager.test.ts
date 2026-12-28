import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
    createAniListRequestManager,
    parseRetryAfterMs,
} from "../src/services/api/anilistRequestManager.ts";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json", ...headers },
    });
}

describe("AniListRequestManager", () => {
    it("deduplicates simultaneous identical requests and serves fresh cache hits", async () => {
        let nowMs = 1_000;
        let networkCalls = 0;
        const manager = createAniListRequestManager({ now: () => nowMs });

        const fetcher = async () => {
            networkCalls += 1;
            await new Promise((r) => setTimeout(r, 20));
            return jsonResponse([{ anilist_id: 154587 }]);
        };

        const [a, b, c] = await Promise.all([
            manager.run("trending", "/trending/anime?page=1", fetcher),
            manager.run("trending", "/trending/anime?page=1", fetcher),
            manager.run("trending", "/trending/anime?page=1", fetcher),
        ]);
        assert.deepEqual(a, b);
        assert.deepEqual(b, c);
        assert.equal(networkCalls, 1);
        assert.equal(manager.getStats().dedupHits, 2);

        // Cache hit inside TTL makes zero network requests
        const d = await manager.run("trending", "/trending/anime?page=1", fetcher);
        assert.deepEqual(d, a);
        assert.equal(networkCalls, 1);
        assert.equal(manager.getStats().cacheHits, 1);
    });

    it("expires cache entries and avoids duplicate pagination requests", async () => {
        let nowMs = 1_000;
        let networkCalls = 0;
        const manager = createAniListRequestManager({
            now: () => nowMs,
            ttls: { search: { freshMs: 1_000, staleMs: 5_000 } },
        });

        await manager.run("search", "/search/anime?title=frieren&page=1", async () => {
            networkCalls += 1;
            return jsonResponse({ page: 1 });
        });
        await manager.run("search", "/search/anime?title=frieren&page=2", async () => {
            networkCalls += 1;
            return jsonResponse({ page: 2 });
        });
        // Repeating page 1 within TTL hits cache
        await manager.run("search", "/search/anime?title=frieren&page=1", async () => {
            networkCalls += 1;
            return jsonResponse({ page: 1 });
        });
        assert.equal(networkCalls, 2);

        // After fresh TTL expires, page 1 re-fetches
        nowMs += 2_000;
        await manager.run("search", "/search/anime?title=frieren&page=1", async () => {
            networkCalls += 1;
            return jsonResponse({ page: 1, refreshed: true });
        });
        assert.equal(networkCalls, 3);
    });

    it("bounds concurrent upstream requests", async () => {
        const manager = createAniListRequestManager({ maxConcurrent: 2 });
        let active = 0;
        let peak = 0;

        await Promise.all(
            [1, 2, 3, 4, 5].map((id) =>
                manager.run("details", `/anime/${id}`, async () => {
                    active += 1;
                    peak = Math.max(peak, active);
                    await new Promise((r) => setTimeout(r, 15));
                    active -= 1;
                    return jsonResponse({ id });
                })
            )
        );
        assert.ok(peak <= 2, `Expected peak concurrency <= 2, got ${peak}`);
    });

    it("honors HTTP 429 Retry-After cooldown and serves stale cache when available", async () => {
        assert.equal(parseRetryAfterMs("5"), 5_000);
        assert.equal(parseRetryAfterMs("999"), 120_000);
        assert.equal(parseRetryAfterMs("invalid"), null);

        let nowMs = 1_000;
        const manager = createAniListRequestManager({
            now: () => nowMs,
            ttls: { trending: { freshMs: 1_000, staleMs: 10_000 } },
        });

        await manager.run("trending", "/trending/anime?page=1", async () =>
            jsonResponse([{ anilist_id: 1 }])
        );

        // Expire fresh TTL, stay within stale window, then hit HTTP 429
        nowMs += 2_000;
        const stale = await manager.run<Array<{ anilist_id: number }>>(
            "trending",
            "/trending/anime?page=1",
            async () => jsonResponse({ detail: "Rate limit" }, 429, { "Retry-After": "10" })
        );
        assert.deepEqual(stale, [{ anilist_id: 1 }]);
        assert.equal(manager.getStats().rateLimitResponses, 1);
        assert.equal(manager.getStats().staleHits, 1);

        // Uncached request during cooldown fails immediately without firing fetcher
        let called = false;
        await assert.rejects(
            () =>
                manager.run("search", "/search/anime?title=naruto", async () => {
                    called = true;
                    return jsonResponse([]);
                }),
            /rate limit/i
        );
        assert.equal(called, false);
    });
});
