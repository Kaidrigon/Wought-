"""AniFam provider adapter implementing ``BaseProviderAdapter``."""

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
from ..selector import SelectionContext, SourceSelector
from .client import AniFamClient
from .config import AniFamConfig
from .models import InternalStreamSource
from .parser import parse_anime_detail, parse_anime_item, parse_episode_item
from .resolver import AniFamResolver

ANIFAM_CAPABILITIES = ProviderCapabilities(
    movies=False,
    tv=False,
    anime=True,
    search=True,
    details=True,
    episodes=True,
    streams=True,
    multiple_servers=True,
    subtitles=True,
    multi_audio=True,
    skip_timestamps=True,
)


class AniFamAdapter(BaseProviderAdapter):
    """Isolated AniFam provider adapter compatible with ``ProviderRegistry``."""

    provider_id = "anifam"
    provider_name = "AniFam"
    capabilities = ANIFAM_CAPABILITIES

    def __init__(
        self,
        *,
        config: AniFamConfig | None = None,
        client: AniFamClient | None = None,
        settings: AnyFilmSettings | None = None,
        health_tracker: ProviderHealthTracker | None = None,
        selector: SourceSelector | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config or AniFamConfig(
            request_timeout_seconds=(settings.request_timeout_seconds if settings else 15.0),
            connect_timeout_seconds=(settings.connect_timeout_seconds if settings else 8.0),
        )
        self._settings = settings
        self._client = client or AniFamClient(self._config, transport=transport)
        self._resolver = AniFamResolver(self._client, self._config)
        self._health = health_tracker
        self._selector = selector or SourceSelector(health_tracker=health_tracker)

        # Bounded LRU mapping (anime_id, episode_number) -> anifam_episode_id
        self._episode_id_cache: OrderedDict[tuple[int, int], int] = OrderedDict()
        # Server-side internal source cache (source_id -> InternalStreamSource) for Phase 4 proxy.
        self._internal_sources: OrderedDict[str, InternalStreamSource] = OrderedDict()

    def _parse_int_id(self, raw_id: str, label: str = "anime ID") -> int:
        cleaned = raw_id.strip().removeprefix("anifam_")
        if not cleaned.isdigit():
            raise UpstreamError(
                f"Invalid AniFam {label}.",
                provider_id=self.provider_id,
            )
        return int(cleaned)

    def _cache_episode_id(self, anime_id: int, episode_number: int, episode_id: int) -> None:
        key = (anime_id, episode_number)
        self._episode_id_cache[key] = episode_id
        self._episode_id_cache.move_to_end(key)
        while len(self._episode_id_cache) > self._config.episode_cache_max_entries:
            self._episode_id_cache.popitem(last=False)

    def _store_internal_sources(self, sources: dict[str, InternalStreamSource]) -> None:
        for sid, src in sources.items():
            self._internal_sources[sid] = src
            self._internal_sources.move_to_end(sid)
        while len(self._internal_sources) > 256:
            self._internal_sources.popitem(last=False)

    def get_internal_source(self, source_id: str) -> InternalStreamSource | None:
        """Server-side lookup for Phase 4 proxy header resolution (never exposed directly)."""
        return self._internal_sources.get(source_id)

    async def health_check(self) -> ProviderHealthStatus:
        genres = await self._client.get_genres()
        status = "healthy" if genres else "degraded"
        return ProviderHealthStatus(
            provider_id=self.provider_id,
            status=status,
            message=f"AniFam reachable ({len(genres)} genres)." if genres else "AniFam returned empty genres.",
        )

    async def search(self, query: str, *, page: int = 1) -> SearchResponse:
        resp = await self._client.search(query, page=page)
        items = [parse_anime_item(item, base_url=self._config.base_url) for item in resp.data]
        has_next = False
        if isinstance(resp.meta, dict):
            has_next = bool(resp.meta.get("has_more"))
        elif resp.meta is not None:
            has_next = bool(resp.meta.has_more)
        return SearchResponse(
            provider_id=self.provider_id,
            query=query.strip(),
            page=max(1, page),
            has_next_page=has_next,
            results=items,
        )

    async def get_details(self, external_id: str) -> MediaDetails | None:
        anime_id = self._parse_int_id(external_id)
        detail = await self._client.get_anime_detail(anime_id)
        if detail is None:
            return None
        return parse_anime_detail(detail, base_url=self._config.base_url)

    async def get_episodes(
        self,
        external_id: str,
        *,
        season: int | None = None,
    ) -> EpisodesResponse:
        anime_id = self._parse_int_id(external_id)
        resp = await self._client.get_episodes(anime_id)
        episodes = [parse_episode_item(ep) for ep in resp.data]
        for ep_item in episodes:
            if ep_item.external_id.isdigit():
                self._cache_episode_id(anime_id, ep_item.episode_number, int(ep_item.external_id))
        return EpisodesResponse(
            provider_id=self.provider_id,
            external_id=str(anime_id),
            season_number=season or 1,
            episodes=episodes,
        )

    async def _resolve_episode_id(self, anime_id: int, episode_number: int) -> int | None:
        cached = self._episode_id_cache.get((anime_id, episode_number))
        if cached is not None:
            return cached
        ep_resp = await self.get_episodes(str(anime_id))
        for ep in ep_resp.episodes:
            if ep.episode_number == episode_number and ep.external_id.isdigit():
                return int(ep.external_id)
        return None

    async def get_streams(
        self,
        external_id: str,
        *,
        season: int | None = None,
        episode: int | None = None,
        language: str | None = None,
        server_id: str | None = None,
    ) -> StreamsResponse:
        anime_id = self._parse_int_id(external_id)
        ep_number = episode if episode is not None and episode > 0 else 1
        req_lang = (language or "sub").strip().lower()
        if req_lang not in ("sub", "dub"):
            req_lang = "sub"

        ep_id = await self._resolve_episode_id(anime_id, ep_number)
        if ep_id is None:
            return StreamsResponse(
                provider_id=self.provider_id,
                external_id=str(anime_id),
                season_number=season or 1,
                episode_number=ep_number,
                language=req_lang,
                sources=[],
                subtitles=[],
            )

        bundle = await self._resolver.resolve_episode(
            ep_id,
            track=req_lang,
            requested_server_id=server_id,
        )
        self._store_internal_sources(bundle.internal_sources)

        ctx = SelectionContext(
            preferred_language=req_lang,
            preferred_server_id=(
                f"anifam_srv_{server_id}"
                if server_id and server_id.isdigit()
                else server_id
            ),
            auto_fallback=(self._settings.auto_fallback if self._settings else False),
            max_fallback_attempts=(self._settings.max_fallback_attempts if self._settings else 2),
        )
        ranked = self._selector.rank(bundle.public_sources, ctx)
        selected = ranked[0] if ranked else None

        return StreamsResponse(
            provider_id=self.provider_id,
            external_id=str(anime_id),
            season_number=season or 1,
            episode_number=ep_number,
            language=req_lang,
            selected_source_id=selected.source_id if selected else None,
            sources=ranked,
            subtitles=bundle.merged_subtitles,
            skip=bundle.skip,
        )

    async def close(self) -> None:
        await self._client.aclose()


def build_anifam_factory(
    *,
    settings: AnyFilmSettings,
    health_tracker: ProviderHealthTracker,
    transport: httpx.AsyncBaseTransport | None = None,
):
    """Return a lazy factory suitable for ``ProviderRegistry.register()``."""

    def _factory() -> AniFamAdapter:
        return AniFamAdapter(
            settings=settings,
            health_tracker=health_tracker,
            transport=transport,
        )

    return _factory
