"""SSRF-hardened HLS, segment, key, and WebVTT subtitle proxy for AnyFilm providers.

Key security invariants:
- Clients NEVER submit arbitrary upstream URLs; they only pass opaque, random,
  short-lived playback references minted server-side from ``InternalStreamSource``.
- Strict HTTPS-only, port-443-only, credentials-free, non-IP-literal URL validation.
- Explicit per-provider hostname allowlist (confirmed AniFam CDN hosts).
- DNS resolution rejects any private, loopback, link-local, multicast, reserved,
  unspecified, or CGNAT IP address (protects against metadata/LAN SSRF & rebinding).
- Manual redirect handling re-validates every hop and blocks cross-host redirects
  unless explicitly allowed.
- Never forwards client-supplied arbitrary headers upstream; only server-side
  headers from the internal source record are sent.
- Precision MPEG-TS sync-byte verification (``0x47`` at 188-byte packet boundaries)
  before normalizing disguised MIME types to ``video/mp2t``.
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
from urllib.parse import urljoin, urlparse, urlsplit

import httpx

from .config import AnyFilmSettings
from .exceptions import (
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProxyBlockedError,
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from .schemas import StreamsResponse

logger = logging.getLogger(__name__)

ResourceKind = Literal["hls", "segment", "subtitle", "key"]

_MPEGTS_PACKET_SIZE = 188
_MPEGTS_SYNC_BYTE = 0x47
_HEAD_INSPECT_BYTES = 1024
_STREAM_CHUNK_BYTES = 64 * 1024
_VALID_RANGE_RE = re.compile(r"^bytes=\d*-\d*$")
_HLS_URI_ATTR_RE = re.compile(r'URI=(["\'])([^"\']+)\1', re.IGNORECASE)
_HLS_TAG_TYPE_RE = re.compile(r"\bTYPE=([A-Z0-9_-]+)", re.IGNORECASE)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_METADATA_V4 = ipaddress.ip_address("169.254.169.254")
_PROXY_ROUTE_PREFIX = "/integrations/anyfilm/proxy"

DnsResolver = Callable[[str], list[str]]


def default_dns_resolver(hostname: str) -> list[str]:
    """Resolve ``hostname`` to IP address strings via the system resolver."""
    infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ip_str = str(sockaddr[0])
            if ip_str not in ips:
                ips.append(ip_str)
    return ips


def _is_public_routable_ip(ip_str: str) -> bool:
    """Return True strictly for globally routable public unicast IP addresses."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1).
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
    # Catch integer / octal / hex IPv4 shorthand forms (e.g. 2130706433, 0x7f000001).
    if stripped.isdigit():
        return True
    if re.fullmatch(r"0x[0-9a-f]+", stripped, re.IGNORECASE):
        return True
    if re.fullmatch(r"(?:0x[0-9a-f]+|0[0-7]*|\d+)(?:\.(?:0x[0-9a-f]+|0[0-7]*|\d+)){1,3}", stripped, re.IGNORECASE):
        return True
    return False


def _sanitize_url_for_log(url: str) -> str:
    """Return scheme://host/path only, stripping query params that may carry tokens."""
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"
    except Exception:
        return "<invalid-url>"


