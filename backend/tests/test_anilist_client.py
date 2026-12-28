import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from anilist_client import AniListClient


class FakeResponse:
    def __init__(self, status_code: int, json_body=None, headers=None):
        self.status_code = status_code
        self._json = json_body if json_body is not None else {}
        self.headers = headers or {}
        self.is_success = 200 <= status_code < 300

    def json(self):
        return self._json


class AniListClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_deduplicates_simultaneous_requests_and_caches_result(self) -> None:
        clock_now = [100.0]
        client = AniListClient(clock=lambda: clock_now[0])
        call_count = 0

        async def slow_post(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.05)
            return FakeResponse(200, {"data": {"Page": {"media": [{"id": 1}]}}})

        fake_http = AsyncMock()
        fake_http.is_closed = False
        fake_http.post = AsyncMock(side_effect=slow_post)
        client._http_client = fake_http

        r1, r2, r3 = await asyncio.gather(
            client.fetch("query { Page { media { id } } }", {"page": 1}, headers={}, category="trending"),
            client.fetch("query  {  Page { media { id } } }", {"page": 1}, headers={}, category="trending"),
            client.fetch("query { Page { media { id } } }", {"page": 1}, headers={}, category="trending"),
        )
        self.assertEqual(r1, r2)
        self.assertEqual(r2, r3)
        self.assertEqual(call_count, 1)
        self.assertEqual(client.dedup_hits, 2)

        # Subsequent call within TTL hits cache with zero upstream request
        r4 = await client.fetch("query { Page { media { id } } }", {"page": 1}, headers={}, category="trending")
        self.assertEqual(r4, r1)
        self.assertEqual(call_count, 1)
        self.assertEqual(client.cache_hits, 1)

    async def test_respects_concurrency_limit(self) -> None:
        client = AniListClient(max_concurrent=2)
        in_flight = 0
        max_seen = 0

        async def tracked_post(*args, **kwargs):
            nonlocal in_flight, max_seen
            in_flight += 1
            max_seen = max(max_seen, in_flight)
            await asyncio.sleep(0.04)
            in_flight -= 1
            return FakeResponse(200, {"data": {"ok": True}})

        fake_http = AsyncMock()
        fake_http.is_closed = False
        fake_http.post = AsyncMock(side_effect=tracked_post)
        client._http_client = fake_http

        await asyncio.gather(*[
            client.fetch("query($p:Int){Page(page:$p){media{id}}}", {"p": i}, headers={}, category="search")
            for i in range(1, 7)
        ])
        self.assertLessEqual(max_seen, 2)
        self.assertEqual(client.requests_upstream, 6)

    async def test_handles_429_retry_after_bounded_backoff_and_stale_fallback(self) -> None:
        clock_now = [1000.0]
        sleeps = []

        async def fake_sleep(sec: float):
            sleeps.append(sec)
            clock_now[0] += sec

        client = AniListClient(
            max_retries=1,
            max_retry_wait_seconds=3.0,
            default_cooldown_seconds=20.0,
            clock=lambda: clock_now[0],
            sleeper=fake_sleep,
            jitter_fn=lambda a, b: 0.0,
        )

        # Prime cache with valid entry (trending: 600s fresh / 3600s stale)
        fake_http = AsyncMock()
        fake_http.is_closed = False
        fake_http.post = AsyncMock(return_value=FakeResponse(200, {"data": {"cached": True}}))
        client._http_client = fake_http
        first = await client.fetch("query A", {"page": 1}, headers={}, category="trending")
        self.assertEqual(first, {"data": {"cached": True}})

        # Advance past fresh TTL (600s) but inside stale TTL (3600s), then return 429 Retry-After: 2
        clock_now[0] += 700.0
        fake_http.post = AsyncMock(return_value=FakeResponse(429, {}, headers={"Retry-After": "2"}))
        fallback = await client.fetch("query A", {"page": 1}, headers={}, category="trending")
        self.assertEqual(fallback, {"data": {"cached": True}})
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(client.rate_limits_429, 2)
        self.assertEqual(client.stale_hits, 1)

        # Uncached request during cooldown fails fast with HTTP 429 without hitting upstream
        before = client.requests_upstream
        with self.assertRaises(HTTPException) as ctx:
            await client.fetch("query B", {"page": 9}, headers={}, category="search")
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(client.requests_upstream, before)

    async def test_now_airing_routes_through_shared_anilist_client(self) -> None:
        from routers.catalog import now_airing_anime

        fake_payload = {
            "data": {
                "Page": {
                    "pageInfo": {"currentPage": 1, "total": 1, "hasNextPage": False},
                    "media": [
                        {
                            "id": 154587,
                            "title": {"english": "Frieren"},
                            "description": "desc",
                            "coverImage": {"extraLarge": "https://anilist.co/f.jpg"},
                            "bannerImage": None,
                            "genres": ["Fantasy"],
                            "averageScore": 91,
                            "episodes": 28,
                            "season": "FALL",
                            "seasonYear": 2023,
                            "nextAiringEpisode": {"episode": 1, "airingAt": 999999, "timeUntilAiring": 100},
                        }
                    ],
                }
            }
        }
        with patch("routers.catalog.fetch_anilist_json", new=AsyncMock(return_value=fake_payload)) as mocked:
            res = await now_airing_anime(page=1)
        mocked.assert_awaited_once()
        self.assertEqual(mocked.call_args.kwargs.get("category"), "now_airing")
        self.assertEqual(res["results"][0]["anilist_id"], 154587)
