"""FastAPI router for the isolated ``/integrations/anivexa`` namespace."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .client import AnivexaClient
from .config import AnivexaSettings, load_anivexa_settings
from .exceptions import AnivexaError
from .models import (
    AnivexaEpisodesResponse,
    AnivexaMappingResponse,
    AnivexaProvidersResponse,
    AnivexaSingleProviderEpisodesResponse,
    AnivexaStatusResponse,
    AnivexaSubtitlesResponse,
    AnivexaWatchResponse,
)
from .proxy import AnivexaProxyService
from .service import AnivexaService


def _error_response(exc: AnivexaError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content=exc.to_payload())


def create_anivexa_router(
    *,
    settings: AnivexaSettings | None = None,
    service: AnivexaService | None = None,
    proxy_service: AnivexaProxyService | None = None,
) -> APIRouter:
    """Build a self-contained Anivexa router with injectable state for testing."""
    effective_settings = settings or load_anivexa_settings()
    effective_service = service or AnivexaService(
        settings=effective_settings,
        client=AnivexaClient(settings=effective_settings),
    )
    effective_proxy = proxy_service or AnivexaProxyService(settings=effective_settings)

    api_router = APIRouter(
        prefix="/integrations/anivexa",
        tags=["Anivexa Integrations"],
    )

    @api_router.get("/status", response_model=AnivexaStatusResponse)
    async def anivexa_status(probe: bool = Query(default=False)):
        return await effective_service.get_status(probe_upstream=probe)

    @api_router.get("/providers", response_model=AnivexaProvidersResponse)
    async def anivexa_providers():
        return effective_service.list_providers()

    @api_router.get("/map/{anilist_id}", response_model=AnivexaMappingResponse)
    async def anivexa_map(anilist_id: int):
        try:
            return await effective_service.get_mapping(anilist_id)
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get("/episodes/{anilist_id}", response_model=AnivexaEpisodesResponse)
    async def anivexa_episodes(
        anilist_id: int,
        providers: str | None = Query(
            default=None,
            max_length=200,
            description="Optional comma-separated Anivexa provider IDs.",
        ),
    ):
        try:
            selected = (
                [item.strip() for item in providers.split(",") if item.strip()]
                if providers
                else None
            )
            return await effective_service.get_episodes(anilist_id, providers=selected)
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get(
        "/episodes/{provider}/{anilist_id}",
        response_model=AnivexaSingleProviderEpisodesResponse,
    )
    async def anivexa_provider_episodes(provider: str, anilist_id: int):
        try:
            return await effective_service.get_provider_episodes(provider, anilist_id)
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get(
        "/watch/{provider}/{anilist_id}/{episode_id}",
        response_model=AnivexaWatchResponse,
    )
    async def anivexa_watch(
        provider: str,
        anilist_id: int,
        episode_id: str,
        audio: str = Query(default="sub", pattern="^(sub|dub)$"),
    ):
        try:
            raw_watch = await effective_service.get_watch_sources(
                provider,
                anilist_id,
                episode_id,
                audio=audio,
            )
            return effective_proxy.rewrite_watch_response(raw_watch)
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get(
        "/subtitles/{provider}/{anilist_id}/{episode_id}",
        response_model=AnivexaSubtitlesResponse,
    )
    async def anivexa_subtitles(
        provider: str,
        anilist_id: int,
        episode_id: str,
        audio: str = Query(default="sub", pattern="^(sub|dub)$"),
    ):
        try:
            return await effective_service.get_subtitles(
                provider,
                anilist_id,
                episode_id,
                audio=audio,
            )
        except AnivexaError as exc:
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
        except AnivexaError as exc:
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
        except AnivexaError as exc:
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
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get("/proxy/subtitle/{ref}")
    async def proxy_subtitle(ref: str):
        try:
            sub_bytes = await effective_proxy.fetch_subtitle(ref)
            return Response(
                content=sub_bytes,
                media_type="text/vtt; charset=utf-8",
                headers={"Cache-Control": "private, max-age=300"},
            )
        except AnivexaError as exc:
            return _error_response(exc)

    @api_router.get("/proxy/mp4/{ref}")
    async def proxy_mp4(ref: str, request: Request):
        try:
            mp4 = await effective_proxy.open_mp4_stream(
                ref,
                range_header=request.headers.get("range"),
            )
            return StreamingResponse(
                mp4.body_iterator,
                status_code=mp4.status_code,
                media_type=mp4.content_type,
                headers=mp4.headers,
            )
        except AnivexaError as exc:
            return _error_response(exc)

    return api_router


router = create_anivexa_router()
