"""Focused unit tests for MovieBox client session handling, failover, search fallback, and codec-aware parsing."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from integrations.anyfilm.exceptions import UpstreamAccessError, UpstreamError
from integrations.anyfilm.moviebox.client import MovieBoxClient
from integrations.anyfilm.moviebox.config import MovieBoxConfig
from integrations.anyfilm.moviebox.parser import (
    classify_stream_codec,
    parse_media_details,
    parse_tv_bff_resources,
)


def _make_jwt(exp_offset_seconds: float = 3600) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).rstrip(b"=").decode()
    payload = (
        base64.urlsafe_b64encode(json.dumps({"exp": time.time() + exp_offset_seconds}).encode())
        .rstrip(b"=")
        .decode()
    )
    return f"{header}.{payload}.sig"


def _test_config() -> MovieBoxConfig:
    return MovieBoxConfig(
        mobile_hosts=(
            "https://apig.inmoviebox.com",
            "https://api6.aoneroom.com",
            "https://api5.aoneroom.com",
        ),
        tv_hosts=(
            "https://tv.aoneroom.com",
            "https://api6.aoneroom.com",
        ),
        sign_key=base64.b64encode(b"unit-test-only-dummy-signing-key").decode(),
        app_id="unit-test-app-id",
        cert_sha256="0" * 64,
    )


class MovieBoxParserTests(unittest.TestCase):
    def test_h264_preferred_over_hevc_at_equal_resolution(self) -> None:
        play_data = {
            "resources": [
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/sample_hevc.mp4",
                    "resolution": "720p",
                    "codecName": "HEVC",
                    "duration": 1400,
                },
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/sample_avc.mp4",
                    "resolution": "720p",
                    "codecName": "H.264",
                    "duration": 1400,
                },
            ]
        }
        sources, internals = parse_tv_bff_resources(play_data)
        self.assertEqual(len(sources), 2)
        self.assertEqual(len(internals), 2, "Same-resolution codecs must not overwrite source_id in internals")
        self.assertEqual(internals[sources[0].source_id].codec, "h264")
        self.assertIn("sample_avc.mp4", internals[sources[0].source_id].upstream_url)
        self.assertEqual(internals[sources[1].source_id].codec, "hevc")
        self.assertIn("sample_hevc.mp4", internals[sources[1].source_id].upstream_url)
        self.assertNotEqual(sources[0].source_id, sources[1].source_id)

    def test_h264_preferred_over_higher_resolution_hevc(self) -> None:
        play_data = {
            "resources": [
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/1080_h265.mp4",
                    "resolution": "1080p",
                    "duration": 5400,
                },
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/720_h264.mp4",
                    "resolution": "720p",
                    "duration": 5400,
                },
            ]
        }
        sources, internals = parse_tv_bff_resources(play_data)
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0].quality, "720p")
        self.assertEqual(internals[sources[0].source_id].codec, "h264")
        self.assertEqual(sources[1].quality, "1080p")
        self.assertEqual(internals[sources[1].source_id].codec, "hevc")

    def test_unknown_codec_not_misclassified_as_h264(self) -> None:
        codec = classify_stream_codec({}, "https://bcdnt.hakunaymatata.com/video/plain_720p.mp4")
        self.assertEqual(codec, "unknown")

        play_data = {
            "resources": [
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/unknown_1080.mp4",
                    "resolution": "1080p",
                    "duration": 3600,
                },
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/h264_720.mp4",
                    "resolution": "720p",
                    "codecName": "avc1",
                    "duration": 3600,
                },
            ]
        }
        sources, internals = parse_tv_bff_resources(play_data)
        self.assertEqual(internals[sources[0].source_id].codec, "h264")
        self.assertEqual(internals[sources[1].source_id].codec, "unknown")

    def test_hevc_only_results_preserved_and_sorted_by_resolution(self) -> None:
        play_data = {
            "resources": [
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/480.mp4",
                    "resolution": "480p",
                    "codec": "h265",
                    "duration": 1800,
                },
                {
                    "url": "https://bcdnt.hakunaymatata.com/video/1080.mp4",
                    "resolution": "1080p",
                    "codec": "HEVC",
                    "duration": 1800,
                },
            ]
        }
        sources, internals = parse_tv_bff_resources(play_data)
        self.assertEqual([s.quality for s in sources], ["1080p", "480p"])
        self.assertTrue(all(internals[s.source_id].codec == "hevc" for s in sources))

    def test_multiple_qualities_ordered_within_codec_group(self) -> None:
        play_data = {
            "resources": [
                {"url": "https://bcdnt.hakunaymatata.com/a480.mp4", "resolution": "480p", "codecName": "h264", "duration": 2000},
                {"url": "https://bcdnt.hakunaymatata.com/a1080.mp4", "resolution": "1080p", "codecName": "h264", "duration": 2000},
                {"url": "https://bcdnt.hakunaymatata.com/a720.mp4", "resolution": "720p", "codecName": "h264", "duration": 2000},
            ]
        }
        sources, _ = parse_tv_bff_resources(play_data)
        self.assertEqual([s.quality for s in sources], ["1080p", "720p", "480p"])

    def test_placeholders_short_clips_and_malformed_entries_rejected(self) -> None:
        play_data = {
            "resources": [
                None,
                "not-a-dict",
                {"url": "http://bcdnt.hakunaymatata.com/insecure.mp4", "resolution": "720p", "duration": 1800},
                {"url": "https://macdn.aoneroom.com/other/notice.mp4", "resolution": "720p", "duration": 1800},
                {"url": "https://bcdnt.hakunaymatata.com/short.mp4", "resolution": "720p", "duration": 23},
                {"url": "https://bcdnt.hakunaymatata.com/valid.mp4", "resolution": "720p", "duration": "bad-num"},
                {"url": "https://bcdnt.hakunaymatata.com/valid.mp4", "resolution": "720p", "duration": 1800},
                {"url": 12345, "resolution": "720p", "duration": 1800},
            ]
        }
        sources, internals = parse_tv_bff_resources(play_data)
        self.assertEqual(len(sources), 1)
        self.assertEqual(len(internals), 1)
        self.assertEqual(internals[sources[0].source_id].upstream_url, "https://bcdnt.hakunaymatata.com/valid.mp4")

    def test_episode_parsing_supports_allEp_and_maxEp_fallback(self) -> None:
        detail = {"subjectId": "123", "title": "Test Show", "subjectType": 2}
        season_data = {
            "seasons": [
                {"se": 1, "allEp": "1,2,3"},
                {"se": 2, "maxEp": 2},
                {"se": 3, "epList": [{"ep": 5, "title": "Special"}, {"ep": 1}]},
            ]
        }
        parsed = parse_media_details(detail, fallback_id="123", season_data=season_data)
        assert parsed is not None
        self.assertEqual([e.episode_number for e in parsed.seasons[0].episodes], [1, 2, 3])
        self.assertEqual([e.episode_number for e in parsed.seasons[1].episodes], [1, 2])
        self.assertEqual([e.episode_number for e in parsed.seasons[2].episodes], [1, 5])
        self.assertEqual(parsed.seasons[2].episodes[1].title, "Special")


class MovieBoxClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_x_user_token_captured_safely(self) -> None:
        initial_jwt = _make_jwt(3600)
        refreshed_jwt = _make_jwt(7200)
        seen_auth: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/visitor-login"):
                return httpx.Response(200, json={"code": 0, "data": {"token": initial_jwt}})
            seen_auth.append(request.headers.get("authorization", ""))
            if len(seen_auth) == 1:
                return httpx.Response(
                    200,
                    headers={"x-user": json.dumps({"token": refreshed_jwt})},
                    json={"code": 0, "data": {"subjectId": "1"}},
                )
            return httpx.Response(200, json={"code": 0, "data": {"subjectId": "2"}})

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            await client.get_detail("1")
            await client.get_detail("2")
            self.assertEqual(seen_auth, [f"Bearer {initial_jwt}", f"Bearer {refreshed_jwt}"])
        finally:
            await client.close()

    async def test_single_401_refresh_and_retry(self) -> None:
        tok1 = _make_jwt(3600)
        tok2 = _make_jwt(7200)
        login_calls = 0
        detail_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal login_calls, detail_calls
            if request.url.path.endswith("/visitor-login"):
                login_calls += 1
                return httpx.Response(200, json={"code": 0, "data": {"token": tok1 if login_calls == 1 else tok2}})
            detail_calls += 1
            if detail_calls == 1:
                return httpx.Response(401, json={"code": 401, "message": "expired"})
            self.assertEqual(request.headers.get("authorization"), f"Bearer {tok2}")
            return httpx.Response(200, json={"code": 0, "data": {"subjectId": "9"}})

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            res = await client.get_detail("9")
            self.assertEqual(res["data"]["subjectId"], "9")
            self.assertEqual(login_calls, 2)
            self.assertEqual(detail_calls, 2)
        finally:
            await client.close()

    async def test_403_never_retries_or_refreshes(self) -> None:
        tok = _make_jwt(3600)
        login_calls = 0
        detail_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal login_calls, detail_calls
            if request.url.path.endswith("/visitor-login"):
                login_calls += 1
                return httpx.Response(200, json={"code": 0, "data": {"token": tok}})
            detail_calls += 1
            return httpx.Response(403, json={"code": 403, "message": "forbidden"})

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            with self.assertRaises(UpstreamAccessError):
                await client.get_detail("9")
            self.assertEqual(login_calls, 1)
            self.assertEqual(detail_calls, 1)
        finally:
            await client.close()

    async def test_host_failover_on_503_and_429_is_bounded(self) -> None:
        tok = _make_jwt(3600)
        hosts_hit: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/visitor-login"):
                return httpx.Response(200, json={"code": 0, "data": {"token": tok}})
            hosts_hit.append(request.url.host)
            if len(hosts_hit) == 1:
                return httpx.Response(503, json={"code": 503})
            if len(hosts_hit) == 2:
                return httpx.Response(429, headers={"Retry-After": "0.01"}, json={"code": 429})
            return httpx.Response(200, json={"code": 0, "data": {"subjectId": "42"}})

        with patch("integrations.anyfilm.moviebox.client.asyncio.sleep", new=AsyncMock()) as sleep_mock:
            client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
            try:
                res = await client.get_detail("42")
                self.assertEqual(res["data"]["subjectId"], "42")
                self.assertEqual(
                    hosts_hit,
                    ["apig.inmoviebox.com", "api6.aoneroom.com", "api5.aoneroom.com"],
                )
                sleep_mock.assert_awaited_once()
            finally:
                await client.close()

    async def test_404_does_not_failover_across_hosts(self) -> None:
        tok = _make_jwt(3600)
        detail_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal detail_calls
            if request.url.path.endswith("/visitor-login"):
                return httpx.Response(200, json={"code": 0, "data": {"token": tok}})
            detail_calls += 1
            return httpx.Response(404, json={"code": 404})

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            with self.assertRaises(UpstreamError):
                await client.get_detail("missing")
            self.assertEqual(detail_calls, 1)
        finally:
            await client.close()

    async def test_search_falls_back_to_v2_when_primary_empty(self) -> None:
        tok = _make_jwt(3600)
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/visitor-login"):
                return httpx.Response(200, json={"code": 0, "data": {"token": tok}})
            paths.append(request.url.path)
            if request.url.path.endswith("/search"):
                return httpx.Response(200, json={"code": 0, "data": {"items": []}})
            return httpx.Response(
                200,
                json={"code": 0, "data": {"items": [{"subjectId": "7", "title": "Found"}]}},
            )

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            res = await client.search("Found")
            self.assertEqual(paths, ["/wefeed-mobile-bff/subject-api/search", "/wefeed-mobile-bff/subject-api/search/v2"])
            self.assertEqual(res["data"]["items"][0]["subjectId"], "7")
        finally:
            await client.close()

    async def test_search_keeps_primary_when_non_empty(self) -> None:
        tok = _make_jwt(3600)
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/visitor-login"):
                return httpx.Response(200, json={"code": 0, "data": {"token": tok}})
            paths.append(request.url.path)
            return httpx.Response(
                200,
                json={"code": 0, "data": {"items": [{"subjectId": "1", "title": "Primary"}]}},
            )

        client = MovieBoxClient(_test_config(), transport=httpx.MockTransport(handler))
        try:
            res = await client.search("Primary")
            self.assertEqual(paths, ["/wefeed-mobile-bff/subject-api/search"])
            self.assertEqual(res["data"]["items"][0]["subjectId"], "1")
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
