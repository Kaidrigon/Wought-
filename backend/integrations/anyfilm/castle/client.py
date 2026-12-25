"""Async HTTPX client for Castle API requests with lazy key bootstrap.

Enforces explicit timeouts, bounded response sizes, manual same-allowlist
redirect validation, zero uncontrolled retries, and secret-free logging.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from ..exceptions import UpstreamAccessError, UpstreamError, UpstreamTimeoutError
from .config import (
    CASTLE_CHANNEL,
    CASTLE_CLIENT_TYPE,
    CASTLE_LANG,
    CASTLE_TV_CLIENT_TYPE,
    CastleConfig,
)
from .crypto import decrypt_payload, derive_aes_key
from .models import CastleSecurityKeys

logger = logging.getLogger(__name__)
_PROVIDER_ID = "castle"


class CastleClient:
    """Reusable async HTTPX client for Castle's AES-128-CBC JSON API."""

    def __init__(
        self,
        config: CastleConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._keys: CastleSecurityKeys | None = None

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
                headers=self._config.api_headers,
                transport=self._transport,
            )
        return self._client

    def _validate_api_url(self, url: str) -> None:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host not in self._config.allowed_api_hosts:
            raise UpstreamError("Castle API redirect target rejected.", provider_id=_PROVIDER_ID)

    async def _send_bounded(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        client = self._ensure_client()
        current_url = url
        current_params = params

        for _ in range(3):
            self._validate_api_url(current_url)
            try:
                req = client.build_request(
                    method,
                    current_url,
                    params=current_params,
                    json=json_body,
                )
                resp = await client.send(req, stream=True)
            except httpx.TimeoutException as exc:
                logger.warning("Castle API timeout: path=%s", urlparse(current_url).path)
                raise UpstreamTimeoutError(
                    "Castle took too long to respond.",
                    provider_id=_PROVIDER_ID,
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning("Castle API network error: %s", type(exc).__name__)
                raise UpstreamError(
                    "Could not connect to Castle API.",
                    provider_id=_PROVIDER_ID,
                ) from exc

            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                await resp.aclose()
                if not loc:
                    raise UpstreamError("Castle redirect missing Location header.", provider_id=_PROVIDER_ID)
                current_url = urljoin(current_url, loc)
                current_params = None
                continue

            chunks: list[bytes] = []
            total = 0
            try:
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > self._config.max_response_bytes:
                        raise UpstreamError("Castle API response exceeded size limit.", provider_id=_PROVIDER_ID)
                    chunks.append(chunk)
            finally:
                await resp.aclose()

            body = b"".join(chunks)
            # Strip content-encoding/content-length because aiter_bytes() already decoded the body.
            clean_headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower() not in ("content-encoding", "content-length")
            }
            full_resp = httpx.Response(
                status_code=resp.status_code,
                headers=clean_headers,
                content=body,
                request=req,
            )

            if full_resp.status_code in (401, 403):
                logger.warning("Castle API access denied: status=%s path=%s", full_resp.status_code, urlparse(current_url).path)
                raise UpstreamAccessError(
                    f"Castle rejected request (HTTP {full_resp.status_code}).",
                    provider_id=_PROVIDER_ID,
                )
            if full_resp.status_code >= 400:
                logger.warning("Castle API HTTP error: status=%s path=%s", full_resp.status_code, urlparse(current_url).path)
                raise UpstreamError(
                    f"Castle request failed (HTTP {full_resp.status_code}).",
                    provider_id=_PROVIDER_ID,
                )
            return full_resp

        raise UpstreamError("Castle API exceeded redirect limit.", provider_id=_PROVIDER_ID)

    async def ensure_keys(self, *, force_refresh: bool = False) -> CastleSecurityKeys:
        now = time.monotonic()
        if not force_refresh and self._keys is not None and self._keys.expires_at > now:
            return self._keys

        if not self._config.jni_suffix:
            raise UpstreamError(
                "Castle decryption suffix is not configured (set ANYFILM_CASTLE_JNI_SUFFIX).",
                provider_id=_PROVIDER_ID,
            )

        last_error: Exception | None = None

        for base_url in self._config.base_urls:
            try:
                resp_m = await self._send_bounded(
                    "GET",
                    f"{base_url}/v0.1/system/getSecurityKey/1",
                    params={
                        "channel": CASTLE_CHANNEL,
                        "clientType": CASTLE_CLIENT_TYPE,
                        "lang": CASTLE_LANG,
                    },
                )
                payload_m = resp_m.json()
                if not isinstance(payload_m, dict) or payload_m.get("code") != 200 or not payload_m.get("data"):
                    last_error = UpstreamError("Castle host did not return a mobile security key.", provider_id=_PROVIDER_ID)
                    continue

                mobile_key = derive_aes_key(str(payload_m["data"]), self._config.jni_suffix)

                tv_key: bytes | None = None
                if self._config.jni_suffix_tv:
                    try:
                        resp_t = await self._send_bounded(
                            "GET",
                            f"{base_url}/v0.1/system/getSecurityKey/6",
                            params={
                                "channel": CASTLE_CHANNEL,
                                "clientType": CASTLE_TV_CLIENT_TYPE,
                                "lang": CASTLE_LANG,
                            },
                        )
                        payload_t = resp_t.json()
                        if isinstance(payload_t, dict) and payload_t.get("code") == 200 and payload_t.get("data"):
                            tv_key = derive_aes_key(str(payload_t["data"]), self._config.jni_suffix_tv)
                    except (UpstreamError, ValueError):
                        tv_key = None

                self._keys = CastleSecurityKeys(
                    base_url=base_url,
                    mobile_key=mobile_key,
                    tv_key=tv_key,
                    expires_at=now + self._config.security_key_ttl_seconds,
                )
                return self._keys
            except (UpstreamError, ValueError) as exc:
                last_error = exc
                continue

        if isinstance(last_error, UpstreamError):
            raise last_error
        raise UpstreamError("Unable to initialize Castle security keys.", provider_id=_PROVIDER_ID)

    async def _get_decrypted(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        keys = await self.ensure_keys()
        merged_params = {**params, **self._config.common_params()}
        resp = await self._send_bounded("GET", f"{keys.base_url}/{path.lstrip('/')}", params=merged_params)
        return decrypt_payload(resp.text, keys.mobile_key, fallback_key=keys.tv_key)

    async def _post_decrypted(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        keys = await self.ensure_keys()
        resp = await self._send_bounded(
            "POST",
            f"{keys.base_url}/{path.lstrip('/')}",
            params=self._config.common_params(),
            json_body=body,
        )
        return decrypt_payload(resp.text, keys.mobile_key, fallback_key=keys.tv_key)

    async def get_home(self, *, page: int = 1, size: int = 30) -> dict[str, Any]:
        return await self._get_decrypted(
            "film-api/v0.1/category/home",
            {
                "locationId": "1001",
                "mode": "1",
                "page": str(max(1, page)),
                "size": str(max(1, min(size, 50))),
            },
        )

    async def search(self, query: str, *, page: int = 1, size: int = 30) -> dict[str, Any]:
        return await self._get_decrypted(
            "film-api/v1.1.0/movie/searchByKeyword",
            {
                "keyword": query.strip(),
                "mode": "1",
                "page": str(max(1, page)),
                "size": str(max(1, min(size, 50))),
            },
        )

    async def get_detail(self, movie_id: str) -> dict[str, Any]:
        return await self._get_decrypted(
            "film-api/v1.9.9/movie",
            {"movieId": movie_id},
        )

    async def get_video_info(
        self,
        *,
        movie_id: str,
        episode_id: str,
        resolution: str = "2",
        language_id: str | None = None,
    ) -> dict[str, Any]:
        if not self._config.apk_sign_key:
            raise UpstreamError(
                "Castle APK signing key is not configured (set ANYFILM_CASTLE_APK_SIGN_KEY).",
                provider_id=_PROVIDER_ID,
            )

        body: dict[str, Any] = {
            "mode": "1",
            "appMarket": "GuanWang",
            "clientType": CASTLE_CLIENT_TYPE,
            "woolUser": "false",
            "apkSignKey": self._config.apk_sign_key,
            "androidVersion": "13",
            "movieId": movie_id,
            "episodeId": episode_id,
            "isNewUser": "true",
            "resolution": resolution,
            "packageName": self._config.common_params()["packageName"],
        }
        if language_id:
            body["languageId"] = language_id

        return await self._post_decrypted("film-api/v2.0.1/movie/getVideo2", body)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
