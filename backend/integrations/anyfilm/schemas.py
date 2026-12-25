"""Normalized Pydantic schemas shared by all AnyFilm provider adapters.

Internal upstream credentials, cookies, tokens, and authorization headers are
explicitly stripped so they cannot leak through public API responses.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# Strict allowlist of non-credential headers permitted in public API responses.
# All other headers (cookies, auth tokens, API keys, custom signing headers, etc.)
# remain strictly inside server-side internal source objects for future proxy use.
_PUBLIC_HEADER_ALLOWLIST: frozenset[str] = frozenset(
    {
        "referer",
        "origin",
        "user-agent",
    }
)


def sanitize_public_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Return a copy containing only allowlisted non-credential header hints."""
    if not headers:
        return {}
    return {
        str(k): str(v)
        for k, v in headers.items()
        if str(k).strip().lower() in _PUBLIC_HEADER_ALLOWLIST
    }


HealthState = Literal["unknown", "healthy", "degraded", "cooling_down", "unhealthy", "disabled"]
MediaType = Literal["movie", "tv", "anime"]
StreamType = Literal["hls", "dash", "mp4", "iframe", "unknown"]


class ProviderCapabilities(BaseModel):
    """Explicit capability flags advertised by a provider adapter."""

    model_config = ConfigDict(frozen=True)

    movies: bool = False
    tv: bool = False
    anime: bool = False
    search: bool = False
    details: bool = False
    episodes: bool = False
    streams: bool = False
    multiple_servers: bool = False
    subtitles: bool = False
    multi_audio: bool = False
    skip_timestamps: bool = False


class ProviderHealthStatus(BaseModel):
    """Public snapshot of a provider's runtime health."""

    provider_id: str
    status: HealthState = "unknown"
    consecutive_failures: int = 0
    successful_checks: int = 0
    last_checked_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_success_at: datetime | None = None
    cooling_down: bool = False
    message: str | None = None


class ProviderInfo(BaseModel):
    """Public metadata for a registered integration provider."""

    provider_id: str
    provider_name: str
    enabled: bool
    initialized: bool = False
    capabilities: ProviderCapabilities
    health_status: ProviderHealthStatus


class MediaItem(BaseModel):
    """Normalized search result or media summary."""

    provider_id: str
    external_id: str
    title: str
    media_type: MediaType
    poster: str | None = None
    backdrop: str | None = None
    description: str | None = None
    release_year: int | None = None
    rating: float | None = None
    genres: list[str] = Field(default_factory=list)
    available_languages: list[str] = Field(default_factory=list)


class EpisodeItem(BaseModel):
    """Normalized season/episode descriptor."""

    external_id: str
    season_number: int = 1
    episode_number: int
    title: str | None = None
    thumbnail: str | None = None
    duration_seconds: int | None = None
    is_filler: bool | None = None
    available_languages: list[str] = Field(default_factory=list)


class SeasonItem(BaseModel):
    """Normalized season container."""

    season_number: int
    name: str | None = None
    episodes: list[EpisodeItem] = Field(default_factory=list)


class MediaDetails(MediaItem):
    """Extended media details with optional season/episode listings."""

    total_seasons: int | None = None
    total_episodes: int | None = None
    status: str | None = None
    seasons: list[SeasonItem] = Field(default_factory=list)


class AudioTrack(BaseModel):
    """Normalized audio track metadata."""

    language: str
    label: str | None = None
    is_default: bool = False


class SubtitleTrack(BaseModel):
    """Normalized subtitle track metadata."""

    language: str
    label: str | None = None
    format: Literal["vtt", "srt", "ass", "ssa", "hls", "unknown"] = "unknown"
    url: str | None = None
    is_default: bool = False


class SkipTimestamps(BaseModel):
    """Optional intro/outro skip intervals in whole seconds."""

    intro_start: int | None = None
    intro_end: int | None = None
    outro_start: int | None = None
    outro_end: int | None = None


class StreamSource(BaseModel):
    """Normalized streaming source descriptor with credential stripping."""

    source_id: str
    provider_id: str
    server_name: str
    stream_url: str
    stream_type: StreamType = "unknown"
    quality: str | None = None
    language: str | None = None
    audio_tracks: list[AudioTrack] = Field(default_factory=list)
    subtitles: list[SubtitleTrack] = Field(default_factory=list)
    required_headers: dict[str, str] = Field(default_factory=dict)
    requires_proxy: bool = False
    expires_at: datetime | None = None
    skip: SkipTimestamps | None = None

    @field_validator("required_headers", mode="before")
    @classmethod
    def _strip_sensitive_headers(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return sanitize_public_headers(value)


class SearchResponse(BaseModel):
    provider_id: str
    query: str
    page: int = 1
    has_next_page: bool = False
    results: list[MediaItem] = Field(default_factory=list)


class EpisodesResponse(BaseModel):
    provider_id: str
    external_id: str
    season_number: int | None = None
    episodes: list[EpisodeItem] = Field(default_factory=list)


class StreamsResponse(BaseModel):
    provider_id: str
    external_id: str
    season_number: int | None = None
    episode_number: int | None = None
    language: str | None = None
    selected_source_id: str | None = None
    sources: list[StreamSource] = Field(default_factory=list)
    subtitles: list[SubtitleTrack] = Field(default_factory=list)
    skip: SkipTimestamps | None = None


class IntegrationStatusResponse(BaseModel):
    enabled: bool
    namespace: str = "/integrations/anyfilm"
    registered_count: int = 0
    enabled_count: int = 0


class ProvidersListResponse(BaseModel):
    enabled: bool
    providers: list[ProviderInfo] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    error: str
    message: str
    provider_id: str | None = None
