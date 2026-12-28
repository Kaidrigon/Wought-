"""Normalized Pydantic response models for the Anivexa integration.

Sensitive headers (cookies, authorization tokens, API keys, etc.) are strictly
stripped so they can never leak to frontend clients.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AudioMode = Literal["sub", "dub"]
StreamType = Literal["mp4", "hls", "dash", "embed", "unknown"]
SubtitleFormat = Literal["vtt", "srt", "ass", "ssa", "ttml", "unknown"]

_PUBLIC_HEADER_ALLOWLIST: frozenset[str] = frozenset(
    {
        "referer",
        "origin",
        "user-agent",
    }
)


def sanitize_public_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    """Keep only non-credential playback hint headers."""
    if not isinstance(headers, dict):
        return {}
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        if value is None:
            continue
        k = str(key).strip()
        if k.lower() in _PUBLIC_HEADER_ALLOWLIST:
            cleaned[k.lower()] = str(value)
    return cleaned


class AnivexaProviderInfo(BaseModel):
    provider: str
    display_name: str
    enabled: bool = True
    cooling_down: bool = False
    consecutive_failures: int = 0
    requires_wreq: bool = False
    primary_stream_types: list[StreamType] = Field(default_factory=list)
    supports_dub: bool = False
    supports_subtitles: bool = False
    last_error: str | None = None


class AnivexaStatusResponse(BaseModel):
    enabled: bool
    namespace: str = "/integrations/anivexa"
    provider_count: int = 0
    upstream_configured: bool = False
    upstream_reachable: bool | None = None
    upstream_healthy: bool | None = None
    upstream_name: str | None = None


class AnivexaProvidersResponse(BaseModel):
    enabled: bool
    providers: list[AnivexaProviderInfo] = Field(default_factory=list)


class AnivexaFranchiseEntry(BaseModel):
    relation: str | None = None
    anilist_id: int | None = None
    title: str | None = None
    type: str | None = None
    format: str | None = None


class AnivexaMappingResponse(BaseModel):
    anilist_id: int
    title: str | None = None
    format: str | None = None
    episodes: int | None = None
    mal_id: int | None = None
    kitsu_id: int | None = None
    anidb_id: int | None = None
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    simkl_id: int | None = None
    anime_planet_id: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    franchise: list[AnivexaFranchiseEntry] = Field(default_factory=list)


class AnivexaEpisode(BaseModel):
    episode_id: str
    number: float
    source_number: float | None = None
    audio: AudioMode
    title: str | None = None
    description: str | None = None
    image: str | None = None
    duration: int | None = None
    is_filler: bool | None = None
    is_uncensored: bool | None = None
    air_date: str | None = None


class AnivexaProviderEpisodes(BaseModel):
    provider: str
    available: bool = True
    error: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    sub: list[AnivexaEpisode] = Field(default_factory=list)
    dub: list[AnivexaEpisode] = Field(default_factory=list)


class AnivexaEpisodesResponse(BaseModel):
    anilist_id: int
    mappings: AnivexaMappingResponse | None = None
    providers: list[AnivexaProviderEpisodes] = Field(default_factory=list)


class AnivexaSingleProviderEpisodesResponse(BaseModel):
    anilist_id: int
    provider: str
    meta: dict[str, Any] = Field(default_factory=dict)
    sub: list[AnivexaEpisode] = Field(default_factory=list)
    dub: list[AnivexaEpisode] = Field(default_factory=list)


class AnivexaSubtitleTrack(BaseModel):
    url: str
    label: str = ""
    language: str = ""
    format: SubtitleFormat = "unknown"
    is_default: bool = False


class AnivexaAudioTrack(BaseModel):
    language: str = ""
    label: str = ""
    codec: str = ""
    is_default: bool = False


class AnivexaSkipRange(BaseModel):
    start: float | None = None
    end: float | None = None


class AnivexaStreamSource(BaseModel):
    source_id: str
    provider: str
    server_name: str
    stream_url: str
    stream_type: StreamType = "unknown"
    is_direct: bool = False
    is_embed: bool = False
    quality: str | None = None
    audio: AudioMode | None = None
    required_headers: dict[str, str] = Field(default_factory=dict)
    requires_referer: bool = False
    requires_proxy: bool = False
    needs_manifest_decode: bool = False
    is_active: bool = False
    priority: int | None = None
    download_url: str | None = None
    embed_url: str | None = None
    subtitles: list[AnivexaSubtitleTrack] = Field(default_factory=list)
    audio_tracks: list[AnivexaAudioTrack] = Field(default_factory=list)

    @field_validator("required_headers", mode="before")
    @classmethod
    def _strip_sensitive_headers(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return sanitize_public_headers(value)


class AnivexaFailedServer(BaseModel):
    name: str
    type: str | None = None
    error: str


class AnivexaWatchResponse(BaseModel):
    provider: str
    anilist_id: int
    episode_id: str
    episode_number: float | None = None
    audio: AudioMode
    sources: list[AnivexaStreamSource] = Field(default_factory=list)
    subtitles: list[AnivexaSubtitleTrack] = Field(default_factory=list)
    audio_tracks: list[AnivexaAudioTrack] = Field(default_factory=list)
    intro: AnivexaSkipRange | None = None
    outro: AnivexaSkipRange | None = None
    failed_servers: list[AnivexaFailedServer] = Field(default_factory=list)


class AnivexaSubtitlesResponse(BaseModel):
    provider: str
    anilist_id: int
    episode_id: str
    audio: AudioMode
    subtitles: list[AnivexaSubtitleTrack] = Field(default_factory=list)