def validate_upstream_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    dns_resolver: DnsResolver = default_dns_resolver,
    expected_host: str | None = None,
) -> tuple[str, frozenset[str]]:
    """Validate an upstream media URL against SSRF, scheme, port, allowlist, and DNS rules.

    Returns ``(normalized_hostname, validated_ip_set)``.
    """
    if not url or len(url) > 4096 or any(ch in url for ch in ("\r", "\n", "\x00")):
        raise ProxyBlockedError("Invalid or malformed upstream URL.")

    try:
        parsed = urlparse(url.strip())
    except ValueError as exc:
        raise ProxyBlockedError("Malformed upstream URL.") from exc

    if parsed.scheme.lower() != "https":
        raise ProxyBlockedError("Only HTTPS upstream URLs are permitted.")

    if parsed.username is not None or parsed.password is not None:
        raise ProxyBlockedError("URLs containing embedded credentials are forbidden.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ProxyBlockedError("Invalid port in upstream URL.") from exc

    if port not in (None, 443):
        raise ProxyBlockedError("Non-standard upstream ports are forbidden.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ProxyBlockedError("Upstream URL is missing a hostname.")

    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise ProxyBlockedError("Local hostnames are forbidden.")

    if _is_ip_literal(hostname):
        raise ProxyBlockedError("IP-literal upstream destinations are forbidden.")

    if hostname not in allowed_hosts:
        raise ProxyBlockedError("Upstream host is not in the approved allowlist.")

    if expected_host is not None and hostname != expected_host.lower():
        raise ProxyBlockedError("Cross-host redirect is not permitted.")

    try:
        resolved_ips = dns_resolver(hostname)
    except Exception as exc:
        logger.warning("Proxy DNS resolution failed for host=%s: %s", hostname, type(exc).__name__)
        raise ProxyBlockedError("Upstream hostname could not be resolved safely.") from exc

    if not resolved_ips:
        raise ProxyBlockedError("Upstream hostname resolved to no IP addresses.")

    validated_ips: set[str] = set()
    for ip_str in resolved_ips:
        if not _is_public_routable_ip(ip_str):
            logger.warning("Proxy blocked non-public IP for host=%s", hostname)
            raise ProxyBlockedError("Upstream hostname resolved to a non-public IP address.")
        validated_ips.add(ip_str)

    return hostname, frozenset(validated_ips)


def is_verified_mpeg_ts(head: bytes) -> bool:
    """Verify MPEG-TS sync byte (``0x47``) at 188-byte packet boundaries."""
    length = len(head)
    if length >= (_MPEGTS_PACKET_SIZE * 2) + 1:
        return (
            head[0] == _MPEGTS_SYNC_BYTE
            and head[_MPEGTS_PACKET_SIZE] == _MPEGTS_SYNC_BYTE
            and head[_MPEGTS_PACKET_SIZE * 2] == _MPEGTS_SYNC_BYTE
        )
    if length >= _MPEGTS_PACKET_SIZE + 1:
        return head[0] == _MPEGTS_SYNC_BYTE and head[_MPEGTS_PACKET_SIZE] == _MPEGTS_SYNC_BYTE
    return False


def normalize_segment_content_type(
    upstream_content_type: str | None,
    head: bytes,
    *,
    is_zero_offset: bool,
) -> str:
    """Only normalize to ``video/mp2t`` when MPEG-TS packet sync bytes are verified."""
    raw = (upstream_content_type or "").split(";", 1)[0].strip().lower()
    if is_zero_offset and is_verified_mpeg_ts(head):
        if not raw or raw.startswith("image/") or raw.startswith("text/") or raw == "application/octet-stream":
            return "video/mp2t"
        return raw
    if is_zero_offset and len(head) >= 8 and head[4:8] in (b"ftyp", b"styp", b"moov", b"sidx"):
        if not raw or raw.startswith("image/") or raw.startswith("text/") or raw == "application/octet-stream":
            return "video/mp4"
    if raw:
        return raw
    return "application/octet-stream"


def validate_webvtt_payload(data: bytes) -> bytes:
    """Reject binary payloads and verify valid UTF-8 WebVTT text."""
    if b"\x00" in data:
        raise UpstreamError("Subtitle response contained unexpected binary data.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UpstreamError("Subtitle response was not valid UTF-8 text.") from exc
    if not text.lstrip().startswith("WEBVTT"):
        raise UpstreamError("Subtitle response did not start with a valid WEBVTT header.")
    return text.encode("utf-8")


def sanitize_client_range(range_header: str | None) -> str | None:
    if not range_header:
        return None
    cleaned = range_header.strip()
    if _VALID_RANGE_RE.fullmatch(cleaned) and cleaned != "bytes=-":
        return cleaned
    return None


@dataclass(frozen=True)
class PlaybackRef:
    """Server-side opaque token target metadata (never exposed directly)."""

    token: str
    provider_id: str
    source_id: str
    target_url: str
    resource_kind: ResourceKind
    upstream_headers: dict[str, str] = field(default_factory=dict)
    expires_at: float = 0.0


class PlaybackRefStore:
    """Thread-safe bounded LRU store mapping random opaque tokens -> ``PlaybackRef``."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 7200.0,
        max_entries: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = max(1.0, ttl_seconds)
        self._max_entries = max(16, max_entries)
        self._clock = clock
        self._refs: OrderedDict[str, PlaybackRef] = OrderedDict()

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._refs.items() if v.expires_at <= now]
        for k in expired:
            self._refs.pop(k, None)
        while len(self._refs) > self._max_entries:
            self._refs.popitem(last=False)

    def mint(
        self,
        *,
        provider_id: str,
        source_id: str,
        target_url: str,
        resource_kind: ResourceKind,
        upstream_headers: dict[str, str],
    ) -> PlaybackRef:
        now = self._clock()
        self._prune(now)
        token = secrets.token_urlsafe(24)
        while token in self._refs:
            token = secrets.token_urlsafe(24)
        ref = PlaybackRef(
            token=token,
            provider_id=provider_id,
            source_id=source_id,
            target_url=target_url,
            resource_kind=resource_kind,
            upstream_headers=dict(upstream_headers),
            expires_at=now + self._ttl_seconds,
        )
        self._refs[token] = ref
        return ref

    def get(self, token: str) -> PlaybackRef | None:
        if not token or len(token) > 128:
            return None
        now = self._clock()
        ref = self._refs.get(token)
        if ref is None:
            return None
        if ref.expires_at <= now:
            self._refs.pop(token, None)
            return None
        self._refs.move_to_end(token)
        return ref

    def clear(self) -> None:
        self._refs.clear()


def _resolve_playlist_uri(base_url: str, raw_uri: str) -> str:
    trimmed = raw_uri.strip()
    if not trimmed:
        raise ProxyBlockedError("Empty URI reference inside HLS playlist.")
    is_relative = not urlparse(trimmed).scheme
    resolved = urljoin(base_url, trimmed)
    # Preserve parent playlist query params only for relative references lacking their own query.
    base_query = urlsplit(base_url).query
    if is_relative and base_query and not urlsplit(resolved).query:
        resolved = f"{resolved}?{base_query}"
    return resolved


def _classify_uri_kind(tag_line: str, resolved_url: str) -> ResourceKind:
    upper = tag_line.upper()
    path = urlparse(resolved_url).path.lower()
    if upper.startswith("#EXT-X-KEY"):
        return "key"
    if upper.startswith("#EXT-X-MAP"):
        return "segment"
    if upper.startswith("#EXT-X-MEDIA"):
        match = _HLS_TAG_TYPE_RE.search(tag_line)
        if match and match.group(1).upper() == "SUBTITLES":
            return "hls" if path.endswith(".m3u8") else "subtitle"
        return "hls" if path.endswith(".m3u8") else "segment"
    if path.endswith(".m3u8"):
        return "hls"
    if path.endswith(".vtt"):
        return "subtitle"
    return "segment"


@dataclass
class ProxiedSegmentStream:
    """Opened upstream streaming response with pre-inspected head bytes."""

    status_code: int
    content_type: str
    headers: dict[str, str]
    body_iterator: AsyncIterator[bytes]


class AnyFilmProxyService:
    """Isolated, reusable async HTTPX proxy enforcing SSRF, allowlist, and MIME rules."""

    def __init__(
        self,
        settings: AnyFilmSettings,
        *,
        ref_store: PlaybackRefStore | None = None,
        dns_resolver: DnsResolver = default_dns_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._ref_store = ref_store or PlaybackRefStore(
            ttl_seconds=settings.proxy_ref_ttl_seconds,
            max_entries=settings.proxy_ref_max_entries,
            clock=clock,
        )
        self._dns_resolver = dns_resolver
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(settings.proxy_max_concurrent_requests)

    @property
    def ref_store(self) -> PlaybackRefStore:
        return self._ref_store

    def _ensure_enabled(self, provider_id: str) -> None:
        if not self._settings.integrations_enabled:
            raise IntegrationsDisabledError(
                "AnyFilm integrations are currently disabled.",
                provider_id=provider_id,
            )
        if not self._settings.is_provider_enabled(provider_id):
            raise ProviderDisabledError(
                f"Provider '{provider_id}' is disabled by configuration.",
                provider_id=provider_id,
            )

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                connect=self._settings.connect_timeout_seconds,
                read=self._settings.request_timeout_seconds,
                write=self._settings.request_timeout_seconds,
                pool=self._settings.connect_timeout_seconds,
            )
            self._client = httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            )
        return self._client

    def _get_valid_ref(self, token: str, expected_kind: ResourceKind | None = None) -> PlaybackRef:
        if not self._settings.integrations_enabled:
            raise IntegrationsDisabledError("AnyFilm integrations are currently disabled.")
        ref = self._ref_store.get(token)
        if ref is None:
            raise ProxyBlockedError("Playback reference is invalid or expired.")
        self._ensure_enabled(ref.provider_id)
        if expected_kind is not None and ref.resource_kind != expected_kind:
            raise ProxyBlockedError("Playback reference does not match the requested resource type.")
        return ref

    def mint_proxy_url(
        self,
        *,
        provider_id: str,
        source_id: str,
        target_url: str,
        resource_kind: ResourceKind,
        upstream_headers: dict[str, str],
    ) -> str:
        """Validate ``target_url`` and return an opaque relative proxy URL."""
        allowed = self._settings.allowed_media_hosts_for(provider_id)
        validate_upstream_url(
            target_url,
            allowed_hosts=allowed,
            dns_resolver=self._dns_resolver,
        )
        ref = self._ref_store.mint(
            provider_id=provider_id,
            source_id=source_id,
            target_url=target_url,
            resource_kind=resource_kind,
            upstream_headers=upstream_headers,
        )
        return f"{_PROXY_ROUTE_PREFIX}/{resource_kind}/{ref.token}"

    def rewrite_streams_response(
        self,
        adapter,
        response: StreamsResponse,
    ) -> StreamsResponse:
        """Replace proxy-required upstream URLs with opaque server-side proxy references."""
        allowed = self._settings.allowed_media_hosts_for(response.provider_id)
        if not allowed:
            return response

        rewritten_sources = []
        for src in response.sources:
            if not src.requires_proxy:
                rewritten_sources.append(src)
                continue
            internal = adapter.get_internal_source(src.source_id)
            upstream_headers = internal.upstream_headers if internal else dict(src.required_headers)
            kind: ResourceKind = "hls" if src.stream_type == "hls" else "segment"
            try:
                proxy_url = self.mint_proxy_url(
                    provider_id=src.provider_id,
                    source_id=src.source_id,
                    target_url=src.stream_url,
                    resource_kind=kind,
                    upstream_headers=upstream_headers,
                )
            except ProxyBlockedError:
                # Skip sources pointing outside the approved allowlist rather than leaking raw URL.
                logger.warning("Skipped unapproved source host during proxy rewrite: provider=%s", src.provider_id)
                continue

            new_subs = []
            for sub in src.subtitles:
                if not sub.url:
                    continue
                try:
                    sub_proxy = self.mint_proxy_url(
                        provider_id=src.provider_id,
                        source_id=src.source_id,
                        target_url=sub.url,
                        resource_kind="subtitle",
                        upstream_headers=upstream_headers,
                    )
                    new_subs.append(sub.model_copy(update={"url": sub_proxy}))
                except ProxyBlockedError:
                    continue

            rewritten_sources.append(
                src.model_copy(
                    update={
                        "stream_url": proxy_url,
                        "subtitles": new_subs,
                        # Frontend uses the proxy route; no direct upstream headers needed.
                        "required_headers": {},
                    }
                )
            )

        selected_headers: dict[str, str] = {}
        if response.selected_source_id:
            sel_internal = adapter.get_internal_source(response.selected_source_id)
            if sel_internal:
                selected_headers = sel_internal.upstream_headers
        elif response.sources:
            first_internal = adapter.get_internal_source(response.sources[0].source_id)
            if first_internal:
                selected_headers = first_internal.upstream_headers

        rewritten_subs = []
        for sub in response.subtitles:
            if not sub.url:
                continue
            try:
                sub_proxy = self.mint_proxy_url(
                    provider_id=response.provider_id,
                    source_id=response.selected_source_id or "default",
                    target_url=sub.url,
                    resource_kind="subtitle",
                    upstream_headers=selected_headers,
                )
                rewritten_subs.append(sub.model_copy(update={"url": sub_proxy}))
            except ProxyBlockedError:
                continue

        selected_id = response.selected_source_id
        if selected_id and all(s.source_id != selected_id for s in rewritten_sources):
            selected_id = rewritten_sources[0].source_id if rewritten_sources else None

        return response.model_copy(
            update={
                "selected_source_id": selected_id,
                "sources": rewritten_sources,
                "subtitles": rewritten_subs,
            }
        )

    def _verify_peer_ip(self, response: httpx.Response, validated_ips: frozenset[str], host: str) -> None:
        """Best-effort DNS-rebinding check against the connected socket peer IP."""
        stream = response.extensions.get("network_stream")
        if stream is None:
            return
        try:
            peer = stream.get_extra_info("peername")
        except Exception:
            return
        if not peer or not isinstance(peer, tuple) or not peer[0]:
            return
        peer_ip = str(peer[0])
        if not _is_public_routable_ip(peer_ip) or peer_ip not in validated_ips:
            logger.warning("Proxy blocked mismatched/non-public peer IP for host=%s", host)
            raise ProxyBlockedError("Connection peer IP failed DNS-rebinding verification.")

    async def _open_validated_stream(
        self,
        ref: PlaybackRef,
        *,
        range_header: str | None = None,
    ) -> tuple[httpx.Response, str, str]:
        """Open a streaming GET enforcing SSRF validation on the initial URL and every redirect hop."""
        client = self._ensure_client()
        allowed = self._settings.allowed_media_hosts_for(ref.provider_id)
        initial_host, validated_ips = validate_upstream_url(
            ref.target_url,
            allowed_hosts=allowed,
            dns_resolver=self._dns_resolver,
        )
        current_url = ref.target_url
        current_host = initial_host
        headers = dict(ref.upstream_headers)
        safe_range = sanitize_client_range(range_header)
        if safe_range:
            headers["Range"] = safe_range

        for hop in range(self._settings.proxy_max_redirects + 1):
            req = client.build_request("GET", current_url, headers=headers)
            try:
                response = await client.send(req, stream=True)
            except httpx.TimeoutException as exc:
                logger.warning("Proxy timeout: kind=%s url=%s", ref.resource_kind, _sanitize_url_for_log(current_url))
                raise UpstreamTimeoutError(
                    "Upstream media server took too long to respond.",
                    provider_id=ref.provider_id,
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning("Proxy network error: kind=%s error=%s", ref.resource_kind, type(exc).__name__)
                raise UpstreamError(
                    "Could not connect to upstream media server.",
                    provider_id=ref.provider_id,
                ) from exc

            try:
                self._verify_peer_ip(response, validated_ips, current_host)
            except ProxyBlockedError:
                await response.aclose()
                raise

            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                await response.aclose()
                if hop >= self._settings.proxy_max_redirects:
                    raise UpstreamError(
                        "Upstream exceeded maximum redirect hops.",
                        provider_id=ref.provider_id,
                    )
                if not location:
                    raise UpstreamError(
                        "Upstream redirect missing Location header.",
                        provider_id=ref.provider_id,
                    )
                next_url = urljoin(current_url, location)
                expected_host = None if self._settings.proxy_allow_cross_host_redirects else initial_host
                current_host, validated_ips = validate_upstream_url(
                    next_url,
                    allowed_hosts=allowed,
                    dns_resolver=self._dns_resolver,
                    expected_host=expected_host,
                )
                current_url = next_url
                continue

            if response.status_code in (401, 403):
                status = response.status_code
                await response.aclose()
                logger.warning("Proxy upstream access denied: status=%s host=%s", status, current_host)
                raise UpstreamAccessError(
                    f"Upstream media rejected request (HTTP {status}).",
                    provider_id=ref.provider_id,
                )

            if response.status_code not in (200, 206, 416):
                status = response.status_code
                await response.aclose()
                logger.warning("Proxy upstream HTTP error: status=%s host=%s", status, current_host)
                raise UpstreamError(
                    f"Upstream media request failed (HTTP {status}).",
                    provider_id=ref.provider_id,
                )

            return response, current_url, current_host

        raise UpstreamError("Upstream exceeded maximum redirect hops.", provider_id=ref.provider_id)

    async def _read_bounded_bytes(self, response: httpx.Response, *, max_bytes: int, provider_id: str) -> bytes:
        chunks: list[bytes] = []
        total = 0
        try:
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise UpstreamError(
                        "Upstream response exceeded maximum allowed size.",
                        provider_id=provider_id,
                    )
                chunks.append(chunk)
        finally:
            await response.aclose()
        return b"".join(chunks)

    def rewrite_hls_playlist(self, playlist_text: str, *, effective_url: str, ref: PlaybackRef) -> str:
        """Rewrite every URI reference inside an HLS playlist to opaque proxy routes."""
        if not playlist_text.lstrip("\ufeff \t\r\n").startswith("#EXTM3U"):
            raise UpstreamError(
                "Upstream response was not a valid HLS playlist.",
                provider_id=ref.provider_id,
            )

        out_lines: list[str] = []
        expect_variant_uri = False

        for line in playlist_text.splitlines():
            trimmed = line.strip()
            if not trimmed:
                out_lines.append("")
                continue

            if trimmed.startswith("#"):
                if trimmed.upper().startswith("#EXT-X-STREAM-INF"):
                    expect_variant_uri = True
                if "URI=" in trimmed or "uri=" in trimmed:
                    def _replace_attr(match: re.Match[str]) -> str:
                        quote = match.group(1)
                        raw_uri = match.group(2)
                        resolved = _resolve_playlist_uri(effective_url, raw_uri)
                        kind = _classify_uri_kind(trimmed, resolved)
                        proxied = self.mint_proxy_url(
                            provider_id=ref.provider_id,
                            source_id=ref.source_id,
                            target_url=resolved,
                            resource_kind=kind,
                            upstream_headers=ref.upstream_headers,
                        )
                        return f"URI={quote}{proxied}{quote}"

                    out_lines.append(_HLS_URI_ATTR_RE.sub(_replace_attr, trimmed))
                else:
                    out_lines.append(trimmed)
                continue

            resolved = _resolve_playlist_uri(effective_url, trimmed)
            kind: ResourceKind = "hls" if (expect_variant_uri or urlparse(resolved).path.lower().endswith(".m3u8")) else "segment"
            expect_variant_uri = False
            proxied = self.mint_proxy_url(
                provider_id=ref.provider_id,
                source_id=ref.source_id,
                target_url=resolved,
                resource_kind=kind,
                upstream_headers=ref.upstream_headers,
            )
            out_lines.append(proxied)

        return "\n".join(out_lines) + "\n"

    async def fetch_hls_playlist(self, token: str) -> str:
        ref = self._get_valid_ref(token, expected_kind="hls")
        async with self._semaphore:
            response, effective_url, _ = await self._open_validated_stream(ref)
            raw = await self._read_bounded_bytes(
                response,
                max_bytes=self._settings.proxy_max_playlist_bytes,
                provider_id=ref.provider_id,
            )
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UpstreamError("HLS playlist was not valid UTF-8.", provider_id=ref.provider_id) from exc
        return self.rewrite_hls_playlist(text, effective_url=effective_url, ref=ref)

    async def fetch_subtitle(self, token: str) -> bytes:
        ref = self._get_valid_ref(token, expected_kind="subtitle")
        async with self._semaphore:
            response, _, _ = await self._open_validated_stream(ref)
            raw = await self._read_bounded_bytes(
                response,
                max_bytes=self._settings.proxy_max_subtitle_bytes,
                provider_id=ref.provider_id,
            )
        return validate_webvtt_payload(raw)

    async def fetch_key(self, token: str) -> bytes:
        ref = self._get_valid_ref(token, expected_kind="key")
        async with self._semaphore:
            response, _, _ = await self._open_validated_stream(ref)
            return await self._read_bounded_bytes(
                response,
                max_bytes=self._settings.proxy_max_key_bytes,
                provider_id=ref.provider_id,
            )

    async def open_segment_stream(
        self,
        token: str,
        *,
        range_header: str | None = None,
    ) -> ProxiedSegmentStream:
        ref = self._get_valid_ref(token, expected_kind="segment")
        safe_range = sanitize_client_range(range_header)
        is_zero_offset = safe_range is None or safe_range.startswith("bytes=0-")

        await self._semaphore.acquire()
        released = False

        def _release_once() -> None:
            nonlocal released
            if not released:
                released = True
                self._semaphore.release()

        try:
            response, _, _ = await self._open_validated_stream(ref, range_header=safe_range)
        except Exception:
            _release_once()
            raise

        # Handle 416 cleanly with no body.
        if response.status_code == 416:
            resp_headers = {}
            if response.headers.get("content-range"):
                resp_headers["Content-Range"] = response.headers["content-range"]
            await response.aclose()
            _release_once()

            async def _empty_iter() -> AsyncIterator[bytes]:
                if False:
                    yield b""

            return ProxiedSegmentStream(
                status_code=416,
                content_type="application/octet-stream",
                headers=resp_headers,
                body_iterator=_empty_iter(),
            )

        # Peek only initial bytes for verified MPEG-TS sync-byte MIME inspection.
        byte_iter = response.aiter_bytes(chunk_size=_STREAM_CHUNK_BYTES)
        head_chunks: list[bytes] = []
        head_len = 0
        try:
            while head_len < _HEAD_INSPECT_BYTES:
                try:
                    chunk = await byte_iter.__anext__()
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                head_chunks.append(chunk)
                head_len += len(chunk)
                if head_len > self._settings.proxy_max_segment_bytes:
                    raise UpstreamError(
                        "Upstream segment exceeded maximum allowed size.",
                        provider_id=ref.provider_id,
                    )
        except Exception:
            await response.aclose()
            _release_once()
            raise

        head_bytes = b"".join(head_chunks)
        content_type = normalize_segment_content_type(
            response.headers.get("content-type"),
            head_bytes,
            is_zero_offset=is_zero_offset,
        )

        resp_headers: dict[str, str] = {}
        for hname in ("content-length", "content-range", "accept-ranges"):
            val = response.headers.get(hname)
            if val:
                resp_headers[hname.title()] = val
        if "Accept-Ranges" not in resp_headers:
            resp_headers["Accept-Ranges"] = "bytes"

        max_seg = self._settings.proxy_max_segment_bytes

        async def _stream_body() -> AsyncIterator[bytes]:
            sent = len(head_bytes)
            try:
                if head_bytes:
                    yield head_bytes
                async for chunk in byte_iter:
                    sent += len(chunk)
                    if sent > max_seg:
                        logger.warning("Proxy terminated oversized segment stream for provider=%s", ref.provider_id)
                        break
                    yield chunk
            finally:
                await response.aclose()
                _release_once()

        return ProxiedSegmentStream(
            status_code=response.status_code,
            content_type=content_type,
            headers=resp_headers,
            body_iterator=_stream_body(),
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
