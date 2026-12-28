"""SSRF-hardened opaque-reference media proxy for Anivexa playback.

Security invariants:
- Clients NEVER submit arbitrary URLs. Only opaque random server-minted tokens
  bound to URLs discovered from Anivexa ``/watch`` responses or parsed from
  server-fetched ``#EXTM3U`` playlists are accepted.
- Strict HTTPS-only, port-443-only, no credentials, no IP literals, no local
  hostnames, and DNS verification requiring globally routable public IPs.
- Redirect hops are followed manually and re-validated against SSRF rules.
- Only non-credential playback headers (referer, origin, user-agent) captured
  server-side are sent upstream; client headers are never forwarded blindly.
- Bounded byte limits and concurrency semaphore prevent resource exhaustion.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import secrets
import socket
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urljoin, urlparse

import httpx

from .config import AnivexaSettings
from .exceptions import (
    AnivexaDisabledError,
    AnivexaNotFoundError,
    AnivexaUpstreamError,
    AnivexaUpstreamTimeoutError,
)
from .models import AnivexaWatchResponse, sanitize_public_headers

logger = logging.getLogger(__name__)

ResourceKind = Literal["hls", "segment", "key", "subtitle", "mp4"]

_PROXY_PREFIX = "/integrations/anivexa/proxy"
_STREAM_CHUNK_BYTES = 64 * 1024
_MP4_DEFAULT_CHUNK_BYTES = 4 * 1024 * 1024
_VALID_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_HLS_URI_ATTR_RE = re.compile(r'URI=(["\'])([^"\']+)\1', re.IGNORECASE)
_HLS_TAG_TYPE_RE = re.compile(r"\bTYPE=([A-Z0-9_-]+)", re.IGNORECASE)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_METADATA_V4 = ipaddress.ip_address("169.254.169.254")
_MPEGTS_PACKET_SIZE = 188
_MPEGTS_SYNC_BYTE = 0x47

DnsResolver = Callable[[str], list[str]]


class AnivexaProxyBlockedError(AnivexaUpstreamError):
    code = "proxy_blocked"
    http_status = 403


def default_dns_resolver(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ip_str = str(sockaddr[0])
            if ip_str not in ips:
                ips.append(ip_str)
    return ips


def _is_public_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address):
        if addr == _METADATA_V4 or addr in _CGNAT_NET:
            return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _is_ip_literal(hostname: str) -> bool:
    stripped = hostname.strip("[]")
    try:
        ipaddress.ip_address(stripped)
        return True
    except ValueError:
        pass
    if stripped.isdigit():
        return True
    if re.fullmatch(r"0x[0-9a-f]+", stripped, re.IGNORECASE):
        return True
    if re.fullmatch(r"(?:0x[0-9a-f]+|0[0-7]*|\d+)(?:\.(?:0x[0-9a-f]+|0[0-7]*|\d+)){1,3}", stripped, re.IGNORECASE):
        return True
    return False


def validate_public_https_url(
    url: str,
    *,
    dns_resolver: DnsResolver = default_dns_resolver,
    expected_root_domain: str | None = None,
) -> str:
    """Validate that ``url`` is a public HTTPS URL free of SSRF hazards.

    Returns the normalized lowercase hostname.
    """
    if not url or len(url) > 4096 or any(ch in url for ch in ("\r", "\n", "\x00")):
        raise AnivexaProxyBlockedError("Invalid or malformed media URL.")
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise AnivexaProxyBlockedError("Only HTTPS media URLs may be proxied.")
    if parsed.username is not None or parsed.password is not None:
        raise AnivexaProxyBlockedError("Media URLs with embedded credentials are forbidden.")
    if parsed.port not in (None, 443):
        raise AnivexaProxyBlockedError("Non-standard media ports are forbidden.")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname or hostname == "localhost" or hostname.endswith((".localhost", ".local")):
        raise AnivexaProxyBlockedError("Local hostnames are forbidden.")
    if _is_ip_literal(hostname):
        raise AnivexaProxyBlockedError("IP-literal media destinations are forbidden.")
    if expected_root_domain:
        root = expected_root_domain.lower().rstrip(".")
        if hostname != root and not hostname.endswith(f".{root}"):
            raise AnivexaProxyBlockedError("Redirect or playlist URI escaped the approved media host.")
    try:
        ips = dns_resolver(hostname)
    except Exception as exc:
        raise AnivexaProxyBlockedError("Could not resolve media hostname.") from exc
    if not ips or not all(_is_public_ip(ip) for ip in ips):
        raise AnivexaProxyBlockedError("Media hostname resolved to a non-public address.")
    return hostname


def _looks_like_mpegts(chunk: bytes) -> bool:
    if len(chunk) < _MPEGTS_PACKET_SIZE + 1:
        return False
    return chunk[0] == _MPEGTS_SYNC_BYTE and chunk[_MPEGTS_PACKET_SIZE] == _MPEGTS_SYNC_BYTE


@dataclass(frozen=True)
class _ProxyEntry:
    kind: ResourceKind
    url: str
    headers: dict[str, str]
    root_domain: str
    expires_at: float
    provider: str = ""


@dataclass
class ProxiedStream:
    body_iterator: AsyncIterator[bytes]
    status_code: int
    content_type: str
    headers: dict[str, str] = field(default_factory=dict)


class AnivexaProxyService:
    """Opaque-reference HLS, key, subtitle, and bounded MP4 Range proxy."""

    def __init__(
        self,
        settings: AnivexaSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        dns_resolver: DnsResolver = default_dns_resolver,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._dns_resolver = dns_resolver
        self._clock = clock
        self._entries: OrderedDict[str, _ProxyEntry] = OrderedDict()
        self._semaphore = asyncio.Semaphore(settings.proxy_max_concurrent_requests)
        self._timeout = httpx.Timeout(
            connect=settings.connect_timeout_seconds,
            read=settings.request_timeout_seconds,
            write=settings.request_timeout_seconds,
            pool=settings.connect_timeout_seconds,
        )

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
        )

    def _mint_ref(
        self,
        *,
        kind: ResourceKind,
        url: str,
        headers: dict[str, str],
        provider: str,
        expected_root_domain: str | None = None,
    ) -> str:
        hostname = validate_public_https_url(
            url,
            dns_resolver=self._dns_resolver,
            expected_root_domain=expected_root_domain,
        )
        # Allow child playlist URIs / redirects within the same host or parent registrable domain.
        root_domain = expected_root_domain or hostname
        token = secrets.token_urlsafe(24)
        now = self._clock()
        self._prune_expired(now)
        self._entries[token] = _ProxyEntry(
            kind=kind,
            url=url.strip(),
            headers=sanitize_public_headers(headers),
            root_domain=root_domain,
            expires_at=now + self._settings.proxy_ref_ttl_seconds,
            provider=provider,
        )
        self._entries.move_to_end(token)
        while len(self._entries) > self._settings.proxy_ref_max_entries:
            self._entries.popitem(last=False)
        return f"{_PROXY_PREFIX}/{kind}/{token}"

    def _prune_expired(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if now >= v.expires_at]
        for k in expired:
            self._entries.pop(k, None)

    def _resolve_ref(self, expected_kind: ResourceKind, ref: str) -> _ProxyEntry:
        if not self._settings.enabled:
            raise AnivexaDisabledError("Anivexa integration is disabled.")
        if not ref or len(ref) > 128 or not re.fullmatch(r"[A-Za-z0-9_-]+", ref):
            raise AnivexaNotFoundError("Invalid playback reference.")
        entry = self._entries.get(ref)
        if entry is None or entry.kind != expected_kind:
            raise AnivexaNotFoundError("Playback reference expired or not found.")
        if self._clock() >= entry.expires_at:
            self._entries.pop(ref, None)
            raise AnivexaNotFoundError("Playback reference has expired.")
        return entry

    def rewrite_watch_response(self, response: AnivexaWatchResponse) -> AnivexaWatchResponse:
        """Mint opaque proxy routes for direct HLS/MP4/subtitle sources that need proxy/CORS/Referer."""
        if not self._settings.proxy_enabled:
            return response

        rewritten_sources = []
        for source in response.sources:
            if source.is_embed or source.needs_manifest_decode or source.stream_type == "dash":
                rewritten_sources.append(source)
                continue

            if source.stream_type not in {"hls", "mp4"}:
                rewritten_sources.append(source)
                continue

            # AnimeGG MP4s 302-redirect to a cross-host non-443 port (vidcache.net:8161);
            # keep them unproxied so the frontend cleanly picks AnimeGG's embed fallback.
            if source.provider == "animegg" and source.stream_type == "mp4":
                rewritten_sources.append(source)
                continue

            kind: ResourceKind = "hls" if source.stream_type == "hls" else "mp4"
            headers = dict(source.required_headers)
            if "referer" in headers and "origin" not in headers:
                rp = urlparse(headers["referer"])
                if rp.scheme in {"http", "https"} and rp.netloc:
                    headers["origin"] = f"{rp.scheme}://{rp.netloc}"
            headers.setdefault(
                "user-agent",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            )
            try:
                proxy_url = self._mint_ref(
                    kind=kind,
                    url=source.stream_url,
                    headers=headers,
                    provider=source.provider,
                )
            except AnivexaProxyBlockedError as exc:
                logger.warning("Skipped minting Anivexa %s proxy ref for %s: %s", kind, source.provider, exc.message)
                rewritten_sources.append(source)
                continue

            rewritten_subs = self._rewrite_subtitles(source.subtitles, headers=headers, provider=source.provider)
            rewritten_sources.append(
                source.model_copy(
                    update={
                        "stream_url": proxy_url,
                        "requires_proxy": True,
                        "requires_referer": False,
                        "required_headers": {},
                        "subtitles": rewritten_subs,
                    }
                )
            )

        top_headers = {}
        for src in response.sources:
            if src.required_headers:
                top_headers = dict(src.required_headers)
                break
        rewritten_top_subs = self._rewrite_subtitles(
            response.subtitles,
            headers=top_headers,
            provider=response.provider,
        )

        return response.model_copy(
            update={
                "sources": rewritten_sources,
                "subtitles": rewritten_top_subs,
            }
        )

    def _rewrite_subtitles(self, tracks, *, headers: dict[str, str], provider: str):
        updated = []
        for track in tracks:
            if track.format != "vtt":
                updated.append(track)
                continue
            try:
                proxy_url = self._mint_ref(
                    kind="subtitle",
                    url=track.url,
                    headers=headers,
                    provider=provider,
                )
                updated.append(track.model_copy(update={"url": proxy_url}))
            except AnivexaProxyBlockedError:
                updated.append(track)
        return updated

    async def _get_with_validated_redirects(
        self,
        client: httpx.AsyncClient,
        entry: _ProxyEntry,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[httpx.Response, str]:
        current_url = entry.url
        req_headers = {
            **{k.title(): v for k, v in entry.headers.items()},
            **(extra_headers or {}),
        }
        max_hops = self._settings.proxy_max_redirects
        for hop in range(max_hops + 1):
            validate_public_https_url(
                current_url,
                dns_resolver=self._dns_resolver,
                expected_root_domain=entry.root_domain if hop > 0 else None,
            )
            req = client.build_request("GET", current_url, headers=req_headers)
            response = await client.send(req, stream=True)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                await response.aclose()
                if not location:
                    raise AnivexaUpstreamError("Upstream redirect missing Location header.", provider=entry.provider)
                if hop >= max_hops:
                    raise AnivexaProxyBlockedError("Too many upstream redirects.", provider=entry.provider)
                current_url = urljoin(current_url, location)
                continue
            return response, current_url
        raise AnivexaProxyBlockedError("Exceeded redirect limit.", provider=entry.provider)

    async def _read_bounded(
        self,
        response: httpx.Response,
        *,
        limit: int,
        provider: str,
    ) -> bytes:
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > limit:
                raise AnivexaUpstreamError("Upstream media response exceeded size limit.", provider=provider)
            chunks.append(chunk)
        return b"".join(chunks)

    async def fetch_hls_playlist(self, ref: str) -> bytes:
        entry = self._resolve_ref("hls", ref)
        async with self._semaphore:
            try:
                async with self._build_client() as client:
                    response, final_url = await self._get_with_validated_redirects(client, entry)
                    try:
                        if response.status_code in {401, 403}:
                            raise AnivexaUpstreamError(
                                f"Upstream media rejected request (HTTP {response.status_code}).",
                                provider=entry.provider,
                            )
                        if response.status_code >= 400:
                            raise AnivexaUpstreamError(
                                f"Upstream playlist returned HTTP {response.status_code}.",
                                provider=entry.provider,
                            )
                        raw = await self._read_bounded(
                            response,
                            limit=self._settings.proxy_max_playlist_bytes,
                            provider=entry.provider,
                        )
                    finally:
                        await response.aclose()
            except httpx.TimeoutException as exc:
                raise AnivexaUpstreamTimeoutError("Upstream HLS playlist timed out.", provider=entry.provider) from exc
            except httpx.HTTPError as exc:
                raise AnivexaUpstreamError("Failed to fetch upstream HLS playlist.", provider=entry.provider) from exc

        text = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
        if not text.lstrip().startswith("#EXTM3U"):
            raise AnivexaUpstreamError("Upstream response is not a valid HLS playlist.", provider=entry.provider)

        rewritten = self._rewrite_m3u8(text, base_url=final_url, entry=entry)
        return rewritten.encode("utf-8")

    def _rewrite_m3u8(self, text: str, *, base_url: str, entry: _ProxyEntry) -> str:
        out_lines: list[str] = []
        base_host = (urlparse(base_url).hostname or entry.root_domain).lower()

        def _classify_uri(tag_line: str, target_url: str) -> ResourceKind:
            upper = tag_line.upper()
            if upper.startswith("#EXT-X-KEY"):
                return "key"
            if upper.startswith("#EXT-X-MEDIA"):
                m = _HLS_TAG_TYPE_RE.search(tag_line)
                if m and m.group(1).upper() == "SUBTITLES":
                    return "hls"
                return "hls"
            if upper.startswith("#EXT-X-MAP"):
                return "segment"
            path = urlparse(target_url).path.lower()
            if path.endswith(".m3u8"):
                return "hls"
            return "segment"

        def _mint_child(abs_url: str, kind: ResourceKind) -> str:
            child_host = (urlparse(abs_url).hostname or "").lower()
            # Permit same host (and child playlists referencing same provider host).
            expected = base_host if child_host == base_host else None
            return self._mint_ref(
                kind=kind,
                url=abs_url,
                headers=entry.headers,
                provider=entry.provider,
                expected_root_domain=expected,
            )

        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                out_lines.append(raw_line)
                continue
            if stripped.startswith("#"):
                def _replace_attr(match: re.Match[str]) -> str:
                    quote, uri_val = match.group(1), match.group(2)
                    abs_url = urljoin(base_url, uri_val)
                    kind = _classify_uri(stripped, abs_url)
                    try:
                        proxied = _mint_child(abs_url, kind)
                        return f"URI={quote}{proxied}{quote}"
                    except AnivexaProxyBlockedError:
                        return match.group(0)

                out_lines.append(_HLS_URI_ATTR_RE.sub(_replace_attr, raw_line))
                continue

            abs_url = urljoin(base_url, stripped)
            kind = _classify_uri("", abs_url)
            try:
                out_lines.append(_mint_child(abs_url, kind))
            except AnivexaProxyBlockedError:
                out_lines.append(raw_line)

        return "\n".join(out_lines) + "\n"

    async def fetch_key(self, ref: str) -> bytes:
        entry = self._resolve_ref("key", ref)
        async with self._semaphore:
            try:
                async with self._build_client() as client:
                    response, _ = await self._get_with_validated_redirects(client, entry)
                    try:
                        if response.status_code >= 400:
                            raise AnivexaUpstreamError(
                                f"Upstream key returned HTTP {response.status_code}.",
                                provider=entry.provider,
                            )
                        return await self._read_bounded(
                            response,
                            limit=self._settings.proxy_max_key_bytes,
                            provider=entry.provider,
                        )
                    finally:
                        await response.aclose()
            except httpx.TimeoutException as exc:
                raise AnivexaUpstreamTimeoutError("Upstream key request timed out.", provider=entry.provider) from exc
            except httpx.HTTPError as exc:
                raise AnivexaUpstreamError("Failed to fetch upstream HLS key.", provider=entry.provider) from exc

    async def fetch_subtitle(self, ref: str) -> bytes:
        entry = self._resolve_ref("subtitle", ref)
        async with self._semaphore:
            try:
                async with self._build_client() as client:
                    response, _ = await self._get_with_validated_redirects(client, entry)
                    try:
                        if response.status_code >= 400:
                            raise AnivexaUpstreamError(
                                f"Upstream subtitle returned HTTP {response.status_code}.",
                                provider=entry.provider,
                            )
                        return await self._read_bounded(
                            response,
                            limit=self._settings.proxy_max_subtitle_bytes,
                            provider=entry.provider,
                        )
                    finally:
                        await response.aclose()
            except httpx.TimeoutException as exc:
                raise AnivexaUpstreamTimeoutError("Upstream subtitle request timed out.", provider=entry.provider) from exc
            except httpx.HTTPError as exc:
                raise AnivexaUpstreamError("Failed to fetch upstream subtitle.", provider=entry.provider) from exc

    async def open_segment_stream(self, ref: str, *, range_header: str | None = None) -> ProxiedStream:
        entry = self._resolve_ref("segment", ref)
        extra: dict[str, str] = {}
        if range_header and _VALID_RANGE_RE.match(range_header.strip()):
            extra["Range"] = range_header.strip()

        await self._semaphore.acquire()
        client = self._build_client()
        response: httpx.Response | None = None
        try:
            response, _ = await self._get_with_validated_redirects(client, entry, extra_headers=extra)
            if response.status_code in {401, 403}:
                raise AnivexaUpstreamError(
                    f"Upstream segment rejected request (HTTP {response.status_code}).",
                    provider=entry.provider,
                )
            if response.status_code >= 400:
                raise AnivexaUpstreamError(
                    f"Upstream segment returned HTTP {response.status_code}.",
                    provider=entry.provider,
                )

            raw_iter = response.aiter_bytes(chunk_size=_STREAM_CHUNK_BYTES)
            first_chunk = b""
            try:
                first_chunk = await raw_iter.__anext__()
            except StopAsyncIteration:
                first_chunk = b""

            ct = (response.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()
            if _looks_like_mpegts(first_chunk) and ct not in {"video/mp2t", "video/mp4"}:
                ct = "video/mp2t"

            out_headers = {"Cache-Control": "private, max-age=120"}
            for hdr in ("content-range", "accept-ranges", "content-length"):
                val = response.headers.get(hdr)
                if val:
                    out_headers[hdr.title()] = val

            max_bytes = self._settings.proxy_max_segment_bytes
            status_code = response.status_code

            async def _gen() -> AsyncIterator[bytes]:
                sent = 0
                try:
                    if first_chunk:
                        sent += len(first_chunk)
                        if sent <= max_bytes:
                            yield first_chunk
                    async for chunk in raw_iter:
                        sent += len(chunk)
                        if sent > max_bytes:
                            break
                        yield chunk
                finally:
                    await response.aclose()
                    await client.aclose()
                    self._semaphore.release()

            return ProxiedStream(
                body_iterator=_gen(),
                status_code=status_code,
                content_type=ct,
                headers=out_headers,
            )
        except BaseException:
            if response is not None:
                await response.aclose()
            await client.aclose()
            self._semaphore.release()
            raise

    async def open_mp4_stream(self, ref: str, *, range_header: str | None = None) -> ProxiedStream:
        """Bounded HTTP Range proxy for MP4 streams requiring Referer headers."""
        entry = self._resolve_ref("mp4", ref)
        start = 0
        end: int | None = None
        if range_header and (m := _VALID_RANGE_RE.match(range_header.strip())):
            s_raw, e_raw = m.group(1), m.group(2)
            if s_raw:
                start = int(s_raw)
            if e_raw:
                end = int(e_raw)
        # Bound each upstream range request so large MP4s stream smoothly without buffering.
        if end is None or (end - start + 1) > _MP4_DEFAULT_CHUNK_BYTES:
            end = start + _MP4_DEFAULT_CHUNK_BYTES - 1
        extra = {"Range": f"bytes={start}-{end}"}

        await self._semaphore.acquire()
        client = self._build_client()
        response: httpx.Response | None = None
        try:
            response, _ = await self._get_with_validated_redirects(client, entry, extra_headers=extra)
            if response.status_code >= 400:
                raise AnivexaUpstreamError(
                    f"Upstream MP4 returned HTTP {response.status_code}.",
                    provider=entry.provider,
                )

            raw_ct = (response.headers.get("content-type") or "video/mp4").split(";")[0].strip().lower()
            content_type = raw_ct if raw_ct.startswith("video/") else "video/mp4"
            out_headers = {
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, max-age=60",
            }
            for hdr in ("content-range", "content-length"):
                val = response.headers.get(hdr)
                if val:
                    out_headers[hdr.title()] = val

            status_code = response.status_code
            max_bytes = _MP4_DEFAULT_CHUNK_BYTES + _STREAM_CHUNK_BYTES

            async def _gen() -> AsyncIterator[bytes]:
                sent = 0
                try:
                    async for chunk in response.aiter_bytes(chunk_size=_STREAM_CHUNK_BYTES):
                        sent += len(chunk)
                        if sent > max_bytes:
                            break
                        yield chunk
                finally:
                    await response.aclose()
                    await client.aclose()
                    self._semaphore.release()

            return ProxiedStream(
                body_iterator=_gen(),
                status_code=status_code,
                content_type=content_type,
                headers=out_headers,
            )
        except BaseException:
            if response is not None:
                await response.aclose()
            await client.aclose()
            self._semaphore.release()
            raise
