"""Abstract provider adapter interface with explicit capability declarations.

Providers only override operations they actually support. Every unimplemented
operation raises ``UnsupportedOperationError`` so callers get a deterministic,
standardized error response (HTTP 501).
"""

from __future__ import annotations

from abc import ABC

from ..exceptions import UnsupportedOperationError
from ..schemas import (
    EpisodesResponse,
    MediaDetails,
    ProviderCapabilities,
    ProviderHealthStatus,
    SearchResponse,
    StreamsResponse,
)


class BaseProviderAdapter(ABC):
    """Contract for an isolated AnyFilm provider implementation."""

    provider_id: str
    provider_name: str
    capabilities: ProviderCapabilities = ProviderCapabilities()

    async def health_check(self) -> ProviderHealthStatus:
        raise UnsupportedOperationError(
            f"Provider '{self.provider_id}' does not implement health checks.",
            provider_id=self.provider_id,
        )

    async def search(
        self,
        query: str,
        *,
        page: int = 1,
    ) -> SearchResponse:
        raise UnsupportedOperationError(
            f"Provider '{self.provider_id}' does not support search.",
            provider_id=self.provider_id,
        )

    async def get_details(
        self,
        external_id: str,
    ) -> MediaDetails | None:
        raise UnsupportedOperationError(
            f"Provider '{self.provider_id}' does not support media details.",
            provider_id=self.provider_id,
        )

    async def get_episodes(
        self,
        external_id: str,
        *,
        season: int | None = None,
    ) -> EpisodesResponse:
        raise UnsupportedOperationError(
            f"Provider '{self.provider_id}' does not support episode listings.",
            provider_id=self.provider_id,
        )

    async def get_streams(
        self,
        external_id: str,
        *,
        season: int | None = None,
        episode: int | None = None,
        language: str | None = None,
        server_id: str | None = None,
    ) -> StreamsResponse:
        raise UnsupportedOperationError(
            f"Provider '{self.provider_id}' does not support stream resolution.",
            provider_id=self.provider_id,
        )

    async def close(self) -> None:
        """Release resources held by the adapter (optional override)."""
        return None
