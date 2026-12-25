"""MovieBox provider adapter implementing ``BaseProviderAdapter``.

Uses legitimate guest Mobile + TV BFF sessions ONLY — no VIP spoofing,
no IP spoofing, and no anti-piracy trap recovery.
"""

from __future__ import annotations

from collections import OrderedDict

import httpx

from ..adapters.base import BaseProviderAdapter
from ..config import AnyFilmSettings
from ..exceptions import UpstreamError
from ..health import ProviderHealthTracker
from ..schemas import (
    EpisodesResponse,
    MediaDetails,
    ProviderCapabilities,
    ProviderHealthStatus,
    SearchResponse,
    StreamsResponse,
)
from .client import MovieBoxClient
from .config import MovieBoxConfig
from .models import MovieBoxInternalSource
from .parser import parse_media_details, parse_media_item, parse_tv_bff_resources

MOVIEBOX_CAPABILITIES = ProviderCapabilities(
    movies=True,
    tv=True,
    anime=True,
    search=True,
    details=True,
    episodes=True,
    streams=True,
    multiple_servers=False,
    subtitles=False,
    multi_audio=False,
    skip_timestamps=False,
)


class MovieBoxAdapter(BaseProviderAdapter):
    """Isolated MovieBox provider adapter compatible with ``ProviderRegistry``."""

    provider_id = "moviebox"
    provider_name = "MovieBox"
    capabilities = MOVIEBOX_CAPABILITIES

    def __init__(
        self,
        *,
        config: MovieBoxConfig | None = None,
        client: MovieBoxClient | None = None,
        settings: AnyFilmSettings | None = None,
        health_tracker: ProviderHealthTracker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._config = config or MovieBoxConfig(
            request_timeout_seconds=(settings.request_timeout_seconds if settings else 15.0),
            connect_timeout_seconds=(settings.connect_timeout_seconds if settings else 8.0),
            sign_key=(settings.moviebox_sign_key if settings else ""),
            app_id=(settings.moviebox_app_id if settings else ""),
            cert_sha256=(settings.moviebox_cert_sha256 if settings else ""),
        )
        self._client = client or MovieBoxClient(self._config, transport=transport)
        self._health = health_tracker
        self._internal_sources: OrderedDict[str, MovieBoxInternalSource] = OrderedDict()

    def _clean_id(self, raw_id: str) -> str:
        cleaned = raw_id.strip().removeprefix("moviebox_")
        if not cleaned or not cleaned.isdigit():
            raise UpstreamError("Invalid MovieBox subject ID.", provider_id=self.provider_id)
        return cleaned

    def _store_internal_sources(self, sources: dict[str, MovieBoxInternalSource]) -> None:
        for sid, src in sources.items():
            self._internal_sources[sid] = src
            self._internal_sources.move_to_end(sid)
        while len(self._internal_sources) > self._config.cache_max_entries:
            self._internal_sources.popitem(last=False)

    def get_internal_source(self, source_id: str) -> MovieBoxInternalSource | None:
        return self._internal_sources.get(source_id)

    async def health_check(self) -> ProviderHealthStatus:
        await self._client.health_check_sessions()
        return ProviderHealthStatus(
            provider_id=self.provider_id,
            status="healthy",
            message="MovieBox TV BFF guest session initialized.",
        )

    async def search(self, query: str, *, page: int = 1) -> SearchResponse:
        payload = await self._client.search(query, page=page)
        data = payload.get("data") or {}
        raw_items = data.get("items") or data.get("list") or data.get("subjects") or []
        results = [
            parsed
            for raw in raw_items
            if isinstance(raw, dict) and (parsed := parse_media_item(raw)) is not None
        ]
        return SearchResponse(
            provider_id=self.provider_id,
            query=query.strip(),
            page=max(1, page),
            has_next_page=len(results) >= 24,
            results=results,
        )

    async def get_details(self, external_id: str) -> MediaDetails | None:
        subject_id = self._clean_id(external_id)
        detail = await self._client.get_detail(subject_id)
        detail_data = detail.get("data")
        if not isinstance(detail_data, dict):
            return None
        season_data: dict | None = None
        try:
            s_resp = await self._client.get_season_info(subject_id)
            if isinstance(s_resp.get("data"), dict):
                season_data = s_resp["data"]
        except UpstreamError:
            season_data = None
        return parse_media_details(detail_data, fallback_id=subject_id, season_data=season_data)

    async def get_episodes(
        self,
        external_id: str,
        *,
        season: int | None = None,
    ) -> EpisodesResponse:
        subject_id = self._clean_id(external_id)
        details = await self.get_details(subject_id)
        target_season = season or 1
        episodes = []
        if details is not None:
            for s in details.seasons:
                if s.season_number == target_season:
                    episodes = s.episodes
                    break
        return EpisodesResponse(
            provider_id=self.provider_id,
            external_id=subject_id,
            season_number=target_season,
            episodes=episodes,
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
        del language, server_id  # TV BFF resources[] do not take language or server IDs.
        subject_id = self._clean_id(external_id)
        se = season if season is not None else 0
        ep = episode if episode is not None else 0

        play_resp = await self._client.get_tv_play_info(subject_id, season=se, episode=ep)
        play_data = play_resp.get("data") if isinstance(play_resp.get("data"), dict) else {}
        sources, internals = parse_tv_bff_resources(play_data)
        self._store_internal_sources(internals)

        selected_id = sources[0].source_id if sources else None
        return StreamsResponse(
            provider_id=self.provider_id,
            external_id=subject_id,
            season_number=se,
            episode_number=ep,
            selected_source_id=selected_id,
            sources=sources,
            subtitles=[],
        )

    async def close(self) -> None:
        await self._client.close()


def build_moviebox_factory(
    *,
    settings: AnyFilmSettings,
    health_tracker: ProviderHealthTracker,
):
    """Return a lazy factory for ``ProviderRegistry`` (no network calls until invoked)."""

    def _factory() -> MovieBoxAdapter:
        return MovieBoxAdapter(settings=settings, health_tracker=health_tracker)

    return _factory
