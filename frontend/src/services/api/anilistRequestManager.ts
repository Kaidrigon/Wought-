/**
 * Centralized frontend AniList metadata request manager.
 *
 * Strictly separate from streaming-provider traffic (which stays device-side
 * in OkHttp/Media3). Protects AniList from duplicate StrictMode mounts,
 * rapid tab/provider switches, and HTTP 429 bursts via:
 * - In-flight Promise deduplication
 * - Shared in-memory LRU TTL cache with stale-on-error fallback
 * - Bounded concurrent upstream requests
 * - HTTP 429 `Retry-After` cooldown honoring
 * - Safe diagnostic counters (no tokens or user info)
 */

export type AniListCategory =
    | "trending"
    | "now_airing"
    | "discover"
    | "search"
    | "details"
    | "recommendations"
    | "person";

type CacheEntry<T> = {
    value: T;
    freshUntil: number;
    staleUntil: number;
};

const CATEGORY_TTLS_MS: Record<AniListCategory, { freshMs: number; staleMs: number }> = {
    trending: { freshMs: 5 * 60_000, staleMs: 30 * 60_000 },
    now_airing: { freshMs: 3 * 60_000, staleMs: 20 * 60_000 },
    discover: { freshMs: 10 * 60_000, staleMs: 45 * 60_000 },
    search: { freshMs: 5 * 60_000, staleMs: 20 * 60_000 },
    details: { freshMs: 30 * 60_000, staleMs: 2 * 60 * 60_000 },
    recommendations: { freshMs: 30 * 60_000, staleMs: 2 * 60 * 60_000 },
    person: { freshMs: 30 * 60_000, staleMs: 2 * 60 * 60_000 },
};

const MAX_CACHE_ENTRIES = 250;
const MAX_CONCURRENT = 3;
const DEFAULT_COOLDOWN_MS = 15_000;
const MAX_COOLDOWN_MS = 120_000;

export type AniListClientStats = {
    networkRequests: number;
    cacheHits: number;
    staleHits: number;
    dedupHits: number;
    rateLimitResponses: number;
    inFlight: number;
    cacheSize: number;
    cooldownRemainingMs: number;
};

export function parseRetryAfterMs(headerValue: string | null | undefined): number | null {
    if (!headerValue) return null;
    const secs = Number(headerValue.trim());
    if (!Number.isFinite(secs) || secs < 0) return null;
    return Math.min(secs * 1000, MAX_COOLDOWN_MS);
}

export function createAniListRequestManager(options?: {
    maxConcurrent?: number;
    maxEntries?: number;
    now?: () => number;
    ttls?: Partial<Record<AniListCategory, { freshMs: number; staleMs: number }>>;
}) {
    const maxConcurrent = options?.maxConcurrent ?? MAX_CONCURRENT;
    const maxEntries = options?.maxEntries ?? MAX_CACHE_ENTRIES;
    const now = options?.now ?? (() => Date.now());
    const ttls = { ...CATEGORY_TTLS_MS, ...(options?.ttls ?? {}) };

    const cache = new Map<string, CacheEntry<unknown>>();
    const inflight = new Map<string, Promise<unknown>>();
    const waitQueue: Array<() => void> = [];
    let activeCount = 0;
    let cooldownUntil = 0;

    const stats = {
        networkRequests: 0,
        cacheHits: 0,
        staleHits: 0,
        dedupHits: 0,
        rateLimitResponses: 0,
    };

    function acquireSlot(): Promise<void> {
        if (activeCount < maxConcurrent) {
            activeCount += 1;
            return Promise.resolve();
        }
        return new Promise((resolve) => {
            waitQueue.push(() => {
                activeCount += 1;
                resolve();
            });
        });
    }

    function releaseSlot(): void {
        activeCount = Math.max(0, activeCount - 1);
        const next = waitQueue.shift();
        if (next) next();
    }

    function setCache<T>(key: string, value: T, category: AniListCategory): void {
        const { freshMs, staleMs } = ttls[category];
        const ts = now();
        cache.delete(key);
        cache.set(key, {
            value,
            freshUntil: ts + freshMs,
            staleUntil: ts + staleMs,
        });
        while (cache.size > maxEntries) {
            const oldest = cache.keys().next().value;
            if (oldest === undefined) break;
            cache.delete(oldest);
        }
    }

    async function run<T>(
        category: AniListCategory,
        key: string,
        fetcher: () => Promise<Response>
    ): Promise<T> {
        const ts = now();
        const existing = cache.get(key) as CacheEntry<T> | undefined;
        if (existing && ts <= existing.freshUntil) {
            stats.cacheHits += 1;
            return existing.value;
        }
        const staleValue = existing && ts <= existing.staleUntil ? existing.value : undefined;

        if (ts < cooldownUntil) {
            if (staleValue !== undefined) {
                stats.staleHits += 1;
                return staleValue;
            }
            const waitSecs = Math.max(1, Math.ceil((cooldownUntil - ts) / 1000));
            const err = new Error(`AniList rate limit active. Retry in ${waitSecs}s.`) as Error & { status?: number };
            err.status = 429;
            throw err;
        }

        const pending = inflight.get(key) as Promise<T> | undefined;
        if (pending) {
            stats.dedupHits += 1;
            return pending;
        }

        const promise = (async () => {
            await acquireSlot();
            try {
                stats.networkRequests += 1;
                const response = await fetcher();
                if (response.status === 429) {
                    stats.rateLimitResponses += 1;
                    const waitMs = parseRetryAfterMs(response.headers.get("Retry-After")) ?? DEFAULT_COOLDOWN_MS;
                    cooldownUntil = now() + Math.max(1000, waitMs);
                    if (staleValue !== undefined) {
                        stats.staleHits += 1;
                        return staleValue;
                    }
                    const err = new Error(
                        `AniList rate limit reached (HTTP 429). Retry in ${Math.ceil(waitMs / 1000)}s.`
                    ) as Error & { status?: number };
                    err.status = 429;
                    throw err;
                }
                if (!response.ok) {
                    if (response.status >= 500 && staleValue !== undefined) {
                        stats.staleHits += 1;
                        return staleValue;
                    }
                    const errBody = await response.json().catch(() => null);
                    const detail =
                        errBody && typeof errBody === "object" && "detail" in errBody && typeof errBody.detail === "string"
                            ? errBody.detail
                            : `AniList request failed (${response.status}).`;
                    const err = new Error(detail) as Error & { status?: number };
                    err.status = response.status;
                    throw err;
                }
                const data = (await response.json()) as T;
                setCache(key, data, category);
                return data;
            } catch (err) {
                const status = err && typeof err === "object" && "status" in err ? Number((err as { status?: number }).status) : 0;
                if ((status === 0 || status >= 500 || status === 429) && staleValue !== undefined) {
                    stats.staleHits += 1;
                    return staleValue;
                }
                throw err;
            } finally {
                releaseSlot();
            }
        })();

        inflight.set(key, promise);
        try {
            return await promise;
        } finally {
            inflight.delete(key);
        }
    }

    function clear(): void {
        cache.clear();
        cooldownUntil = 0;
    }

    function getStats(): AniListClientStats {
        return {
            ...stats,
            inFlight: inflight.size,
            cacheSize: cache.size,
            cooldownRemainingMs: Math.max(0, cooldownUntil - now()),
        };
    }

    return { run, clear, getStats };
}

export const anilistRequestManager = createAniListRequestManager();
