"""Async HTTP client for communicating with a self-hosted Anivexa-API server."""

from __future__ import annotations

import json
from typing import Any

import httpx

from .config import AnivexaSettings
from .exceptions import (
    AnivexaAuthenticationError,
    AnivexaMalformedResponseError,
    AnivexaNotFoundError,
    AnivexaUpstreamError,
    AnivexaUpstreamTimeoutError,
)


class AnivexaClient:
    """Bounded async JSON client targeting ``settings.base_url`` exclusively."""

    def __init__(
        self,
        settings: AnivexaSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._timeout = httpx.Timeout(
            connect=settings.connect_timeout_seconds,
            read=settings.request_timeout_seconds,
            write=settings.request_timeout_seconds,
            pool=settings.connect_timeout_seconds,
        )

    def _build_headers(self, *, include_auth: bool = True) -> dict[str, str]:
        """Build standard upstream request headers without leaking credentials."""
        headers = {
            "Accept": "application/json",
            "User-Agent": "WoughtPlus-AnivexaIntegration/1.0",
        }
        if include_auth:
            token = self._settings.service_token.strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
        return headers

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._settings.base_url,
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
            headers=self._build_headers(include_auth=True),
        )

    async def probe_health(self) -> tuple[bool, str | None]:
        """Probe the public ``GET /health`` endpoint and validate ``{"status": "ok"}``.

        Returns ``(reachable, optional_name)``. Never sends the service token to
        the public health route.
        """
        probe_timeout = httpx.Timeout(
            connect=min(self._settings.connect_timeout_seconds, 4.0),
            read=min(self._settings.request_timeout_seconds, 5.0),
            write=4.0,
            pool=4.0,
        )
        try:
            async with httpx.AsyncClient(
                base_url=self._settings.base_url,
                timeout=probe_timeout,
                follow_redirects=False,
                transport=self._transport,
                headers=self._build_headers(include_auth=False),
            ) as client:
                response = await client.get("/health")
        except httpx.HTTPError:
            return False, None

        if response.status_code != 200:
            return False, None

        try:
            data = response.json()
        except ValueError:
            return False, None

        if isinstance(data, dict) and data.get("status") == "ok":
            return True, "Anivexa API"
        return False, None

    async def probe_root(self) -> tuple[bool, str | None]:
        """Backward-compatible alias for ``probe_health``."""
        return await self.probe_health()

    async def get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        provider: str | None = None,
    ) -> dict[str, Any]:
        """Fetch a bounded JSON object from the upstream Anivexa server."""
        if not path.startswith("/"):
            path = f"/{path}"

        try:
            async with self._build_client() as client:
                async with client.stream("GET", path, params=params) as response:
                    status = response.status_code
                    raw = await self._read_bounded(response, provider=provider)
        except httpx.TimeoutException as exc:
            raise AnivexaUpstreamTimeoutError(
                "Anivexa upstream request timed out.",
                provider=provider,
            ) from exc
        except httpx.HTTPError as exc:
            raise AnivexaUpstreamError(
                "Could not reach the Anivexa upstream service.",
                provider=provider,
            ) from exc

        if status == 401:
            raise AnivexaAuthenticationError(
                "Anivexa upstream authentication failed; verify ANIVEXA_SERVICE_TOKEN.",
                provider=provider,
            )

        if status == 404:
            detail = self._extract_error_message(raw) or "Requested resource was not found."
            raise AnivexaNotFoundError(detail, provider=provider)

        if status >= 400:
            detail = self._extract_error_message(raw) or f"Anivexa upstream returned HTTP {status}."
            raise AnivexaUpstreamError(detail, provider=provider)

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AnivexaMalformedResponseError(
                "Anivexa upstream returned invalid JSON.",
                provider=provider,
            ) from exc

        if not isinstance(payload, dict):
            raise AnivexaMalformedResponseError(
                "Anivexa upstream returned an unexpected JSON shape.",
                provider=provider,
            )

        return payload

    async def _read_bounded(
        self,
        response: httpx.Response,
        *,
        provider: str | None = None,
    ) -> bytes:
        max_bytes = self._settings.max_response_bytes
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise AnivexaMalformedResponseError(
                    "Anivexa upstream response exceeded size limit.",
                    provider=provider,
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _extract_error_message(raw: bytes) -> str | None:
        if not raw:
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            msg = data["error"].strip()
            return msg[:240] if msg else None
        return None
