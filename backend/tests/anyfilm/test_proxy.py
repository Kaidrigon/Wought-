"""Comprehensive mocked tests for Phase 4 SSRF-hardened HLS/segment/subtitle proxy."""

from __future__ import annotations

import unittest

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from integrations.anyfilm.config import AnyFilmSettings
from integrations.anyfilm.exceptions import (
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProxyBlockedError,
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from integrations.anyfilm.proxy import (
    AnyFilmProxyService,
    PlaybackRefStore,
    is_verified_mpeg_ts,
    normalize_segment_content_type,
    validate_upstream_url,
    validate_webvtt_payload,
)
from integrations.anyfilm.registry import ProviderRegistry
from integrations.anyfilm.schemas import StreamSource, StreamsResponse, SubtitleTrack
from routers.anyfilm_integrations import create_anyfilm_router


def _make_valid_ts_bytes(packets: int = 4) -> bytes:
    pkt = bytes([0x47, 0x40, 0x11, 0x10]) + bytes(184)
    return pkt * packets


def _public_dns(_host: str) -> list[str]:
    return ["93.184.216.34"]


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeNetworkStream:
    def __init__(self, peer_ip: str) -> None:
        self._peer_ip = peer_ip

    def get_extra_info(self, name: str):
        if name == "peername":
            return (self._peer_ip, 443)
        return None


class ProxySecurityAndHlsTests(unittest.IsolatedAsyncioTestCase):
    def _settings(self, **overrides) -> AnyFilmSettings:
        base = {
            "_env_file": None,
            "integrations_enabled": True,
            "anifam_enabled": True,
        }
        base.update(overrides)
        return AnyFilmSettings(**base)

    def test_ssrf_url_validation_rejects_dangerous_targets(self) -> None:
        allowed = frozenset({"hls.dramahot.top"})
        bad_urls = [
            "http://hls.dramahot.top/master.m3u8",  # non-HTTPS
            "file:///etc/passwd",  # bad scheme
            "https://hls.dramahot.top:8443/master.m3u8",  # unusual port
            "https://user:pass@hls.dramahot.top/master.m3u8",  # credentials
            "https://evil.example/master.m3u8",  # not in allowlist
            "https://127.0.0.1/master.m3u8",  # IPv4 loopback literal
            "https://[::1]/master.m3u8",  # IPv6 loopback literal
            "https://169.254.169.254/latest/meta-data/",  # metadata IP literal
            "https://10.0.0.1/master.m3u8",  # private IP literal
            "https://2130706433/master.m3u8",  # decimal IP shorthand
            "https://localhost/master.m3u8",  # localhost
            "https://hls.dramahot.top/bad\r\nheader",  # CRLF
        ]
        for bad in bad_urls:
            with self.subTest(url=bad):
                with self.assertRaises(ProxyBlockedError):
                    validate_upstream_url(bad, allowed_hosts=allowed, dns_resolver=_public_dns)

        # DNS returning private / loopback / metadata / link-local / CGNAT / IPv4-mapped IPv6.
        bad_ips = [
            "127.0.0.1",
            "10.1.2.3",
            "172.16.0.5",
            "192.168.1.10",
            "169.254.169.254",
            "100.64.0.1",
            "::1",
            "::ffff:127.0.0.1",
            "224.0.0.1",
            "0.0.0.0",
        ]
        for ip in bad_ips:
            with self.subTest(dns_ip=ip):
                with self.assertRaises(ProxyBlockedError):
                    validate_upstream_url(
                        "https://hls.dramahot.top/master.m3u8",
                        allowed_hosts=allowed,
                        dns_resolver=lambda _h, _ip=ip: [_ip],
                    )

    def test_mpegts_sync_byte_and_mime_normalization(self) -> None:
        valid_ts = _make_valid_ts_bytes(4)
        self.assertTrue(is_verified_mpeg_ts(valid_ts))
        self.assertEqual(
            normalize_segment_content_type("image/jpeg", valid_ts, is_zero_offset=True),
            "video/mp2t",
        )
        self.assertEqual(
            normalize_segment_content_type("text/vnd.trolltech.linguist;charset=utf-8", valid_ts, is_zero_offset=True),
            "video/mp2t",
        )
        # Non-zero offset Range request must NOT falsely guess TS sync boundaries.
        self.assertEqual(
            normalize_segment_content_type("image/jpeg", valid_ts, is_zero_offset=False),
            "image/jpeg",
        )
        # Real JPEG bytes must NOT be rewritten to video/mp2t.
        real_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 500
        self.assertFalse(is_verified_mpeg_ts(real_jpeg))
        self.assertEqual(
            normalize_segment_content_type("image/jpeg", real_jpeg, is_zero_offset=True),
            "image/jpeg",
        )
        # Single stray 'G' (0x47) byte is NOT enough to claim MPEG-TS.
        self.assertFalse(is_verified_mpeg_ts(b"G" * 100))

    def test_webvtt_validation_rejects_binary_and_non_vtt(self) -> None:
        valid = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n"
        self.assertEqual(validate_webvtt_payload(valid), valid)
        with self.assertRaises(UpstreamError):
            validate_webvtt_payload(b"WEBVTT\x00binary")
        with self.assertRaises(UpstreamError):
            validate_webvtt_payload(b"<html>not a subtitle</html>")
        with self.assertRaises(UpstreamError):
            validate_webvtt_payload(b"\xff\xfe\xfd")

    async def test_master_and_media_playlist_rewriting_via_endpoints(self) -> None:
        valid_ts = _make_valid_ts_bytes(5)
        seen_headers: dict[str, dict[str, str]] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers[str(request.url)] = dict(request.headers)
            u = str(request.url)
            if "master.m3u8" in u:
                body = (
                    "#EXTM3U\n"
                    "#EXT-X-VERSION:4\n"
                    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="Japanese",URI="aud/ja.m3u8"\n'
                    '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub",NAME="English",URI="https://hc6kp.mysubsplay.com/en.vtt"\n'
                    "#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1280x720\n"
                    "720/index.m3u8\n"
                )
                return httpx.Response(200, text=body, headers={"Content-Type": "application/vnd.apple.mpegurl"})
            if "720/index.m3u8" in u:
                body = (
                    "#EXTM3U\n"
                    "#EXT-X-VERSION:3\n"
                    '#EXT-X-KEY:METHOD=AES-128,URI="https://hls.dramahot.top/k.bin"\n'
                    '#EXT-X-MAP:URI="init.mp4"\n'
                    "#EXTINF:4.0,\n"
                    "https://hls1.drama1.cfd/seg_00000.ts.jpg\n"
                    "#EXTINF:4.0,\n"
                    "seg_00001.ts.jpg\n"
                )
                return httpx.Response(200, text=body, headers={"Content-Type": "application/vnd.apple.mpegurl"})
            if "seg_00000.ts.jpg" in u:
                return httpx.Response(
                    206,
                    content=valid_ts,
                    headers={
                        "Content-Type": "image/jpeg",
                        "Content-Range": f"bytes 0-{len(valid_ts)-1}/{len(valid_ts)*10}",
                        "Content-Length": str(len(valid_ts)),
                        "Accept-Ranges": "bytes",
                    },
                )
            if "en.vtt" in u:
                return httpx.Response(
                    200,
                    text="WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nSub line\n",
                    headers={"Content-Type": "text/vtt"},
                )
            return httpx.Response(404, text="missing")

        settings = self._settings()
        proxy = AnyFilmProxyService(
            settings,
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        app = FastAPI()
        app.include_router(create_anyfilm_router(settings=settings, registry=ProviderRegistry(settings), proxy_service=proxy, register_defaults=False))
        client = TestClient(app)

        master_proxy = proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="anifam_anifam",
            target_url="https://hls.dramahot.top/p/master.m3u8?v=abc",
            resource_kind="hls",
            upstream_headers={
                "Referer": "https://zokoanime.video/",
                "Authorization": "Bearer INTERNAL_ONLY",
                "Cookie": "sid=INTERNAL_COOKIE",
            },
        )
        r_master = client.get(master_proxy)
        self.assertEqual(r_master.status_code, 200)
        text = r_master.text
        # Zero raw upstream URLs exposed in rewritten playlist.
        self.assertNotIn("hls.dramahot.top", text)
        self.assertNotIn("mysubsplay.com", text)
        self.assertIn("/integrations/anyfilm/proxy/hls/", text)
        self.assertIn("/integrations/anyfilm/proxy/subtitle/", text)

        # Follow rewritten variant playlist -> media playlist.
        lines = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual(len(lines), 1)
        r_media = client.get(lines[0])
        self.assertEqual(r_media.status_code, 200)
        media_text = r_media.text
        self.assertNotIn("hls1.drama1.cfd", media_text)
        self.assertNotIn("hls.dramahot.top", media_text)
        self.assertIn("/integrations/anyfilm/proxy/key/", media_text)
        self.assertIn("/integrations/anyfilm/proxy/segment/", media_text)

        # Request first rewritten segment WITH Range and verify client headers are NOT forwarded.
        seg_lines = [l.strip() for l in media_text.splitlines() if l.strip() and not l.startswith("#")]
        r_seg = client.get(
            seg_lines[0],
            headers={"Range": f"bytes=0-{len(valid_ts)-1}", "X-Evil-Header": "spoof", "Cookie": "evil=1"},
        )
        self.assertEqual(r_seg.status_code, 206)
        self.assertEqual(r_seg.headers["content-type"], "video/mp2t")
        self.assertEqual(r_seg.headers["accept-ranges"], "bytes")
        self.assertIn("bytes 0-", r_seg.headers["content-range"])
        self.assertEqual(r_seg.content, valid_ts)

        upstream_seg_hdrs = seen_headers["https://hls1.drama1.cfd/seg_00000.ts.jpg"]
        self.assertEqual(upstream_seg_hdrs["referer"], "https://zokoanime.video/")
        self.assertEqual(upstream_seg_hdrs["authorization"], "Bearer INTERNAL_ONLY")
        self.assertNotIn("x-evil-header", upstream_seg_hdrs)
        self.assertEqual(upstream_seg_hdrs["cookie"], "sid=INTERNAL_COOKIE")

        # Subtitle route returns valid WebVTT.
        sub_line = next(l for l in text.splitlines() if "TYPE=SUBTITLES" in l)
        sub_proxy = sub_line.split('URI="', 1)[1].split('"', 1)[0]
        r_sub = client.get(sub_proxy)
        self.assertEqual(r_sub.status_code, 200)
        self.assertTrue(r_sub.headers["content-type"].startswith("text/vtt"))
        self.assertTrue(r_sub.text.startswith("WEBVTT"))

        await proxy.aclose()

    async def test_playlist_rejects_disallowed_upstream_host(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="#EXTM3U\n#EXTINF:4.0,\nhttps://evil.example/seg.ts\n")

        proxy = AnyFilmProxyService(
            self._settings(),
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        url = proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="s1",
            target_url="https://hls.dramahot.top/p/index.m3u8",
            resource_kind="hls",
            upstream_headers={},
        )
        token = url.rsplit("/", 1)[1]
        with self.assertRaises(ProxyBlockedError):
            await proxy.fetch_hls_playlist(token)
        await proxy.aclose()

    async def test_redirect_to_disallowed_or_cross_host_blocked(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "https://hls1.drama1.cfd/seg.ts"})

        proxy = AnyFilmProxyService(
            self._settings(proxy_allow_cross_host_redirects=False),
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        url = proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="s1",
            target_url="https://hls.dramahot.top/p/index.m3u8",
            resource_kind="hls",
            upstream_headers={},
        )
        token = url.rsplit("/", 1)[1]
        with self.assertRaises(ProxyBlockedError):
            await proxy.fetch_hls_playlist(token)
        await proxy.aclose()

    async def test_dns_rebinding_peer_ip_mismatch_blocked(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text="#EXTM3U\n",
                extensions={"network_stream": _FakeNetworkStream("127.0.0.1")},
            )

        proxy = AnyFilmProxyService(
            self._settings(),
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        url = proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="s1",
            target_url="https://hls.dramahot.top/p/index.m3u8",
            resource_kind="hls",
            upstream_headers={},
        )
        token = url.rsplit("/", 1)[1]
        with self.assertRaises(ProxyBlockedError):
            await proxy.fetch_hls_playlist(token)
        await proxy.aclose()

    async def test_expired_and_invalid_playback_references(self) -> None:
        clock = _FakeClock()
        store = PlaybackRefStore(ttl_seconds=60.0, clock=clock)
        proxy = AnyFilmProxyService(self._settings(), ref_store=store, dns_resolver=_public_dns)

        with self.assertRaises(ProxyBlockedError):
            await proxy.fetch_hls_playlist("nonexistent-token")

        url = proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="s1",
            target_url="https://hls.dramahot.top/p/index.m3u8",
            resource_kind="hls",
            upstream_headers={},
        )
        token = url.rsplit("/", 1)[1]
        clock.advance(61.0)
        with self.assertRaises(ProxyBlockedError):
            await proxy.fetch_hls_playlist(token)
        await proxy.aclose()

    async def test_upstream_errors_timeouts_and_oversized_playlist(self) -> None:
        async def _run(handler, expected, **cfg):
            proxy = AnyFilmProxyService(
                self._settings(**cfg),
                dns_resolver=_public_dns,
                transport=httpx.MockTransport(handler),
            )
            url = proxy.mint_proxy_url(
                provider_id="anifam",
                source_id="s1",
                target_url="https://hls.dramahot.top/p/index.m3u8",
                resource_kind="hls",
                upstream_headers={},
            )
            token = url.rsplit("/", 1)[1]
            try:
                with self.assertRaises(expected):
                    await proxy.fetch_hls_playlist(token)
            finally:
                await proxy.aclose()

        await _run(lambda r: httpx.Response(403), UpstreamAccessError)
        await _run(lambda r: httpx.Response(404), UpstreamError)
        await _run(lambda r: httpx.Response(500), UpstreamError)
        await _run(lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")), UpstreamTimeoutError)
        await _run(
            lambda r: httpx.Response(200, text="#EXTM3U\n" + ("#comment\n" * 1000)),
            UpstreamError,
            proxy_max_playlist_bytes=4096,
        )

    async def test_feature_disabled_performs_zero_upstream_traffic(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, text="#EXTM3U\n")

        # Mint while enabled, then disable provider/master flag.
        enabled_proxy = AnyFilmProxyService(
            self._settings(integrations_enabled=True, anifam_enabled=True),
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        url = enabled_proxy.mint_proxy_url(
            provider_id="anifam",
            source_id="s1",
            target_url="https://hls.dramahot.top/p/index.m3u8",
            resource_kind="hls",
            upstream_headers={},
        )
        token = url.rsplit("/", 1)[1]

        disabled_proxy = AnyFilmProxyService(
            self._settings(integrations_enabled=True, anifam_enabled=False),
            ref_store=enabled_proxy.ref_store,
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(ProviderDisabledError):
            await disabled_proxy.fetch_hls_playlist(token)

        master_off_proxy = AnyFilmProxyService(
            self._settings(integrations_enabled=False, anifam_enabled=True),
            ref_store=enabled_proxy.ref_store,
            dns_resolver=_public_dns,
            transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(IntegrationsDisabledError):
            await master_off_proxy.fetch_hls_playlist(token)

        self.assertEqual(calls, 0)
        await enabled_proxy.aclose()
        await disabled_proxy.aclose()
        await master_off_proxy.aclose()

    def test_streams_rewrite_hides_raw_urls_and_headers(self) -> None:
        class _FakeAdapter:
            def get_internal_source(self, source_id: str):
                class _Int:
                    upstream_headers = {"Referer": "https://zokoanime.video/", "Cookie": "sid=secret"}
                return _Int()

        proxy = AnyFilmProxyService(self._settings(), dns_resolver=_public_dns)
        raw = StreamsResponse(
            provider_id="anifam",
            external_id="2824",
            selected_source_id="anifam_anifam",
            sources=[
                StreamSource(
                    source_id="anifam_anifam",
                    provider_id="anifam",
                    server_name="AniFam",
                    stream_url="https://hls.dramahot.top/p/master.m3u8",
                    stream_type="hls",
                    required_headers={"Referer": "https://zokoanime.video/"},
                    requires_proxy=True,
                )
            ],
            subtitles=[
                SubtitleTrack(
                    language="en",
                    label="English",
                    format="vtt",
                    url="https://hc6kp.mysubsplay.com/en.vtt",
                )
            ],
        )
        rewritten = proxy.rewrite_streams_response(_FakeAdapter(), raw)
        self.assertTrue(rewritten.sources[0].stream_url.startswith("/integrations/anyfilm/proxy/hls/"))
        self.assertEqual(rewritten.sources[0].required_headers, {})
        self.assertTrue(rewritten.subtitles[0].url.startswith("/integrations/anyfilm/proxy/subtitle/"))


if __name__ == "__main__":
    unittest.main()
