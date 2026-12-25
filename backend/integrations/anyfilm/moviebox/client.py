"""Async HTTPX client for MovieBox Mobile + TV BFF APIs.

- Uses legitimate guest ``visitor-login`` sessions (separate for Mobile & TV BFF).
- NO ``isVip=true``, NO ``vipLevel=1``, NO IP spoofing, NO trap-bypass endpoints.
- Enforces strict API host allowlisting, manual redirect checks, 4 MiB body cap,
  gzip header stripping after ``aiter_bytes()``, and secret-free logging.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from ..exceptions import UpstreamAccessError, UpstreamError, UpstreamTimeoutError
from .config import MovieBoxConfig
from .models import MovieBoxSession
from .signer import build_signed_headers, is_jwt_expired

logger = logging.getLogger(__name__)
_PROVIDER_ID = "moviebox"
_MAX_FAILOVER_HOSTS = 3
_MAX_RETRY_AFTER_SECONDS = 2.0
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class _MovieBoxHttpError(UpstreamError):
    """Internal error carrying HTTP status so client logic distinguishes 401/403/404/429/5xx."""

    def __init__(self, message: str, *, status_code: int, retry_after: float | None = None) -> None:
        super().__init__(message, provider_id=_PROVIDER_ID)
        self.status_code = status_code
        self.retry_after = retry_after


class _MovieBoxAccessError(UpstreamAccessError):
    """Internal access error retaining exact upstream status (401 vs 403)."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message, provider_id=_PROVIDER_ID)
        self.status_code = status_code


class _MovieBoxNetworkError(UpstreamError):
    """Internal retryable connection/transport error (distinct from config/security errors)."""


def _parse_retry_after(raw_value: str | None) -> float | None:
    if not raw_value:
        return None
    stripped = raw_value.strip()
    try:
        delay = float(stripped)
    except ValueError:
        return None
    if delay <= 0:
        return None
    return min(delay, _MAX_RETRY_AFTER_SECONDS)


