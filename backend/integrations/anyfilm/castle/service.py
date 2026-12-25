"""Castle provider adapter implementing ``BaseProviderAdapter``."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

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
from .client import CastleClient
from .config import CastleConfig
from .models import CastleInternalSource
from .parser import parse_episode_item, parse_media_details, parse_media_item
from .resolver import CastleResolver

CASTLE_CAPABILITIES = ProviderCapabilities(
    movies=True,
    tv=True,
    anime=True,
    search=True,
    details=True,
    episodes=True,
    streams=True,
    multiple_servers=False,
    subtitles=True,
    multi_audio=True,
    skip_timestamps=False,
)


class CastleAdapter(BaseProviderAdapter):
    """Isolated Castle provider adapter compatible with ``ProviderRegistry``."""

    provider_id = "castle"
    provider_name = "Castle"
    capabilities = CASTLE_CAPABILITIES

    def __init__(
        self,
        *,
        config: CastleConfig | None = None,
        client: CastleClient | None = None,
        settings: AnyFilmSettings | None = None,
        health_tracker: ProviderHealthTracker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._config = config or CastleConfig(
            request_timeout_seconds=(settings.request_timeout_seconds if settings else 15.0),
            connect_timeout_seconds=(settings.connect_timeout_seconds if settings else 8.0),
            jni_suffix=(settings.castle_jni_suffix if settings else ""),
            jni_suffix_tv=(settings.castle_jni_suffix_tv if settings else ""),
            apk_sign_key=(settings.castle_apk_sign_key if settings else ""),
        )
        self._client = client or CastleClient(self._config, transport=transport)
        self._resolver = CastleResolver(self._client)
        self._health = health_tracker
        self._internal_sources: OrderedDict[str, CastleInternalSource] = OrderedDict()

    def _clean_id(self, raw_id: str) -> str:
        cleaned = raw_id.strip().removeprefix("castle_")
        if not cleaned or not cleaned.isdigit():
            raise UpstreamError("Invalid Castle media ID.", provider_id=self.provider_id)
        return cleaned

    def _store_internal_sources(self, sources: dict[str, CastleInternalSource]) -> None:
        for sid, src in sources.items():
            self._internal_sources[sid] = src
            self._internal_sources.move_to_end(sid)
        while len(self._internal_sources) > self._config.cache_max_entries:
            self._internal_sources.popitem(last=False)

    def get_internal_source(self, source_id: str) -> CastleInternalSource | None:
        """Server-side lookup used by ``AnyFilmProxyService`` (never exposed publicly)."""
        return self._internal_sources.get(source_id)

    async def health_check(self) -> ProviderHealthStatus:
        keys = await self._client.ensure_keys(force_refresh=True)
        return ProviderHealthStatus(
            provider_id=self.provider_id,
            status="healthy",
            message=f"Castle reachable (tv_key={'yes' if keys.tv_key else 'no'}).",
        )

    async def get_home(self, *, page: int = 1) -> list[dict[str, Any]]:
        payload = await self._client.get_home(page=page)
        rows = (payload.get("data") or {}).get("rows") or []
        sections: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            items = []
            for raw in row.get("contents") or []:
                if isinstance(raw, dict):
                    parsed = parse_media_item(raw)
                    if parsed is not None:
                        items.append(parsed.model_dump())
            if items:
                sections.append(
                    {
                        "name": str(row.get("name") or "Featured").strip(),
                        "items": items,
                    }
                )
        return sections

    async def search(self, query: str, *, page: int = 1) -> SearchResponse:
        payload = await self._client.search(query, page=page)
        rows = (payload.get("data") or {}).get("rows") or []
        results = [
            parsed
            for raw in rows
            if isinstance(raw, dict) and (parsed := parse_media_item(raw)) is not None
        ]
        return SearchResponse(
            provider_id=self.provider_id,
            query=query.strip(),
            page=max(1, page),
            has_next_page=len(results) >= 30,
            results=results,
        )

    async def get_details(self, external_id: str) -> MediaDetails | None:
        movie_id = self._clean_id(external_id)
        payload = await self._client.get_detail(movie_id)
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        return parse_media_details(data, fallback_id=movie_id)

    async def get_episodes(
        self,
        external_id: str,
        *,
        season: int | None = None,
    ) -> EpisodesResponse:
        movie_id = self._clean_id(external_id)
        target_season = season or 1
        payload = await self._client.get_detail(movie_id)
        data = payload.get("data")
        if not isinstance(data, dict):
            return EpisodesResponse(
                provider_id=self.provider_id,
                external_id=movie_id,
                season_number=target_season,
                episodes=[],
            )

        target_id = movie_id
        for idx, s_obj in enumerate(data.get("seasons") or []):
            if not isinstance(s_obj, dict):
                continue
            try:
                num = int(s_obj.get("number") or (idx + 1))
            except (TypeError, ValueError):
                num = idx + 1
            if num == target_season:
                target_id = str(s_obj.get("movieId") or movie_id).strip()
                break

        target_data = data
        if target_id != movie_id:
            s_payload = await self._client.get_detail(target_id)
            if isinstance(s_payload.get("data"), dict):
                target_data = s_payload["data"]

        backdrop = str(target_data.get("coverHorizontalImage") or "").strip() or None
        episodes = [
            ep
            for raw_ep in (target_data.get("episodes") or [])
            if isinstance(raw_ep, dict)
            and (ep := parse_episode_item(raw_ep, season_number=target_season, fallback_thumb=backdrop)) is not None
        ]
        return EpisodesResponse(
            provider_id=self.provider_id,
            external_id=movie_id,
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
        del server_id  # Castle exposes a single primary getVideo2 stream per track.
        movie_id = self._clean_id(external_id)
        s_num = season or 1
        ep_num = episode or 1

        sources, internals, subtitles, _is_preview = await self._resolver.resolve_stream(
            movie_id=movie_id,
            season_number=s_num,
            episode_number=ep_num,
            language=language,
        )
        self._store_internal_sources(internals)

        selected_id = sources[0].source_id if sources else None
        return StreamsResponse(
            provider_id=self.provider_id,
            external_id=movie_id,
            season_number=s_num,
            episode_number=ep_num,
            language=language,
            selected_source_id=selected_id,
            sources=sources,
            subtitles=subtitles,
        )

    async def close(self) -> None:
        await self._client.close()


def build_castle_factory(
    *,
    settings: AnyFilmSettings,
    health_tracker: ProviderHealthTracker,
):
    """Return a lazy factory for ``ProviderRegistry`` (no network calls until invoked)."""

    def _factory() -> CastleAdapter:
        return CastleAdapter(settings=settings, health_tracker=health_tracker)

    return _factory
