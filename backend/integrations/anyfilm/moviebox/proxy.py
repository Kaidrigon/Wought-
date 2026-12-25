"""Isolated, SSRF-hardened, bounded Range-streaming MP4 proxy for MovieBox.

Reuses shared SSRF/DNS/ref-store primitives from ``integrations.anyfilm.proxy``
without modifying HLS segment limits or HLS playlist rewriting.

Key invariants:
- Opaque server-minted playback references scoped strictly to ``moviebox``.
- Rejects known MovieBox trap URLs and short/tiny placeholder files (< min_total_bytes).
- Never buffers whole MP4 files in RAM: clamps every upstream request to a fixed
  bounded chunk (default 4 MiB) and streams incrementally in 64 KiB chunks.
- Strictly validates upstream ``206`` / ``Content-Range`` metadata so inconsistent
  or Range-ignoring servers fail safely instead of corrupting responses.
- Verifies ISO-BMFF MP4 box header (``ftyp``, etc.) on zero-offset responses and
  rejects HTML/JSON/text error responses.
- Always closes upstream streams and releases concurrency slots on disconnect or
  cancellation.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from ..config import AnyFilmSettings
from ..exceptions import (
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProxyBlockedError,
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from ..proxy import (
    DnsResolver,
    PlaybackRef,
    PlaybackRefStore,
    _is_public_routable_ip,
    _sanitize_url_for_log,
    default_dns_resolver,
    validate_upstream_url,
)
from ..schemas import StreamsResponse
from .parser import is_placeholder_url

logger = logging.getLogger(__name__)

_PROVIDER_ID = "moviebox"
_MOVIEBOX_PROXY_PREFIX = "/integrations/anyfilm/proxy/moviebox"
_HEAD_INSPECT_BYTES = 1024
_STREAM_CHUNK_BYTES = 64 * 1024
_MP4_BOX_TYPES: frozenset[bytes] = frozenset(
    {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"styp"}
)
_RANGE_REQ_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+)$", re.IGNORECASE)
_DISALLOWED_MIME_PREFIXES: tuple[str, ...] = (
    "text/",
    "application/json",
    "application/xml",
    "image/",
)


@dataclass(frozen=True)
class PlannedByteRange:
    start: int | None
    end: int | None
    is_suffix: bool = False
    is_zero_offset: bool = False

    def to_header(self) -> str:
        if self.is_suffix and self.end is not None:
            return f"bytes=-{self.end}"
        assert self.start is not None
        if self.end is not None:
            return f"bytes={self.start}-{self.end}"
        return f"bytes={self.start}-"


def plan_bounded_range(range_header: str | None, *, chunk_bytes: int) -> PlannedByteRange | None:
    """Clamp any client Range request to a single bounded upstream Range chunk.

    Returns ``None`` when the Range header is syntactically invalid or unsatisfiable.
    """
    if not range_header or not range_header.strip():
        return PlannedByteRange(start=0, end=chunk_bytes - 1, is_zero_offset=True)

    match = _RANGE_REQ_RE.fullmatch(range_header.strip())
    if not match:
        return None

    raw_start, raw_end = match.group(1), match.group(2)
    if not raw_start and not raw_end:
        return None

    # Suffix range: bytes=-N
    if not raw_start and raw_end:
        suffix_len = int(raw_end)
        if suffix_len <= 0 or suffix_len > chunk_bytes:
            return None
        return PlannedByteRange(start=None, end=suffix_len, is_suffix=True, is_zero_offset=False)

    start = int(raw_start)
    if not raw_end:
        return PlannedByteRange(
            start=start,
            end=start + chunk_bytes - 1,
            is_zero_offset=(start == 0),
        )

    end = int(raw_end)
    if end < start:
        return None

    bounded_end = min(end, start + chunk_bytes - 1)
    return PlannedByteRange(
        start=start,
        end=bounded_end,
        is_zero_offset=(start == 0),
    )


def verify_mp4_head(head: bytes, *, upstream_content_type: str | None, is_zero_offset: bool) -> str:
    """Reject HTML/text/JSON error bodies and verify ISO-BMFF MP4 structure at byte 0."""
    raw_ct = (upstream_content_type or "").split(";", 1)[0].strip().lower()
    if any(raw_ct.startswith(prefix) for prefix in _DISALLOWED_MIME_PREFIXES):
        raise UpstreamError("Upstream MP4 response returned an unexpected content type.", provider_id=_PROVIDER_ID)

    # Catch disguised HTML/JSON error pages even when Content-Type is octet-stream/video/mp4.
    stripped_head = head.lstrip()[:16].lower()
    if stripped_head.startswith((b"<!doctype", b"<html", b"<?xml", b"{")):
        raise UpstreamError("Upstream MP4 response contained non-media markup.", provider_id=_PROVIDER_ID)

    if is_zero_offset:
        if len(head) < 12:
            raise UpstreamError("Upstream MP4 response was too short to validate.", provider_id=_PROVIDER_ID)
        box_type = head[4:8]
        if box_type not in _MP4_BOX_TYPES:
            raise UpstreamError("Upstream response did not start with a valid MP4 box header.", provider_id=_PROVIDER_ID)
        return "video/mp4"

    if raw_ct in ("", "application/octet-stream", "video/mp4"):
        return "video/mp4"
    raise UpstreamError("Upstream MP4 response returned an unsupported media type.", provider_id=_PROVIDER_ID)


def parse_and_validate_content_range(
    content_range: str | None,
    *,
    planned: PlannedByteRange,
    min_total_bytes: int,
    max_total_bytes: int,
    max_chunk_bytes: int,
) -> tuple[int, int, int]:
    """Validate upstream ``Content-Range`` against requested offset and resource bounds."""
    if not content_range:
        raise UpstreamError("Upstream MP4 response was missing Content-Range.", provider_id=_PROVIDER_ID)

    match = _CONTENT_RANGE_RE.fullmatch(content_range.strip())
    if not match:
        raise UpstreamError("Upstream MP4 response returned malformed Content-Range.", provider_id=_PROVIDER_ID)

    u_start = int(match.group(1))
    u_end = int(match.group(2))
    total = int(match.group(3))

    if u_end < u_start or u_end >= total or total <= 0:
        raise UpstreamError("Upstream MP4 response returned inconsistent Content-Range.", provider_id=_PROVIDER_ID)
    if total < min_total_bytes:
        raise UpstreamError("Upstream MP4 resource is smaller than the minimum playable size.", provider_id=_PROVIDER_ID)
    if total > max_total_bytes:
        raise UpstreamError("Upstream MP4 resource exceeds the maximum permitted size.", provider_id=_PROVIDER_ID)

    chunk_len = (u_end - u_start) + 1
    if chunk_len > max_chunk_bytes:
        raise UpstreamError("Upstream MP4 chunk exceeded the configured chunk limit.", provider_id=_PROVIDER_ID)
    if not planned.is_suffix and planned.start is not None and u_start != planned.start:
        raise UpstreamError("Upstream MP4 response offset did not match requested byte range.", provider_id=_PROVIDER_ID)

    return u_start, u_end, total


@dataclass
class ProxiedMp4Stream:
    """Opened bounded MP4 streaming response."""

    status_code: int
    content_type: str
    headers: dict[str, str]
    body_iterator: AsyncIterator[bytes]


class MovieBoxMp4Proxy:
    """Dedicated bounded Range-streaming MP4 proxy isolated from HLS segment limits."""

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
        self._semaphore = asyncio.Semaphore(settings.moviebox_mp4_max_concurrent_requests)

    @property
    def ref_store(self) -> PlaybackRefStore:
        return self._ref_store

    def _ensure_enabled(self) -> None:
        if not self._settings.integrations_enabled:
            raise IntegrationsDisabledError(
                "AnyFilm integrations are currently disabled.",
                provider_id=_PROVIDER_ID,
            )
        if not self._settings.is_provider_enabled(_PROVIDER_ID):
            raise ProviderDisabledError(
                "Provider 'moviebox' is disabled by configuration.",
                provider_id=_PROVIDER_ID,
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

    def _get_valid_ref(self, token: str) -> PlaybackRef:
        self._ensure_enabled()
        ref = self._ref_store.get(token)
        if ref is None or ref.provider_id != _PROVIDER_ID:
            raise ProxyBlockedError("Playback reference is invalid or expired.", provider_id=_PROVIDER_ID)
        if is_placeholder_url(ref.target_url):
            raise ProxyBlockedError("Placeholder MovieBox URL rejected.", provider_id=_PROVIDER_ID)
        return ref

    def mint_mp4_url(
        self,
        *,
        source_id: str,
        target_url: str,
        upstream_headers: dict[str, str],
    ) -> str:
        """Validate ``target_url`` and return an opaque relative MP4 proxy URL."""
        if is_placeholder_url(target_url):
            raise ProxyBlockedError("Placeholder MovieBox URL rejected.", provider_id=_PROVIDER_ID)
        allowed = self._settings.allowed_media_hosts_for(_PROVIDER_ID)
        validate_upstream_url(
            target_url,
            allowed_hosts=allowed,
            dns_resolver=self._dns_resolver,
        )
        ref = self._ref_store.mint(
            provider_id=_PROVIDER_ID,
            source_id=source_id,
            target_url=target_url,
            resource_kind="segment",
            upstream_headers=upstream_headers,
        )
        return f"{_MOVIEBOX_PROXY_PREFIX}/{ref.token}"

    def rewrite_streams_response(self, adapter, response: StreamsResponse) -> StreamsResponse:
        """Replace MovieBox upstream MP4 URLs with opaque ``/proxy/moviebox/{ref}`` routes."""
        allowed = self._settings.allowed_media_hosts_for(_PROVIDER_ID)
        if not allowed:
            return response.model_copy(update={"selected_source_id": None, "sources": []})

        rewritten = []
        for src in response.sources:
            if src.stream_type != "mp4":
                continue
            internal = adapter.get_internal_source(src.source_id)
            upstream_headers = internal.upstream_headers if internal else {}
            try:
                proxy_url = self.mint_mp4_url(
                    source_id=src.source_id,
                    target_url=src.stream_url,
                    upstream_headers=upstream_headers,
                )
            except ProxyBlockedError:
                logger.warning("Skipped unapproved/placeholder MovieBox URL during rewrite.")
                continue
            rewritten.append(
                src.model_copy(
                    update={
                        "stream_url": proxy_url,
                        "required_headers": {},
                        "requires_proxy": True,
                    }
                )
            )

        selected_id = response.selected_source_id
        if selected_id and all(s.source_id != selected_id for s in rewritten):
            selected_id = rewritten[0].source_id if rewritten else None
        return response.model_copy(
            update={
                "selected_source_id": selected_id,
                "sources": rewritten,
            }
        )

    def _verify_peer_ip(self, response: httpx.Response, validated_ips: frozenset[str], host: str) -> None:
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
            logger.warning("MovieBox proxy blocked mismatched/non-public peer IP for host=%s", host)
            raise ProxyBlockedError("Connection peer IP failed DNS-rebinding verification.", provider_id=_PROVIDER_ID)

    async def _open_validated_range(
        self,
        ref: PlaybackRef,
        *,
        range_header: str,
    ) -> tuple[httpx.Response, str]:
        client = self._ensure_client()
        allowed = self._settings.allowed_media_hosts_for(_PROVIDER_ID)
        initial_host, validated_ips = validate_upstream_url(
            ref.target_url,
            allowed_hosts=allowed,
            dns_resolver=self._dns_resolver,
        )
        current_url = ref.target_url
        current_host = initial_host
        headers = {**ref.upstream_headers, "Range": range_header}

        for hop in range(self._settings.proxy_max_redirects + 1):
            req = client.build_request("GET", current_url, headers=headers)
            try:
                response = await client.send(req, stream=True)
            except httpx.TimeoutException as exc:
                logger.warning("MovieBox proxy timeout: url=%s", _sanitize_url_for_log(current_url))
                raise UpstreamTimeoutError("MovieBox media server took too long to respond.", provider_id=_PROVIDER_ID) from exc
            except httpx.HTTPError as exc:
                logger.warning("MovieBox proxy network error: %s", type(exc).__name__)
                raise UpstreamError("Could not connect to MovieBox media server.", provider_id=_PROVIDER_ID) from exc

            try:
                self._verify_peer_ip(response, validated_ips, current_host)
            except ProxyBlockedError:
                await response.aclose()
                raise

            if response.status_code in (301, 302, 303, 307, 308):
                loc = response.headers.get("location")
                await response.aclose()
                if hop >= self._settings.proxy_max_redirects:
                    raise UpstreamError("MovieBox media exceeded maximum redirect hops.", provider_id=_PROVIDER_ID)
                if not loc:
                    raise UpstreamError("MovieBox media redirect missing Location header.", provider_id=_PROVIDER_ID)
                next_url = urljoin(current_url, loc)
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
                logger.warning("MovieBox media access denied: status=%s host=%s", status, current_host)
                raise UpstreamAccessError(f"MovieBox media rejected request (HTTP {status}).", provider_id=_PROVIDER_ID)

            if response.status_code == 416:
                return response, current_host

            if response.status_code != 206:
                status = response.status_code
                await response.aclose()
                # Fail safely if upstream ignores Range instead of buffering a whole GB file.
                logger.warning("MovieBox media rejected/ignored Range: status=%s host=%s", status, current_host)
                raise UpstreamError(
                    f"MovieBox media did not honor partial Range request (HTTP {status}).",
                    provider_id=_PROVIDER_ID,
                )

            return response, current_host

        raise UpstreamError("MovieBox media exceeded maximum redirect hops.", provider_id=_PROVIDER_ID)

    async def open_mp4_stream(
        self,
        token: str,
        *,
        range_header: str | None = None,
    ) -> ProxiedMp4Stream:
        ref = self._get_valid_ref(token)
        chunk_bytes = self._settings.moviebox_mp4_chunk_bytes
        planned = plan_bounded_range(range_header, chunk_bytes=chunk_bytes)
        if planned is None:
            async def _empty() -> AsyncIterator[bytes]:
                if False:
                    yield b""
            return ProxiedMp4Stream(
                status_code=416,
                content_type="application/octet-stream",
                headers={"Accept-Ranges": "bytes"},
                body_iterator=_empty(),
            )

        await self._semaphore.acquire()
        released = False

        def _release_once() -> None:
            nonlocal released
            if not released:
                released = True
                self._semaphore.release()

        try:
            response, _ = await self._open_validated_range(ref, range_header=planned.to_header())
        except Exception:
            _release_once()
            raise

        if response.status_code == 416:
            resp_headers = {"Accept-Ranges": "bytes"}
            if response.headers.get("content-range"):
                resp_headers["Content-Range"] = response.headers["content-range"]
            await response.aclose()
            _release_once()

            async def _empty_416() -> AsyncIterator[bytes]:
                if False:
                    yield b""
            return ProxiedMp4Stream(
                status_code=416,
                content_type="application/octet-stream",
                headers=resp_headers,
                body_iterator=_empty_416(),
            )

        try:
            u_start, u_end, total = parse_and_validate_content_range(
                response.headers.get("content-range"),
                planned=planned,
                min_total_bytes=self._settings.moviebox_mp4_min_total_bytes,
                max_total_bytes=self._settings.moviebox_mp4_max_total_bytes,
                max_chunk_bytes=chunk_bytes,
            )
            expected_len = (u_end - u_start) + 1
        except Exception:
            await response.aclose()
            _release_once()
            raise

        byte_iter = response.aiter_bytes(chunk_size=_STREAM_CHUNK_BYTES)
        head_chunks: list[bytes] = []
        head_len = 0
        try:
            while head_len < min(_HEAD_INSPECT_BYTES, expected_len):
                try:
                    chunk = await byte_iter.__anext__()
                except StopAsyncIteration:
                    break
                if not chunk:
                    continue
                head_chunks.append(chunk)
                head_len += len(chunk)
            head_bytes = b"".join(head_chunks)
            content_type = verify_mp4_head(
                head_bytes,
                upstream_content_type=response.headers.get("content-type"),
                is_zero_offset=(u_start == 0),
            )
        except Exception:
            await response.aclose()
            _release_once()
            raise

        resp_headers = {
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {u_start}-{u_end}/{total}",
            "Content-Length": str(expected_len),
            "Cache-Control": "no-store",
        }

        async def _stream_body() -> AsyncIterator[bytes]:
            sent = 0
            try:
                if head_bytes:
                    to_send = head_bytes[:expected_len]
                    sent += len(to_send)
                    yield to_send
                async for chunk in byte_iter:
                    if not chunk:
                        continue
                    remaining = expected_len - sent
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        yield chunk[:remaining]
                        sent += remaining
                        break
                    sent += len(chunk)
                    yield chunk
            finally:
                await response.aclose()
                _release_once()

        return ProxiedMp4Stream(
            status_code=206,
            content_type=content_type,
            headers=resp_headers,
            body_iterator=_stream_body(),
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
