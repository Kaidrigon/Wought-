"""Isolated FastAPI router skeleton for the AnyFilm integration namespace.

Mounted at ``/integrations/anyfilm/`` so it does not collide with the existing
``backend/routers/integrations.py`` (``/integrations/meowtv/*``).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from integrations.anyfilm.anifam import ANIFAM_CAPABILITIES, build_anifam_factory
from integrations.anyfilm.castle import CASTLE_CAPABILITIES, build_castle_factory
from integrations.anyfilm.moviebox import MOVIEBOX_CAPABILITIES, build_moviebox_factory
from integrations.anyfilm.moviebox.proxy import MovieBoxMp4Proxy
from integrations.anyfilm.config import AnyFilmSettings, load_settings
from integrations.anyfilm.exceptions import AnyFilmIntegrationError
from integrations.anyfilm.health import ProviderHealthTracker
from integrations.anyfilm.proxy import AnyFilmProxyService
from integrations.anyfilm.registry import ProviderRegistry
from integrations.anyfilm.schemas import (
    EpisodesResponse,
    IntegrationStatusResponse,
    MediaDetails,
    ProviderHealthStatus,
    ProvidersListResponse,
    SearchResponse,
    StreamsResponse,
)


def _error_response(exc: AnyFilmIntegrationError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_payload(),
    )


def create_anyfilm_router(
    *,
    settings: AnyFilmSettings | None = None,
    registry: ProviderRegistry | None = None,
    proxy_service: AnyFilmProxyService | None = None,
    moviebox_proxy: MovieBoxMp4Proxy | None = None,
    register_defaults: bool = True,
) -> APIRouter:
    """Build a self-contained router with explicit, injectable state."""
    effective_settings = settings or load_settings()
    using_default_registry = registry is None
    effective_registry = registry or ProviderRegistry(
        settings=effective_settings,
        health_tracker=ProviderHealthTracker(
            failure_threshold=effective_settings.health_failure_threshold,
            cooldown_seconds=effective_settings.health_cooldown_seconds,
            cache_ttl_seconds=effective_settings.health_cache_ttl_seconds,
        ),
    )
    effective_proxy = proxy_service or AnyFilmProxyService(settings=effective_settings)
    effective_moviebox_proxy = moviebox_proxy or MovieBoxMp4Proxy(settings=effective_settings)

    if using_default_registry and register_defaults and not effective_registry.is_registered("anifam"):
        effective_registry.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ANIFAM_CAPABILITIES,
            factory=build_anifam_factory(
                settings=effective_settings,
                health_tracker=effective_registry.health,
            ),
        )
    if using_default_registry and register_defaults and not effective_registry.is_registered("castle"):
        effective_registry.register(
            provider_id="castle",
            provider_name="Castle",
            capabilities=CASTLE_CAPABILITIES,
            factory=build_castle_factory(
                settings=effective_settings,
                health_tracker=effective_registry.health,
            ),
        )
    if using_default_registry and register_defaults and not effective_registry.is_registered("moviebox"):
        effective_registry.register(
            provider_id="moviebox",
            provider_name="MovieBox",
            capabilities=MOVIEBOX_CAPABILITIES,
            factory=build_moviebox_factory(
                settings=effective_settings,
                health_tracker=effective_registry.health,
            ),
        )

    api_router = APIRouter(
        prefix="/integrations/anyfilm",
        tags=["AnyFilm Integrations"],
    )

    @api_router.get("/status", response_model=IntegrationStatusResponse)
    async def integration_status() -> IntegrationStatusResponse:
        return IntegrationStatusResponse(
            enabled=effective_settings.integrations_enabled,
            registered_count=len(effective_registry.registered_ids()),
            enabled_count=len(effective_registry.enabled_ids()),
        )

    @api_router.get("/providers", response_model=ProvidersListResponse)
    async def list_providers() -> ProvidersListResponse:
        if not effective_settings.integrations_enabled:
            return ProvidersListResponse(enabled=False, providers=[])
        return ProvidersListResponse(
            enabled=True,
            providers=effective_registry.list_providers(include_disabled=False),
        )

    @api_router.get(
        "/providers/{provider_id}/health",
        response_model=ProviderHealthStatus,
    )
    async def provider_health(provider_id: str):
        try:
            return await effective_registry.check_provider_health(provider_id)
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get(
        "/providers/{provider_id}/search",
        response_model=SearchResponse,
    )
    async def provider_search(
        provider_id: str,
        q: str = Query(min_length=1, max_length=150),
        page: int = Query(default=1, ge=1),
    ):
        try:
            adapter = effective_registry.get_adapter(provider_id)
            return await adapter.search(q, page=page)
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get(
        "/providers/{provider_id}/details/{media_id}",
        response_model=MediaDetails,
    )
    async def provider_details(provider_id: str, media_id: str):
        try:
            adapter = effective_registry.get_adapter(provider_id)
            details = await adapter.get_details(media_id)
            if details is None:
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error": "media_not_found",
                        "message": f"Media '{media_id}' was not found on '{provider_id}'.",
                        "provider_id": provider_id,
                    },
                )
            return details
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get(
        "/providers/{provider_id}/episodes/{media_id}",
        response_model=EpisodesResponse,
    )
    async def provider_episodes(
        provider_id: str,
        media_id: str,
        season: int | None = Query(default=None, ge=0),
    ):
        try:
            adapter = effective_registry.get_adapter(provider_id)
            return await adapter.get_episodes(media_id, season=season)
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get(
        "/providers/{provider_id}/streams",
        response_model=StreamsResponse,
    )
    async def provider_streams(
        provider_id: str,
        id: str = Query(min_length=1, max_length=150),
        season: int | None = Query(default=None, ge=0),
        episode: int | None = Query(default=None, ge=0),
        language: str | None = Query(default=None, max_length=20),
        server_id: str | None = Query(default=None, max_length=64),
    ):
        try:
            adapter = effective_registry.get_adapter(provider_id)
            raw_streams = await adapter.get_streams(
                id,
                season=season,
                episode=episode,
                language=language,
                server_id=server_id,
            )
            if provider_id.strip().lower() == "moviebox":
                return effective_moviebox_proxy.rewrite_streams_response(adapter, raw_streams)
            return effective_proxy.rewrite_streams_response(adapter, raw_streams)
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    # ---- Opaque, SSRF-hardened playback proxy routes (NO arbitrary ?url= param) ----

    @api_router.get("/proxy/hls/{ref}")
    async def proxy_hls(ref: str):
        try:
            playlist = await effective_proxy.fetch_hls_playlist(ref)
            return Response(
                content=playlist,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get("/proxy/segment/{ref}")
    async def proxy_segment(ref: str, request: Request):
        try:
            seg = await effective_proxy.open_segment_stream(
                ref,
                range_header=request.headers.get("range"),
            )
            return StreamingResponse(
                seg.body_iterator,
                status_code=seg.status_code,
                media_type=seg.content_type,
                headers=seg.headers,
            )
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get("/proxy/subtitle/{ref}")
    async def proxy_subtitle(ref: str):
        try:
            vtt_bytes = await effective_proxy.fetch_subtitle(ref)
            return Response(
                content=vtt_bytes,
                media_type="text/vtt; charset=utf-8",
                headers={"Cache-Control": "private, max-age=300"},
            )
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    @api_router.get("/proxy/key/{ref}")
    async def proxy_key(ref: str):
        try:
            key_bytes = await effective_proxy.fetch_key(ref)
            return Response(
                content=key_bytes,
                media_type="application/octet-stream",
                headers={"Cache-Control": "no-store"},
            )
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    # Dedicated bounded MP4 Range proxy for MovieBox (isolated from HLS 32 MiB cap).
    @api_router.get("/proxy/moviebox/{ref}")
    async def proxy_moviebox_mp4(ref: str, request: Request):
        try:
            mp4 = await effective_moviebox_proxy.open_mp4_stream(
                ref,
                range_header=request.headers.get("range"),
            )
            return StreamingResponse(
                mp4.body_iterator,
                status_code=mp4.status_code,
                media_type=mp4.content_type,
                headers=mp4.headers,
            )
        except AnyFilmIntegrationError as exc:
            return _error_response(exc)

    return api_router


router = create_anyfilm_router()
