"""
Centralized AniList GraphQL request manager (zero-budget, zero new dependencies).

Protects Wought+'s shared Render egress IP from AniList HTTP 429 rate limits via:
- Bounded in-memory LRU TTL cache with stale-while-error windows
- In-flight request deduplication (concurrent identical calls share 1 upstream POST)
- Bounded upstream concurrency (semaphore)
- HTTP 429 `Retry-After` honoring + global cooldown window
- Bounded exponential backoff with jitter (max 1 retry only when wait <= 3.0s)
- Shared pooled `httpx.AsyncClient`
- Safe observability counters (no secrets, tokens, or user identifiers)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)

ANILIST_GRAPHQL_URL = "https://graphql.anilist.co"

# (fresh_ttl_seconds, stale_ttl_seconds)
CATEGORY_TTLS: dict[str, tuple[float, float]] = {
    "trending": (600.0, 3600.0),          # 10 min fresh / 60 min stale
    "now_airing": (300.0, 1800.0),        # 5 min fresh / 30 min stale
    "discover": (900.0, 3600.0),          # 15 min fresh / 60 min stale
    "search": (600.0, 1800.0),            # 10 min fresh / 30 min stale
    "details": (3600.0, 21600.0),         # 60 min fresh / 6 hr stale
    "recommendations": (3600.0, 21600.0), # 60 min fresh / 6 hr stale
    "person": (3600.0, 21600.0),          # 60 min fresh / 6 hr stale
    "default": (600.0, 3600.0),           # 10 min fresh / 60 min stale
}

MAX_CACHE_ENTRIES = 500
MAX_CONCURRENT_REQUESTS = 3
MAX_RETRY_WAIT_SECONDS = 3.0
DEFAULT_COOLDOWN_SECONDS = 15.0
MAX_COOLDOWN_SECONDS = 120.0
_WS_RE = re.compile(r"\s+")


@dataclass
class _CacheEntry:
    data: dict[str, Any]
    stored_at: float
    fresh_until: float
    stale_until: float


def _parse_retry_after(raw: str | None) -> float | None:
    if not raw:
        return None
    stripped = raw.strip()
    try:
        value = float(stripped)
        if value >= 0:
            return min(value, MAX_COOLDOWN_SECONDS)
    except ValueError:
        return None
    return None


def make_cache_key(query: str, variables: dict[str, Any] | None) -> str:
    norm_query = _WS_RE.sub(" ", query).strip()
    norm_vars = json.dumps(variables or {}, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{norm_query}|{norm_vars}".encode("utf-8")).hexdigest()
    return digest


class AniListClient:
    def __init__(
        self,
        *,
        max_cache_entries: int = MAX_CACHE_ENTRIES,
        max_concurrent: int = MAX_CONCURRENT_REQUESTS,
        base_backoff_seconds: float = 0.75,
        max_retries: int = 1,
        max_retry_wait_seconds: float = MAX_RETRY_WAIT_SECONDS,
        default_cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock=time.monotonic,
        sleeper=asyncio.sleep,
        jitter_fn=random.uniform,
    ) -> None:
        self.max_cache_entries = max_cache_entries
        self.max_concurrent = max_concurrent
        self.base_backoff_seconds = base_backoff_seconds
        self.max_retries = max_retries
        self.max_retry_wait_seconds = max_retry_wait_seconds
        self.default_cooldown_seconds = default_cooldown_seconds
        self._clock = clock
        self._sleep = sleeper
        self._jitter = jitter_fn

        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._http_client: httpx.AsyncClient | None = None
        self._rate_limit_until: float = 0.0

        # Safe observability counters (no secrets or user info)
        self.requests_upstream: int = 0
        self.cache_hits: int = 0
        self.stale_hits: int = 0
        self.dedup_hits: int = 0
        self.rate_limits_429: int = 0
        self.errors: int = 0

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self.max_concurrent)
            self._semaphore_loop = loop
        return self._semaphore

    def _get_http_client(self, timeout: float) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=timeout)
        return self._http_client

    def _get_cached(self, key: str, now: float) -> tuple[_CacheEntry | None, bool]:
        entry = self._cache.get(key)
        if entry is None:
            return None, False
        if now <= entry.fresh_until:
            self._cache.move_to_end(key)
            return entry, True
        if now <= entry.stale_until:
            self._cache.move_to_end(key)
            return entry, False
        self._cache.pop(key, None)
        return None, False

    def _store(self, key: str, data: dict[str, Any], category: str, now: float) -> None:
        fresh_ttl, stale_ttl = CATEGORY_TTLS.get(category, CATEGORY_TTLS["default"])
        self._cache[key] = _CacheEntry(
            data=data,
            stored_at=now,
            fresh_until=now + fresh_ttl,
            stale_until=now + stale_ttl,
        )
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_cache_entries:
            self._cache.popitem(last=False)

    def clear_cache(self) -> None:
        self._cache.clear()
        self._rate_limit_until = 0.0

    def get_stats(self) -> dict[str, Any]:
        now = self._clock()
        return {
            "requests_upstream": self.requests_upstream,
            "cache_hits": self.cache_hits,
            "stale_hits": self.stale_hits,
            "dedup_hits": self.dedup_hits,
            "rate_limits_429": self.rate_limits_429,
            "errors": self.errors,
            "cache_size": len(self._cache),
            "cooldown_remaining_s": round(max(0.0, self._rate_limit_until - now), 2),
        }

    async def fetch(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        headers: dict[str, str],
        timeout: float = 20.0,
        category: str = "default",
    ) -> dict[str, Any]:
        key = make_cache_key(query, variables)
        now = self._clock()

        entry, is_fresh = self._get_cached(key, now)
        if entry is not None and is_fresh:
            self.cache_hits += 1
            return entry.data

        # During active AniList 429 cooldown, serve stale data or fail fast without hammering.
        if now < self._rate_limit_until:
            if entry is not None:
                self.stale_hits += 1
                return entry.data
            retry_after = max(1, int(self._rate_limit_until - now))
            raise HTTPException(
                status_code=429,
                detail="AniList rate limit reached. Please retry shortly.",
                headers={"Retry-After": str(retry_after)},
            )

        existing_task = self._inflight.get(key)
        if existing_task is not None:
            self.dedup_hits += 1
            return await asyncio.shield(existing_task)

        async def _execute() -> dict[str, Any]:
            sem = self._get_semaphore()
            async with sem:
                client = self._get_http_client(timeout)
                attempt = 0
                while True:
                    self.requests_upstream += 1
                    try:
                        response = await client.post(
                            ANILIST_GRAPHQL_URL,
                            json={"query": query, "variables": variables or {}},
                            headers=headers,
                            timeout=timeout,
                        )
                    except httpx.TimeoutException:
                        self.errors += 1
                        if entry is not None:
                            self.stale_hits += 1
                            return entry.data
                        raise HTTPException(
                            status_code=504,
                            detail="AniList is taking too long to respond.",
                        )
                    except httpx.HTTPError:
                        self.errors += 1
                        if entry is not None:
                            self.stale_hits += 1
                            return entry.data
                        raise HTTPException(
                            status_code=503,
                            detail="AniList is temporarily unavailable.",
                        )

                    if response.is_success:
                        payload = response.json()
                        if isinstance(payload, dict) and payload.get("errors"):
                            self.errors += 1
                            if entry is not None:
                                self.stale_hits += 1
                                return entry.data
                            message = payload["errors"][0].get("message")
                            raise HTTPException(
                                status_code=502,
                                detail=message or "AniList returned an error.",
                            )
                        self._store(key, payload, category, self._clock())
                        return payload

                    if response.status_code == 429:
                        self.rate_limits_429 += 1
                        parsed_wait = _parse_retry_after(response.headers.get("Retry-After"))
                        backoff = self.base_backoff_seconds * (2 ** attempt) + self._jitter(0.0, 0.25)
                        wait = parsed_wait if parsed_wait is not None else backoff

                        if attempt < self.max_retries and wait <= self.max_retry_wait_seconds:
                            attempt += 1
                            await self._sleep(wait)
                            continue

                        cooldown = parsed_wait if parsed_wait is not None else self.default_cooldown_seconds
                        self._rate_limit_until = self._clock() + min(max(cooldown, 1.0), MAX_COOLDOWN_SECONDS)
                        logger.warning(
                            "AniList 429 rate limit: category=%s cooldown=%.1fs stats=%s",
                            category,
                            cooldown,
                            self.get_stats(),
                        )
                        if entry is not None:
                            self.stale_hits += 1
                            return entry.data
                        raise HTTPException(
                            status_code=429,
                            detail="AniList rate limit reached. Please retry shortly.",
                            headers={"Retry-After": str(max(1, int(cooldown)))},
                        )

                    self.errors += 1
                    if response.status_code >= 500 and entry is not None:
                        self.stale_hits += 1
                        return entry.data

                    try:
                        error_data = response.json()
                    except Exception:
                        error_data = None
                    message = (
                        error_data.get("errors", [{}])[0].get("message")
                        if isinstance(error_data, dict) and error_data.get("errors")
                        else None
                    )
                    raise HTTPException(
                        status_code=503,
                        detail=message or "AniList is temporarily unavailable.",
                    )

        task = asyncio.create_task(_execute())
        self._inflight[key] = task
        try:
            return await task
        finally:
            self._inflight.pop(key, None)


default_anilist_client = AniListClient()
