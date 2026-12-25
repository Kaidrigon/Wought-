"""Comprehensive mocked-transport tests for the isolated AniFam backend provider.

Zero tests depend on live upstream availability.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from integrations.anyfilm.anifam import (
    ANIFAM_CAPABILITIES,
    AniFamAdapter,
    AniFamConfig,
    build_anifam_factory,
)
from integrations.anyfilm.anifam.client import AniFamClient
from integrations.anyfilm.anifam.parser import parse_skip_timestamps, parse_stream_source
from integrations.anyfilm.anifam.models import AniFamPlaySource, AniFamSkipInfo
from integrations.anyfilm.config import AnyFilmSettings
from integrations.anyfilm.exceptions import (
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from integrations.anyfilm.health import ProviderHealthTracker
from integrations.anyfilm.registry import ProviderRegistry
from integrations.anyfilm.schemas import StreamSource
from integrations.anyfilm.selector import SelectionContext, SourceSelector
from routers.anyfilm_integrations import create_anyfilm_router


def _mock_transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _json_response(payload, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


class AniFamProviderTests(unittest.IsolatedAsyncioTestCase):
    def _sample_router_handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/app/genres":
            return _json_response([{"id": 1, "slug": "action", "name": "Action"}])
        if path == "/api/v1/app/search":
            return _json_response(
                {
                    "data": [
                        {
                            "id": 2824,
                            "title": "Solo Leveling",
                            "poster": "/posters/sl.jpg",
                            "type": "TV",
                            "sub": 12,
                            "dub": 12,
                            "eps": 12,
                            "status": "completed",
                            "score": 8.39,
                        }
                    ],
                    "meta": {"has_more": False},
                }
            )
        if path == "/api/v1/app/anime/2824":
            return _json_response(
                {
                    "id": 2824,
                    "title": "Solo Leveling",
                    "poster": "/posters/sl.jpg",
                    "banner": "/banners/sl.jpg",
                    "synopsis": "Hunters fight monsters.",
                    "type": "TV",
                    "sub": 12,
                    "dub": 12,
                    "eps": 12,
                    "status": "completed",
                    "score": 8.39,
                    "genres": [{"id": 1, "slug": "action", "name": "Action"}],
                    "seasons": [],
                }
            )
        if path == "/api/v1/app/anime/999999":
            return _json_response({"message": "Not found"}, status_code=404)
        if path == "/api/v1/app/anime/2824/episodes":
            return _json_response(
                {
                    "data": [
                        {
                            "id": 36147,
                            "number": 1,
                            "title": "I'm used to it",
                            "is_filler": False,
                            "has_sub": True,
                            "has_dub": True,
                        }
                    ]
                }
            )
        if path == "/api/v1/app/episodes/36147/play":
            body = json.loads(request.content.decode("utf-8"))
            track = body.get("track", "sub")
            if track == "sub":
                return _json_response(
                    {
                        "episode_id": 36147,
                        "track": "sub",
                        "tracks": ["sub", "dub"],
                        "sources": [
                            {
                                "kind": "hls",
                                "server": "AniFam",
                                "server_id": None,
                                "url": "https://hls.dramahot.top/p/abc/master.m3u8",
                                "media_headers": {
                                    "Referer": "https://zokoanime.video/",
                                    "Authorization": "Bearer TOP_SECRET",
                                    "Cookie": "sid=SECRET_COOKIE",
                                    "X-Custom-Token": "SECRET_CUSTOM",
                                },
                                "qualities": [
                                    {"height": 1080, "bandwidth": 5300000},
                                    {"height": 720, "bandwidth": 3000000},
                                    {"height": 360, "bandwidth": 900000},
                                ],
                                "subtitles": [
                                    {
                                        "lang": "en",
                                        "label": "English (Subtitled by @Uploader)",
                                        "url": "https://hls.dramahot.top/subs/en.vtt",
                                        "default": True,
                                    }
                                ],
                                "skip": {"intro": [85, 175], "outro": [1325, 1414]},
                            },
                            {
                                "kind": "iframe",
                                "server": "HD-1",
                                "server_id": 2,
                                "url": "https://megaplay.buzz/stream/s-2/114721/sub?s=tcdn",
                            },
                            {
                                "kind": "iframe",
                                "server": "Vidstream-2",
                                "server_id": 3,
                                "url": "https://megaplay.buzz/stream/s-2/114721/sub",
                            },
                        ],
                    }
                )
            return _json_response(
                {
                    "episode_id": 36147,
                    "track": "dub",
                    "tracks": ["sub", "dub"],
                    "sources": [
                        {
                            "kind": "hls",
                            "server": "AniFam Dub",
                            "url": "https://hls.dramahot.top/dub/master.m3u8",
                            "media_headers": {"Referer": "https://zokoanime.video/"},
                            "subtitles": [
                                {
                                    "lang": "de",
                                    "label": "German",
                                    "url": "https://hc6kp.mysubsplay.com/subs/de.vtt",
                                    "default": False,
                                }
                            ],
                        }
                    ],
                }
            )
        if path == "/api/v1/app/episodes/36147/resolve":
            body = json.loads(request.content.decode("utf-8"))
            sid = body.get("server_id")
            if sid == 2:
                return _json_response(
                    {
                        "kind": "hls",
                        "server": "HD-1",
                        "server_id": 2,
                        "url": "https://ncdn.imgnex.top/anime/abc/master.m3u8",
                        "media_headers": {
                            "Referer": "https://megaplay.buzz/",
                            "Origin": "https://megaplay.buzz",
                            "User-Agent": "Mozilla/5.0 Chrome/124.0",
                        },
                        "qualities": [],
                        "subtitles": [
                            {
                                "lang": "en",
                                "label": "English",
                                "url": "https://hc6kp.mysubsplay.com/subs/en2.vtt",
                                "default": True,
                            }
                        ],
                        "skip": {"intro": None, "outro": [1325, 1414]},
                    }
                )
            return _json_response({"message": "Unavailable"}, status_code=500)
        return _json_response({"error": "unexpected"}, status_code=404)

    async def test_lazy_init_and_health_check(self) -> None:
        called = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called += 1
            return self._sample_router_handler(request)

        adapter = AniFamAdapter(transport=_mock_transport(handler))
        self.assertEqual(called, 0)
        status = await adapter.health_check()
        self.assertEqual(status.status, "healthy")
        self.assertEqual(called, 1)
        await adapter.close()

    async def test_search_details_episodes(self) -> None:
        adapter = AniFamAdapter(transport=_mock_transport(self._sample_router_handler))
        try:
            search_res = await adapter.search("Solo Leveling", page=1)
            self.assertEqual(search_res.provider_id, "anifam")
            self.assertEqual(len(search_res.results), 1)
            self.assertEqual(search_res.results[0].external_id, "2824")
            self.assertEqual(search_res.results[0].poster, "https://anifam.net/posters/sl.jpg")
            self.assertEqual(search_res.results[0].available_languages, ["sub", "dub"])

            detail = await adapter.get_details("2824")
            self.assertIsNotNone(detail)
            self.assertEqual(detail.title, "Solo Leveling")
            self.assertEqual(detail.genres, ["Action"])
            self.assertEqual(detail.total_episodes, 12)

            missing = await adapter.get_details("999999")
            self.assertIsNone(missing)

            eps = await adapter.get_episodes("2824")
            self.assertEqual(len(eps.episodes), 1)
            self.assertEqual(eps.episodes[0].external_id, "36147")
            self.assertEqual(eps.episodes[0].available_languages, ["sub", "dub"])
            self.assertFalse(eps.episodes[0].is_filler)
        finally:
            await adapter.close()

    async def test_streams_multi_server_audio_subs_skip_and_header_isolation(self) -> None:
        adapter = AniFamAdapter(transport=_mock_transport(self._sample_router_handler))
        try:
            streams = await adapter.get_streams("2824", episode=1, language="sub")
            source_ids = [s.source_id for s in streams.sources]
            # Primary direct HLS, resolved HD-1 HLS, and preserved Vidstream-2 iframe fallback.
            self.assertIn("anifam_anifam", source_ids)
            self.assertIn("anifam_srv_2", source_ids)
            self.assertIn("anifam_srv_3", source_ids)

            # Never silently changed stream language to dub (alt track only merged subs).
            for s in streams.sources:
                self.assertEqual(s.language, "sub")

            # Primary is 1080p HLS with subs -> selected first deterministically.
            self.assertEqual(streams.selected_source_id, "anifam_anifam")
            primary = next(s for s in streams.sources if s.source_id == "anifam_anifam")
            self.assertEqual(primary.quality, "1080p")
            self.assertTrue(primary.requires_proxy)
            self.assertEqual([t.language for t in primary.audio_tracks], ["sub", "dub"])

            # Public schema exposes ONLY allowlisted non-credential headers.
            self.assertEqual(primary.required_headers, {"Referer": "https://zokoanime.video/"})
            self.assertNotIn("Authorization", primary.required_headers)
            self.assertNotIn("Cookie", primary.required_headers)
            self.assertNotIn("X-Custom-Token", primary.required_headers)

            # Server-side internal record retains full upstream headers for future Phase 4 proxy.
            internal = adapter.get_internal_source("anifam_anifam")
            self.assertIsNotNone(internal)
            self.assertEqual(internal.upstream_headers.get("Authorization"), "Bearer TOP_SECRET")
            self.assertEqual(internal.upstream_headers.get("Cookie"), "sid=SECRET_COOKIE")
            self.assertEqual(internal.upstream_headers.get("X-Custom-Token"), "SECRET_CUSTOM")

            # HD-1 resolved independently with its own host & headers.
            hd1 = next(s for s in streams.sources if s.source_id == "anifam_srv_2")
            self.assertEqual(hd1.stream_type, "hls")
            self.assertIn("ncdn.imgnex.top", hd1.stream_url)
            self.assertEqual(hd1.required_headers.get("Origin"), "https://megaplay.buzz")

            # Subtitles merged across sub + dub & uploader tag cleaned.
            sub_urls = {sub.url for sub in streams.subtitles}
            self.assertIn("https://hls.dramahot.top/subs/en.vtt", sub_urls)
            self.assertIn("https://hc6kp.mysubsplay.com/subs/en2.vtt", sub_urls)
            self.assertIn("https://hc6kp.mysubsplay.com/subs/de.vtt", sub_urls)
            en_sub = next(sub for sub in streams.subtitles if sub.url == "https://hls.dramahot.top/subs/en.vtt")
            self.assertEqual(en_sub.label, "English")
            self.assertEqual(en_sub.format, "vtt")

            # Skip timestamps captured.
            self.assertIsNotNone(streams.skip)
            self.assertEqual(streams.skip.intro_start, 85)
            self.assertEqual(streams.skip.intro_end, 175)
            self.assertEqual(streams.skip.outro_start, 1325)
            self.assertEqual(streams.skip.outro_end, 1414)
        finally:
            await adapter.close()

    async def test_http_errors_and_timeouts_and_malformed_json(self) -> None:
        async def _check(resp_or_exc, expected_exc):
            def handler(request: httpx.Request) -> httpx.Response:
                if isinstance(resp_or_exc, Exception):
                    raise resp_or_exc
                return resp_or_exc

            client = AniFamClient(transport=_mock_transport(handler))
            try:
                with self.assertRaises(expected_exc):
                    await client.search("test")
            finally:
                await client.aclose()

        await _check(httpx.Response(403, text="forbidden"), UpstreamAccessError)
        await _check(httpx.Response(404, text="missing"), UpstreamError)
        await _check(httpx.Response(500, text="server error"), UpstreamError)
        await _check(httpx.ReadTimeout("timed out"), UpstreamTimeoutError)
        await _check(httpx.Response(200, text="{not valid json"), UpstreamError)
        await _check(httpx.Response(200, json=["unexpected", "list"]), UpstreamError)

    async def test_redirect_to_disallowed_host_blocked(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

        client = AniFamClient(transport=_mock_transport(handler))
        try:
            with self.assertRaises(UpstreamError):
                await client.search("test")
        finally:
            await client.aclose()

    async def test_oversized_response_rejected(self) -> None:
        cfg = AniFamConfig(max_response_bytes=32)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text='{"data": "' + ("a" * 200) + '"}')

        client = AniFamClient(config=cfg, transport=_mock_transport(handler))
        try:
            with self.assertRaises(UpstreamError):
                await client.search("test")
        finally:
            await client.aclose()

    async def test_access_error_does_not_retry_additional_servers(self) -> None:
        resolve_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal resolve_calls
            if request.url.path == "/api/v1/app/anime/10/episodes":
                return _json_response({"data": [{"id": 100, "number": 1}]})
            if request.url.path == "/api/v1/app/episodes/100/play":
                return _json_response(
                    {
                        "sources": [
                            {"kind": "iframe", "server": "S1", "server_id": 1, "url": "https://megaplay.buzz/1"},
                            {"kind": "iframe", "server": "S2", "server_id": 2, "url": "https://megaplay.buzz/2"},
                        ]
                    }
                )
            if request.url.path == "/api/v1/app/episodes/100/resolve":
                resolve_calls += 1
                return httpx.Response(403, text="blocked")
            return _json_response({}, 404)

        adapter = AniFamAdapter(transport=_mock_transport(handler))
        try:
            await adapter.get_streams("10", episode=1, language="sub")
            self.assertEqual(resolve_calls, 1)
        finally:
            await adapter.close()

    def test_missing_optional_fields_and_invalid_skip_ignored(self) -> None:
        raw = AniFamPlaySource(url="https://hls.dramahot.top/min.m3u8")
        parsed = parse_stream_source(raw, index=0, requested_track="sub")
        self.assertIsNotNone(parsed)
        pub, internal = parsed
        self.assertEqual(pub.stream_type, "hls")
        self.assertTrue(pub.requires_proxy)
        self.assertEqual(pub.required_headers.get("Referer"), "https://zokoanime.video/")
        self.assertEqual(internal.upstream_headers.get("Referer"), "https://zokoanime.video/")

        self.assertIsNone(parse_skip_timestamps(AniFamSkipInfo(intro=[100, 50], outro=[10, 10])))

    def test_expired_url_filtered_and_disabled_provider_zero_traffic(self) -> None:
        now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
        selector = SourceSelector()
        expired = StreamSource(
            source_id="exp",
            provider_id="anifam",
            server_name="Old",
            stream_url="https://hls.dramahot.top/old.m3u8",
            stream_type="hls",
            expires_at=now - timedelta(seconds=5),
        )
        self.assertIsNone(selector.select_best([expired], SelectionContext(now=now)))

        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return _json_response({})

        settings = AnyFilmSettings(_env_file=None, integrations_enabled=True, anifam_enabled=False)
        tracker = ProviderHealthTracker()
        reg = ProviderRegistry(settings=settings, health_tracker=tracker)
        reg.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ANIFAM_CAPABILITIES,
            factory=build_anifam_factory(settings=settings, health_tracker=tracker, transport=_mock_transport(handler)),
        )
        app = FastAPI()
        app.include_router(create_anyfilm_router(settings=settings, registry=reg))
        client = TestClient(app)
        resp = client.get("/integrations/anyfilm/providers/anifam/search?q=solo")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(calls, 0)

    def test_router_default_registration_is_lazy_and_disabled(self) -> None:
        app = FastAPI()
        app.include_router(
            create_anyfilm_router(
                settings=AnyFilmSettings(_env_file=None),
                register_defaults=True,
            )
        )
        client = TestClient(app)
        st = client.get("/integrations/anyfilm/status")
        self.assertEqual(st.status_code, 200)
        self.assertFalse(st.json()["enabled"])
        self.assertEqual(st.json()["registered_count"], 3)
        self.assertEqual(st.json()["enabled_count"], 0)


if __name__ == "__main__":
    unittest.main()