class MovieBoxClient:
    """Reusable async HTTPX client for MovieBox catalog & TV BFF playback."""

    def __init__(
        self,
        config: MovieBoxConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._mobile_session: MovieBoxSession | None = None
        self._tv_session: MovieBoxSession | None = None
        self._active_mobile_idx: int = 0
        self._active_tv_idx: int = 0
        self._device_id: str = uuid.uuid4().hex

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                connect=self._config.connect_timeout_seconds,
                read=self._config.request_timeout_seconds,
                write=self._config.request_timeout_seconds,
                pool=self._config.connect_timeout_seconds,
            )
            self._client = httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            )
        return self._client

    def _validate_api_url(self, url: str) -> None:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host not in self._config.allowed_api_hosts:
            raise UpstreamError("MovieBox API redirect target rejected.", provider_id=_PROVIDER_ID)

    async def _send_bounded(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str],
        body: str,
        token: str | None,
    ) -> httpx.Response:
        client = self._ensure_client()
        current_url = url
        current_params = params

        for _ in range(3):
            self._validate_api_url(current_url)
            headers = build_signed_headers(
                self._config,
                method=method,
                url=current_url,
                params=current_params,
                body=body,
                device_id=self._device_id,
                token=token,
            )
            req = client.build_request(
                method,
                current_url,
                params=current_params,
                content=body if body else None,
                headers=headers,
            )
            try:
                resp = await client.send(req, stream=True)
            except httpx.TimeoutException as exc:
                logger.warning("MovieBox API timeout: path=%s", urlparse(current_url).path)
                raise UpstreamTimeoutError("MovieBox took too long to respond.", provider_id=_PROVIDER_ID) from exc
            except httpx.HTTPError as exc:
                logger.warning("MovieBox API network error: %s", type(exc).__name__)
                raise _MovieBoxNetworkError("Could not connect to MovieBox API.", provider_id=_PROVIDER_ID) from exc

            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                await resp.aclose()
                if not loc:
                    raise UpstreamError("MovieBox redirect missing Location header.", provider_id=_PROVIDER_ID)
                current_url = urljoin(current_url, loc)
                current_params = {}
                continue

            chunks: list[bytes] = []
            total = 0
            try:
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > self._config.max_response_bytes:
                        raise UpstreamError("MovieBox API response exceeded size limit.", provider_id=_PROVIDER_ID)
                    chunks.append(chunk)
            finally:
                await resp.aclose()

            clean_headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower() not in ("content-encoding", "content-length")
            }
            full_resp = httpx.Response(
                status_code=resp.status_code,
                headers=clean_headers,
                content=b"".join(chunks),
                request=req,
            )
            if full_resp.status_code in (401, 403):
                logger.warning("MovieBox API access denied: status=%s path=%s", full_resp.status_code, urlparse(current_url).path)
                raise _MovieBoxAccessError(
                    f"MovieBox rejected request (HTTP {full_resp.status_code}).",
                    status_code=full_resp.status_code,
                )
            if full_resp.status_code >= 400:
                logger.warning("MovieBox API HTTP error: status=%s path=%s", full_resp.status_code, urlparse(current_url).path)
                raise _MovieBoxHttpError(
                    f"MovieBox request failed (HTTP {full_resp.status_code}).",
                    status_code=full_resp.status_code,
                    retry_after=_parse_retry_after(full_resp.headers.get("retry-after")),
                )
            return full_resp

        raise UpstreamError("MovieBox API exceeded redirect limit.", provider_id=_PROVIDER_ID)

    def _capture_x_user_token(self, resp: httpx.Response, *, is_tv: bool, base_url: str) -> None:
        """Safely capture a refreshed guest token from ``x-user`` without logging secrets."""
        raw = resp.headers.get("x-user")
        if not raw:
            return
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(parsed, dict):
            return
        token = str(parsed.get("token") or "").strip()
        if not token or is_jwt_expired(token):
            return
        session = MovieBoxSession(
            token=token,
            device_id=self._device_id,
            base_url=base_url,
            expires_at=time.monotonic() + self._config.token_ttl_seconds,
        )
        if is_tv:
            self._tv_session = session
        else:
            self._mobile_session = session

    def _iter_ordered_hosts(self, *, is_tv: bool, preferred_base: str | None = None) -> list[tuple[int, str]]:
        hosts = self._config.tv_hosts if is_tv else self._config.mobile_hosts
        if not hosts:
            return []
        start_idx = self._active_tv_idx if is_tv else self._active_mobile_idx
        if preferred_base and preferred_base in hosts:
            start_idx = hosts.index(preferred_base)
        ordered = [((start_idx + offset) % len(hosts), hosts[(start_idx + offset) % len(hosts)]) for offset in range(len(hosts))]
        return ordered[: min(len(ordered), _MAX_FAILOVER_HOSTS)]

    def _record_active_host(self, *, is_tv: bool, idx: int) -> None:
        if is_tv:
            self._active_tv_idx = idx
        else:
            self._active_mobile_idx = idx

    async def _bootstrap_session(self, *, is_tv: bool, force_refresh: bool = False) -> MovieBoxSession:
        cached = self._tv_session if is_tv else self._mobile_session
        now = time.monotonic()
        if not force_refresh and cached is not None and cached.expires_at > now and not is_jwt_expired(cached.token):
            return cached

        hosts = self._config.tv_hosts if is_tv else self._config.mobile_hosts
        login_path = "/wefeed-tv-bff/user/visitor-login" if is_tv else "/wefeed-mobile-bff/user-api/visitor-login"
        body = json.dumps({"device_id": self._device_id, "deviceId": self._device_id})
        start_idx = self._active_tv_idx if is_tv else self._active_mobile_idx
        last_error: Exception | None = None

        for offset in range(len(hosts)):
            idx = (start_idx + offset) % len(hosts)
            base_url = hosts[idx]
            host = urlparse(base_url).hostname or ""
            try:
                resp = await self._send_bounded(
                    "POST",
                    f"{base_url}{login_path}",
                    params={"host": host},
                    body=body,
                    token=None,
                )
                payload = resp.json()
                token = str((payload.get("data") or {}).get("token") or "").strip()
                if payload.get("code") in (0, 200) and token:
                    self._record_active_host(is_tv=is_tv, idx=idx)
                    session = MovieBoxSession(
                        token=token,
                        device_id=self._device_id,
                        base_url=base_url,
                        expires_at=now + self._config.token_ttl_seconds,
                    )
                    if is_tv:
                        self._tv_session = session
                    else:
                        self._mobile_session = session
                    return session
                last_error = UpstreamError("MovieBox did not return a visitor session token.", provider_id=_PROVIDER_ID)
            except _MovieBoxAccessError as exc:
                if exc.status_code == 403:
                    raise
                last_error = exc
            except (UpstreamError, ValueError) as exc:
                last_error = exc
                continue

        if isinstance(last_error, UpstreamError):
            raise last_error
        raise UpstreamError("Unable to initialize MovieBox guest session.", provider_id=_PROVIDER_ID)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        is_tv: bool = False,
        params: dict[str, str] | None = None,
        body: str = "",
        _retried_auth: bool = False,
    ) -> dict[str, Any]:
        session = await self._bootstrap_session(is_tv=is_tv)
        ordered_hosts = self._iter_ordered_hosts(is_tv=is_tv, preferred_base=session.base_url)
        last_error: Exception | None = None

        for attempt, (idx, base_url) in enumerate(ordered_hosts):
            host = urlparse(base_url).hostname or ""
            merged_params = {"host": host, **(params or {})}
            try:
                resp = await self._send_bounded(
                    method,
                    f"{base_url}{path}",
                    params=merged_params,
                    body=body,
                    token=session.token,
                )
            except _MovieBoxAccessError as exc:
                # Refresh guest session at most once on HTTP 401; never retry HTTP 403.
                if exc.status_code == 401 and not _retried_auth:
                    await self._bootstrap_session(is_tv=is_tv, force_refresh=True)
                    return await self._request_json(
                        method,
                        path,
                        is_tv=is_tv,
                        params=params,
                        body=body,
                        _retried_auth=True,
                    )
                raise
            except _MovieBoxHttpError as exc:
                last_error = exc
                if exc.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < len(ordered_hosts):
                    if exc.status_code == 429:
                        delay = exc.retry_after if exc.retry_after is not None else 0.25
                        await asyncio.sleep(delay)
                    continue
                raise
            except (UpstreamTimeoutError, _MovieBoxNetworkError) as exc:
                last_error = exc
                if attempt + 1 < len(ordered_hosts):
                    continue
                raise

            self._record_active_host(is_tv=is_tv, idx=idx)
            self._capture_x_user_token(resp, is_tv=is_tv, base_url=base_url)

            try:
                payload = resp.json()
            except ValueError as exc:
                raise UpstreamError("MovieBox returned malformed JSON.", provider_id=_PROVIDER_ID) from exc
            if not isinstance(payload, dict):
                raise UpstreamError("Unexpected MovieBox response shape.", provider_id=_PROVIDER_ID)
            if payload.get("code") not in (None, 0, 200):
                raise UpstreamError(str(payload.get("message") or "MovieBox request failed."), provider_id=_PROVIDER_ID)
            return payload

        if isinstance(last_error, UpstreamError):
            raise last_error
        raise UpstreamError("Unable to reach MovieBox API.", provider_id=_PROVIDER_ID)

    async def health_check_sessions(self) -> MovieBoxSession:
        return await self._bootstrap_session(is_tv=True, force_refresh=True)

    @staticmethod
    def _has_search_items(payload: dict[str, Any]) -> bool:
        data = payload.get("data")
        if not isinstance(data, dict):
            return False
        raw = data.get("items") or data.get("list") or data.get("subjects")
        return isinstance(raw, list) and len(raw) > 0

    async def search(self, query: str, *, page: int = 1, page_size: int = 24) -> dict[str, Any]:
        safe_page = max(1, page)
        safe_size = max(1, min(page_size, 30))
        body = json.dumps({"keyword": query.strip(), "page": safe_page, "pageSize": safe_size})
        primary: dict[str, Any] | None = None
        try:
            primary = await self._request_json("POST", "/wefeed-mobile-bff/subject-api/search", body=body)
            if self._has_search_items(primary):
                return primary
        except _MovieBoxAccessError:
            raise
        except UpstreamError as exc:
            if isinstance(exc, _MovieBoxHttpError) and exc.status_code != 404:
                raise

        # Bounded fallback to /search/v2 only when primary returned 404 or empty items.
        try:
            fallback = await self._request_json("POST", "/wefeed-mobile-bff/subject-api/search/v2", body=body)
            if self._has_search_items(fallback) or primary is None:
                return fallback
        except _MovieBoxAccessError:
            raise
        except UpstreamError:
            if primary is not None:
                return primary
            raise

        return primary

    async def get_detail(self, subject_id: str) -> dict[str, Any]:
        return await self._request_json("GET", "/wefeed-mobile-bff/subject-api/get", params={"subjectId": subject_id})

    async def get_season_info(self, subject_id: str) -> dict[str, Any]:
        return await self._request_json(
            "GET",
            "/wefeed-mobile-bff/subject-api/season-info/v2",
            params={"subjectId": subject_id},
        )

    async def get_tv_play_info(self, subject_id: str, *, season: int = 0, episode: int = 0) -> dict[str, Any]:
        # Standard TV BFF call — NO isVip, NO vipLevel, NO IP spoofing.
        return await self._request_json(
            "GET",
            "/wefeed-tv-bff/subject/play-info/v2",
            is_tv=True,
            params={
                "subjectId": subject_id,
                "se": str(max(0, season)),
                "ep": str(max(0, episode)),
            },
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
