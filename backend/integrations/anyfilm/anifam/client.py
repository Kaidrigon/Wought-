"""Async HTTPX client for AniFam's public JSON API.

No network calls happen at import or construction time; the underlying
``httpx.AsyncClient`` is created lazily and reused across requests.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import ValidationError

from ..exceptions import (
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from .config import ANIFAM_API_PREFIX, AniFamConfig
from .models import (
    AniFamAnimeDetail,
    AniFamBrowseResponse,
    AniFamEpisodesResponse,
    AniFamGenre,
    AniFamPlayResponse,
    AniFamPlaySource,
)

logger = logging.getLogger(__name__)

_PROVIDER_ID = "anifam"
_MAX_REDIRECTS = 3


class AniFamClient:
    """Isolated, bounded async HTTP client for ``https://anifam.net/api/v1/app/*``."""

    def __init__(
        self,
        config: AniFamConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config or AniFamConfig()
        self._transport = transport
        self._client = client
        self._owns_client = client is None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                connect=self._config.connect_timeout_seconds,
                read=self._config.request_timeout_seconds,
                write=self._config.request_timeout_seconds,
                pool=self._config.connect_timeout_seconds,
            )
            self._client = httpx.AsyncClient(
                base_url=self._config.base_url.rstrip("/"),
                headers=dict(self._config.api_headers),
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            )
        return self._client

    def _validate_target_host(self, url: str) -> None:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host not in self._config.allowed_api_hosts:
            raise UpstreamError(
                "AniFam API redirect targeted an unapproved host or scheme.",
                provider_id=_PROVIDER_ID,
            )

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any | None:
        client = self._ensure_client()
        current_method = method.upper()
        current_url = urljoin(self._config.base_url.rstrip("/") + "/", path.lstrip("/"))
        current_params = params
        current_json = json_body

        for hop in range(_MAX_REDIRECTS + 1):
            try:
                async with client.stream(
                    current_method,
                    current_url,
                    params=current_params,
                    json=current_json,
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        if hop >= _MAX_REDIRECTS:
                            raise UpstreamError(
                                "AniFam exceeded maximum redirect hops.",
                                provider_id=_PROVIDER_ID,
                            )
                        location = response.headers.get("location")
                        if not location:
                            raise UpstreamError(
                                "AniFam returned a redirect without a Location header.",
                                provider_id=_PROVIDER_ID,
                            )
                        next_url = urljoin(str(response.url), location)
                        self._validate_target_host(next_url)
                        current_url = next_url
                        current_params = None
                        if response.status_code == 303:
                            current_method = "GET"
                            current_json = None
                        continue

                    if allow_404 and response.status_code == 404:
                        return None

                    if response.status_code in (401, 403):
                        logger.warning(
                            "AniFam access denied: status=%s path=%s",
                            response.status_code,
                            path,
                        )
                        raise UpstreamAccessError(
                            f"AniFam rejected the request (HTTP {response.status_code}).",
                            provider_id=_PROVIDER_ID,
                        )

                    if response.status_code >= 400:
                        logger.warning(
                            "AniFam upstream HTTP error: status=%s path=%s",
                            response.status_code,
                            path,
                        )
                        raise UpstreamError(
                            f"AniFam request failed (HTTP {response.status_code}).",
                            provider_id=_PROVIDER_ID,
                        )

                    # Enforce strict response-size cap while streaming.
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > self._config.max_response_bytes:
                            raise UpstreamError(
                                "AniFam response exceeded the maximum allowed size.",
                                provider_id=_PROVIDER_ID,
                            )
                        chunks.append(chunk)
                    raw_bytes = b"".join(chunks)
                    break
            except (UpstreamAccessError, UpstreamError):
                raise
            except httpx.TimeoutException as exc:
                logger.warning("AniFam timeout on path=%s: %s", path, type(exc).__name__)
                raise UpstreamTimeoutError(
                    "AniFam took too long to respond.",
                    provider_id=_PROVIDER_ID,
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning("AniFam network error on path=%s: %s", path, type(exc).__name__)
                raise UpstreamError(
                    "Could not connect to AniFam.",
                    provider_id=_PROVIDER_ID,
                ) from exc

        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning("AniFam malformed JSON on path=%s", path)
            raise UpstreamError(
                "AniFam returned malformed JSON.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def get_genres(self) -> list[AniFamGenre]:
        data = await self._request_json("GET", f"{ANIFAM_API_PREFIX}/genres")
        if not isinstance(data, list):
            raise UpstreamError(
                "AniFam genres response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return [AniFamGenre.model_validate(item) for item in data if isinstance(item, dict)]
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam genres payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def search(self, query: str, *, page: int = 1) -> AniFamBrowseResponse:
        data = await self._request_json(
            "GET",
            f"{ANIFAM_API_PREFIX}/search",
            params={"q": query.strip(), "page": max(1, page)},
        )
        if not isinstance(data, dict):
            raise UpstreamError(
                "AniFam search response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return AniFamBrowseResponse.model_validate(data)
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam search payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def get_anime_detail(self, anime_id: int) -> AniFamAnimeDetail | None:
        data = await self._request_json(
            "GET",
            f"{ANIFAM_API_PREFIX}/anime/{anime_id}",
            allow_404=True,
        )
        if data is None:
            return None
        if not isinstance(data, dict):
            raise UpstreamError(
                "AniFam detail response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return AniFamAnimeDetail.model_validate(data)
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam detail payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def get_episodes(self, anime_id: int) -> AniFamEpisodesResponse:
        data = await self._request_json(
            "GET",
            f"{ANIFAM_API_PREFIX}/anime/{anime_id}/episodes",
        )
        if not isinstance(data, dict):
            raise UpstreamError(
                "AniFam episodes response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return AniFamEpisodesResponse.model_validate(data)
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam episodes payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def play_episode(
        self,
        episode_id: int,
        *,
        track: str = "sub",
    ) -> AniFamPlayResponse:
        data = await self._request_json(
            "POST",
            f"{ANIFAM_API_PREFIX}/episodes/{episode_id}/play",
            json_body={"track": track},
        )
        if not isinstance(data, dict):
            raise UpstreamError(
                "AniFam play response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return AniFamPlayResponse.model_validate(data)
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam play payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def resolve_source(
        self,
        episode_id: int,
        *,
        server_id: int,
        track: str = "sub",
    ) -> AniFamPlaySource:
        data = await self._request_json(
            "POST",
            f"{ANIFAM_API_PREFIX}/episodes/{episode_id}/resolve",
            json_body={"server_id": server_id, "track": track},
        )
        if not isinstance(data, dict):
            raise UpstreamError(
                "AniFam resolve response had an unexpected format.",
                provider_id=_PROVIDER_ID,
            )
        try:
            return AniFamPlaySource.model_validate(data)
        except ValidationError as exc:
            raise UpstreamError(
                "AniFam resolve payload failed validation.",
                provider_id=_PROVIDER_ID,
            ) from exc

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None
