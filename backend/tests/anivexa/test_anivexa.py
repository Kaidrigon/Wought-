"""Deterministic unit tests for the Wought+ Anivexa integration."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest.mock import patch
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from integrations.anivexa.client import AnivexaClient
from integrations.anivexa.config import KNOWN_ANIVEXA_PROVIDERS, AnivexaSettings
from integrations.anivexa.proxy import AnivexaProxyBlockedError, AnivexaProxyService, validate_public_https_url
from integrations.anivexa.router import create_anivexa_router
from integrations.anivexa.service import AnivexaService


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _MockTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.url.path, dict(request.url.params)))
        return await self._handler(request)


def _json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        headers={"content-type": "application/json"},
        content=json.dumps(payload).encode("utf-8"),
    )


def _make_app(
    *,
    enabled: bool = True,
    allowed_providers: str = "",
    service_token: str = "",
    handler=None,
    failure_threshold: int = 2,
    cooldown_seconds: float = 60.0,
    max_response_bytes: int = 8 * 1024 * 1024,
    clock: _FakeClock | None = None,
) -> tuple[TestClient, _MockTransport, _FakeClock]:
    fake_clock = clock or _FakeClock()
    settings = AnivexaSettings(
        _env_file=None,
        enabled=enabled,
        base_url="http://anivexa.internal:4000",
        service_token=service_token,
        allowed_providers=allowed_providers,
        failure_threshold=failure_threshold,
        cooldown_seconds=cooldown_seconds,
        max_response_bytes=max_response_bytes,
        proxy_enabled=False,
    )
    transport = _MockTransport(handler or (lambda _req: asyncio.sleep(0, result=_json_response({}))))
    client = AnivexaClient(settings=settings, transport=transport)
    service = AnivexaService(settings=settings, client=client, clock=fake_clock)
    app = FastAPI()
    app.include_router(create_anivexa_router(settings=settings, service=service))
    return TestClient(app), transport, fake_clock


class AnivexaIntegrationTests(unittest.TestCase):
    def test_disabled_by_default_and_blocks_endpoints(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("ANIVEXA_")}
        with patch.dict(os.environ, clean_env, clear=True):
            settings = AnivexaSettings(_env_file=None)
        self.assertFalse(settings.enabled)
        self.assertEqual(len(settings.enabled_providers()), len(KNOWN_ANIVEXA_PROVIDERS))

        client, transport, _ = _make_app(enabled=False)
        st = client.get("/integrations/anivexa/status")
        self.assertEqual(st.status_code, 200)
        self.assertFalse(st.json()["enabled"])

        pv = client.get("/integrations/anivexa/providers")
        self.assertEqual(pv.status_code, 200)
        self.assertEqual(pv.json(), {"enabled": False, "providers": []})

        mp = client.get("/integrations/anivexa/map/16498")
        self.assertEqual(mp.status_code, 503)
        self.assertEqual(mp.json()["error"], "anivexa_disabled")
        self.assertEqual(len(transport.calls), 0)

    def test_mapping_endpoint_and_cache(self) -> None:
        async def handler(_req: httpx.Request) -> httpx.Response:
            return _json_response(
                {
                    "mappings": {
                        "id": 16498,
                        "aniId": 16498,
                        "title": "Attack on Titan",
                        "format": "TV",
                        "episodes": 25,
                        "malId": 16498,
                        "kitsuId": 7442,
                        "anidbId": 9541,
                        "themoviedbId": 1429,
                        "thetvdbId": 267440,
                        "imdbId": "tt2560140",
                        "synonyms": ["Shingeki no Kyojin"],
                        "franchise": [
                            {
                                "relation": "SEQUEL",
                                "anilistId": 20958,
                                "title": "Attack on Titan Season 2",
                                "type": "ANIME",
                                "format": "TV",
                            }
                        ],
                    }
                }
            )

        client, transport, _ = _make_app(handler=handler)
        r1 = client.get("/integrations/anivexa/map/16498")
        self.assertEqual(r1.status_code, 200)
        body = r1.json()
        self.assertEqual(body["anilist_id"], 16498)
        self.assertEqual(body["mal_id"], 16498)
        self.assertEqual(body["kitsu_id"], 7442)
        self.assertEqual(body["tmdb_id"], 1429)
        self.assertEqual(len(body["franchise"]), 1)

        # Second call hits cache — no extra upstream request.
        r2 = client.get("/integrations/anivexa/map/16498")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(transport.calls), 1)

    def test_episodes_discovery_multi_and_partial_failure(self) -> None:
        async def handler(_req: httpx.Request) -> httpx.Response:
            return _json_response(
                {
                    "mappings": {"id": 16498, "title": "Attack on Titan"},
                    "anizone": {
                        "meta": {"source": "anizone", "title": "Shingeki no Kyojin"},
                        "episodes": {
                            "sub": [
                                {
                                    "id": "watch/anizone/16498/sub/anizone-1",
                                    "number": 1,
                                    "title": "To You, in 2000 Years",
                                    "audio": "sub",
                                }
                            ],
                            "dub": [],
                        },
                    },
                    "animesalt": {"error": "Upstream HTTP 500"},
                }
            )

        client, _, _ = _make_app(allowed_providers="anizone,animesalt", handler=handler)
        res = client.get("/integrations/anivexa/episodes/16498?providers=anizone,animesalt")
        self.assertEqual(res.status_code, 200)
        providers = {p["provider"]: p for p in res.json()["providers"]}
        self.assertTrue(providers["anizone"]["available"])
        self.assertEqual(providers["anizone"]["sub"][0]["episode_id"], "anizone-1")
        self.assertEqual(providers["anizone"]["sub"][0]["title"], "To You, in 2000 Years")
        self.assertFalse(providers["animesalt"]["available"])
        self.assertIn("HTTP 500", providers["animesalt"]["error"])

    def test_provider_specific_episodes_and_missing_episodes(self) -> None:
        async def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/99999"):
                return _json_response({"animeheaven": {"episodes": {"sub": [], "dub": []}}})
            return _json_response(
                {
                    "animeheaven": {
                        "meta": {"source": "animeheaven", "title": "AoT"},
                        "episodes": {
                            "sub": [
                                {"id": "watch/animeheaven/16498/sub/animeheaven-1", "number": 1, "title": "Ep 1"}
                            ],
                            "dub": [],
                        },
                    }
                }
            )

        client, _, _ = _make_app(handler=handler)
        ok = client.get("/integrations/anivexa/episodes/animeheaven/16498")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(len(ok.json()["sub"]), 1)

        missing = client.get("/integrations/anivexa/episodes/animeheaven/99999")
        self.assertEqual(missing.status_code, 404)

    def test_watch_normalization_headers_subtitles_and_flixcloud_flag(self) -> None:
        async def handler(req: httpx.Request) -> httpx.Response:
            if "anikoto" in req.url.path:
                return _json_response(
                    {
                        "anilistId": 16498,
                        "episode": 1,
                        "audio": "sub",
                        "headers": {
                            "Referer": "https://megaplay.buzz/",
                            "Cookie": "secret=should_be_stripped",
                            "Authorization": "Bearer secret",
                        },
                        "streams": [
                            {
                                "url": "https://cdn.example/master.m3u8",
                                "type": "hls",
                                "server": "Vidstream-2",
                                "isActive": True,
                                "priority": 2,
                                "embed": "https://megaplay.buzz/stream/s-2/3303/sub",
                            },
                            {
                                "url": "https://megaplay.buzz/stream/s-2/3303/sub",
                                "type": "embed",
                                "server": "Vidstream-2",
                                "priority": 1,
                            },
                        ],
                        "subtitles": [
                            {
                                "url": "https://subs.example/eng.vtt",
                                "label": "English",
                                "srclang": "en",
                                "format": "vtt",
                                "default": True,
                            },
                            {
                                "url": "https://subs.example/eng.vtt",
                                "label": "English dup",
                                "srclang": "en",
                                "format": "vtt",
                            },
                            {
                                "url": "https://subs.example/preview/thumbnails.vtt",
                                "label": "Thumbs",
                                "srclang": "en",
                                "format": "vtt",
                            },
                        ],
                    }
                )
            return _json_response(
                {
                    "ep": 1,
                    "audio": "sub",
                    "streams": [
                        {
                            "url": "https://fetch8.flixcloud.cc/_v8/abc/master.m3u8",
                            "type": "hls",
                            "server": "HD-2",
                            "isActive": True,
                        }
                    ],
                }
            )

        client, _, _ = _make_app(handler=handler)
        r = client.get("/integrations/anivexa/watch/anikoto/16498/1?audio=sub")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["episode_id"], "anikoto-1")
        self.assertEqual(len(data["sources"]), 2)
        primary = data["sources"][0]
        self.assertEqual(primary["stream_type"], "hls")
        self.assertTrue(primary["is_direct"])
        self.assertFalse(primary["is_embed"])
        self.assertTrue(primary["requires_referer"])
        # Sensitive headers must be stripped.
        self.assertEqual(primary["required_headers"], {"referer": "https://megaplay.buzz/"})
        self.assertNotIn("cookie", primary["required_headers"])
        self.assertNotIn("authorization", primary["required_headers"])
        # Deduplicated subtitles without preview/thumbnails.vtt.
        self.assertEqual(len(data["subtitles"]), 1)
        self.assertEqual(data["subtitles"][0]["url"], "https://subs.example/eng.vtt")

        # Subtitles endpoint returns normalized list.
        subs = client.get("/integrations/anivexa/subtitles/anikoto/16498/anikoto-1?audio=sub")
        self.assertEqual(subs.status_code, 200)
        self.assertEqual(len(subs.json()["subtitles"]), 1)

        # Reanime FlixCloud manifest must be flagged as needs_manifest_decode=True.
        reanime = client.get("/integrations/anivexa/watch/reanime/16498/1?audio=sub")
        self.assertEqual(reanime.status_code, 200)
        self.assertTrue(reanime.json()["sources"][0]["needs_manifest_decode"])

    def test_invalid_ids_and_unavailable_providers(self) -> None:
        client, _, _ = _make_app(allowed_providers="anizone,animeheaven")
        self.assertEqual(client.get("/integrations/anivexa/map/0").status_code, 400)
        self.assertEqual(client.get("/integrations/anivexa/map/-5").status_code, 400)
        self.assertEqual(client.get("/integrations/anivexa/episodes/unknown/16498").status_code, 404)
        self.assertEqual(client.get("/integrations/anivexa/watch/anizone/16498/..bad").status_code, 400)
        self.assertEqual(client.get("/integrations/anivexa/watch/anizone/16498/1?audio=raw").status_code, 422)

    def test_upstream_timeout_and_per_provider_cooldown_isolation(self) -> None:
        async def handler(req: httpx.Request) -> httpx.Response:
            if "animesalt" in req.url.path:
                raise httpx.ReadTimeout("upstream timed out")
            return _json_response(
                {
                    "animeheaven": {
                        "meta": {"source": "animeheaven"},
                        "episodes": {"sub": [{"id": "animeheaven-1", "number": 1}], "dub": []},
                    }
                }
            )

        client, _, clock = _make_app(handler=handler, failure_threshold=2, cooldown_seconds=60.0)
        self.assertEqual(client.get("/integrations/anivexa/episodes/animesalt/16498").status_code, 504)
        self.assertEqual(client.get("/integrations/anivexa/episodes/animesalt/16498").status_code, 504)
        # Third call hits per-provider cooldown (503).
        cooled = client.get("/integrations/anivexa/episodes/animesalt/16498")
        self.assertEqual(cooled.status_code, 503)
        self.assertEqual(cooled.json()["error"], "provider_cooling_down")

        # Other providers remain completely healthy!
        ok = client.get("/integrations/anivexa/episodes/animeheaven/16498")
        self.assertEqual(ok.status_code, 200)

        # After cooldown expires, animesalt is allowed to be probed again.
        clock.advance(61.0)
        retried = client.get("/integrations/anivexa/episodes/animesalt/16498")
        self.assertEqual(retried.status_code, 504)

    def test_malformed_and_oversized_upstream_responses(self) -> None:
        async def bad_json(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code=200, content=b"{not-json")

        client1, _, _ = _make_app(handler=bad_json)
        r1 = client1.get("/integrations/anivexa/map/16498")
        self.assertEqual(r1.status_code, 502)
        self.assertEqual(r1.json()["error"], "malformed_upstream_response")

        async def huge_json(_req: httpx.Request) -> httpx.Response:
            payload = {"mappings": {"id": 16498, "title": "x" * 100_000}}
            return _json_response(payload)

        client2, _, _ = _make_app(handler=huge_json, max_response_bytes=65_536)
        r2 = client2.get("/integrations/anivexa/map/16498")
        self.assertEqual(r2.status_code, 502)
        self.assertEqual(r2.json()["error"], "malformed_upstream_response")

    def test_single_flight_deduplicates_concurrent_requests(self) -> None:
        call_count = 0

        async def slow_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.05)
            return _json_response({"mappings": {"id": 16498, "title": "AoT"}})

        settings = AnivexaSettings(
            _env_file=None,
            enabled=True,
            base_url="http://anivexa.internal:4000",
        )
        client = AnivexaClient(settings=settings, transport=_MockTransport(slow_handler))
        service = AnivexaService(settings=settings, client=client)

        async def run():
            return await asyncio.gather(
                service.get_mapping(16498),
                service.get_mapping(16498),
                service.get_mapping(16498),
            )

        results = asyncio.run(run())
        self.assertEqual(len(results), 3)
        self.assertEqual(call_count, 1)

    def test_status_probe_uses_health_endpoint_and_reports_health(self) -> None:
        seen_headers: dict[str, str | None] = {}

        async def handler(req: httpx.Request) -> httpx.Response:
            seen_headers[req.url.path] = req.headers.get("authorization")
            if req.url.path == "/health":
                return _json_response({"status": "ok"})
            return _json_response({"mappings": {"id": 16498, "title": "Attack on Titan"}})

        client, _, _ = _make_app(service_token="secret-prod-token", handler=handler)
        r = client.get("/integrations/anivexa/status?probe=true")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["enabled"])
        self.assertTrue(body["upstream_configured"])
        self.assertTrue(body["upstream_reachable"])
        self.assertTrue(body["upstream_healthy"])
        # Public /health never receives the service token; /map does.
        self.assertIsNone(seen_headers["/health"])
        self.assertEqual(seen_headers["/map/16498"], "Bearer secret-prod-token")

    def test_bearer_header_sent_on_all_protected_requests(self) -> None:
        recorded: list[tuple[str, str | None, str | None, str | None]] = []

        async def handler(req: httpx.Request) -> httpx.Response:
            recorded.append((
                req.url.path,
                req.headers.get("authorization"),
                req.headers.get("accept"),
                req.headers.get("user-agent"),
            ))
            if req.url.path.startswith("/map/"):
                return _json_response({"mappings": {"id": 16498, "title": "AoT"}})
            if req.url.path.startswith("/episodes/"):
                return _json_response(
                    {
                        "anizone": {
                            "meta": {"source": "anizone"},
                            "episodes": {"sub": [{"id": "anizone-1", "number": 1}], "dub": []},
                        }
                    }
                )
            return _json_response(
                {"streams": [{"url": "https://cdn.example/master.m3u8", "type": "hls"}]}
            )

        client, _, _ = _make_app(service_token="my-s2s-token", handler=handler)
        self.assertEqual(client.get("/integrations/anivexa/map/16498").status_code, 200)
        self.assertEqual(client.get("/integrations/anivexa/episodes/anizone/16498").status_code, 200)
        self.assertEqual(client.get("/integrations/anivexa/watch/anizone/16498/anizone-1").status_code, 200)

        self.assertEqual(len(recorded), 3)
        for path, auth, accept, ua in recorded:
            self.assertEqual(auth, "Bearer my-s2s-token", f"missing Bearer on {path}")
            self.assertEqual(accept, "application/json")
            self.assertTrue(ua and "WoughtPlus" in ua)

    def test_missing_token_and_http_401_handling_never_leaks_secret(self) -> None:
        seen_auth: list[str | None] = []

        async def handler(req: httpx.Request) -> httpx.Response:
            seen_auth.append(req.headers.get("authorization"))
            if req.url.path == "/health":
                return _json_response({"status": "ok"})
            return _json_response({"error": "Unauthorized"}, status=401)

        # Missing token: sends no Authorization header, gets explicit auth error.
        client_no_tok, _, _ = _make_app(service_token="", handler=handler)
        res = client_no_tok.get("/integrations/anivexa/map/16498")
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()["error"], "upstream_auth_failed")
        self.assertIsNone(seen_auth[-1])

        # Status distinguishes reachable (/health ok) vs unhealthy (401 on /map).
        st = client_no_tok.get("/integrations/anivexa/status?probe=true").json()
        self.assertTrue(st["upstream_configured"])
        self.assertTrue(st["upstream_reachable"])
        self.assertFalse(st["upstream_healthy"])

        # Wrong token: explicit auth error without echoing the token value.
        bad_secret = "do-not-leak-this-secret-value"
        client_bad_tok, _, _ = _make_app(service_token=bad_secret, handler=handler)
        res2 = client_bad_tok.get("/integrations/anivexa/map/16498")
        self.assertEqual(res2.status_code, 502)
        self.assertEqual(res2.json()["error"], "upstream_auth_failed")
        self.assertNotIn(bad_secret, res2.text)

    def test_health_probe_unreachable_and_invalid_payload(self) -> None:
        async def connect_err(_req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        client1, _, _ = _make_app(service_token="tok", handler=connect_err)
        st1 = client1.get("/integrations/anivexa/status?probe=true").json()
        self.assertTrue(st1["upstream_configured"])
        self.assertFalse(st1["upstream_reachable"])
        self.assertFalse(st1["upstream_healthy"])

        async def bad_health(_req: httpx.Request) -> httpx.Response:
            return _json_response({"status": "degraded"})

        client2, _, _ = _make_app(service_token="tok", handler=bad_health)
        st2 = client2.get("/integrations/anivexa/status?probe=true").json()
        self.assertFalse(st2["upstream_reachable"])
        self.assertFalse(st2["upstream_healthy"])

    def test_proxy_ssrf_and_hls_rewrite(self) -> None:
        # SSRF checks block loopback, IP literals, HTTP, credentials, non-443 ports.
        for bad_url in [
            "http://example.com/a.m3u8",
            "https://127.0.0.1/a.m3u8",
            "https://localhost/a.m3u8",
            "https://user:pass@cdn.example/a.m3u8",
            "https://cdn.example:8443/a.m3u8",
        ]:
            with self.assertRaises(AnivexaProxyBlockedError):
                validate_public_https_url(bad_url, dns_resolver=lambda _h: ["93.184.216.34"])

        with self.assertRaises(AnivexaProxyBlockedError):
            validate_public_https_url("https://cdn.example/a.m3u8", dns_resolver=lambda _h: ["10.0.0.5"])

        # Valid HLS watch response gets rewritten to opaque proxy refs and strips upstream Referer.
        async def api_handler(_req: httpx.Request) -> httpx.Response:
            return _json_response(
                {
                    "anilistId": 16498,
                    "episode": 1,
                    "audio": "sub",
                    "headers": {"Referer": "https://origin.example/"},
                    "streams": [
                        {
                            "url": "https://cdn.example/master.m3u8",
                            "type": "hls",
                            "server": "TestHLS",
                            "isActive": True,
                        }
                    ],
                }
            )

        async def media_handler(req: httpx.Request) -> httpx.Response:
            self.assertEqual(req.headers.get("referer"), "https://origin.example/")
            if req.url.path.endswith("master.m3u8"):
                playlist = (
                    "#EXTM3U\n"
                    "#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID=\"a\",NAME=\"JA\",URI=\"audio.m3u8\"\n"
                    "seg0.ts\n"
                )
                return httpx.Response(200, headers={"content-type": "application/vnd.apple.mpegurl"}, content=playlist.encode())
            if req.url.path.endswith("seg0.ts"):
                fake_ts = (b"\x47" + b"\x00" * 187) * 3
                return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=fake_ts)
            return httpx.Response(404)

        settings = AnivexaSettings(_env_file=None, enabled=True, base_url="http://anivexa.internal:4000", proxy_enabled=True)
        service = AnivexaService(settings=settings, client=AnivexaClient(settings=settings, transport=_MockTransport(api_handler)))
        proxy = AnivexaProxyService(
            settings=settings,
            transport=_MockTransport(media_handler),
            dns_resolver=lambda _h: ["93.184.216.34"],
        )
        app = FastAPI()
        app.include_router(create_anivexa_router(settings=settings, service=service, proxy_service=proxy))
        tc = TestClient(app)

        watch = tc.get("/integrations/anivexa/watch/anizone/16498/anizone-1?audio=sub")
        self.assertEqual(watch.status_code, 200)
        src = watch.json()["sources"][0]
        self.assertTrue(src["requires_proxy"])
        self.assertFalse(src["requires_referer"])
        self.assertEqual(src["required_headers"], {})
        self.assertTrue(src["stream_url"].startswith("/integrations/anivexa/proxy/hls/"))

        m3u8 = tc.get(src["stream_url"])
        self.assertEqual(m3u8.status_code, 200)
        body = m3u8.text
        self.assertIn("/integrations/anivexa/proxy/hls/", body)
        self.assertIn("/integrations/anivexa/proxy/segment/", body)

        seg_url = [ln.strip() for ln in body.splitlines() if "/proxy/segment/" in ln][0]
        seg = tc.get(seg_url)
        self.assertEqual(seg.status_code, 200)
        # Disguised image/jpeg MPEG-TS must be normalized to video/mp2t.
        self.assertEqual(seg.headers["content-type"], "video/mp2t")


if __name__ == "__main__":
    unittest.main()
