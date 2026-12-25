"""Upstream data models matching AnyFilm's ``AniFamModels.kt`` and Phase 0 JSON."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AniFamGenre(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    slug: str = ""
    name: str = ""
    image: str | None = None


class AniFamAnimeItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    slug: str | None = None
    title: str | None = None
    name: str | None = None
    title_jp: str | None = None
    title_romaji: str | None = None
    poster: str | None = None
    banner: str | None = None
    type: str | None = None
    sub: int | None = None
    dub: int | None = None
    eps: int | None = None
    rating: str | None = None
    duration: str | None = None
    status: str | None = None
    score: float | None = None
    synopsis: str | None = None


class AniFamBrowseMeta(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page: int | None = None
    per_page: int | None = None
    total: int | None = None
    has_more: bool | None = None
    last_page: int | None = None


class AniFamBrowseResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: list[AniFamAnimeItem] = Field(default_factory=list)
    meta: AniFamBrowseMeta | dict[str, Any] | None = None


class AniFamEpisodeItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    number: float | None = 1.0
    title: str | None = None
    is_filler: bool | int | str | None = None
    has_sub: bool | int | str | None = None
    has_dub: bool | int | str | None = None


class AniFamEpisodesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: list[AniFamEpisodeItem] = Field(default_factory=list)


class AniFamAnimeDetail(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    slug: str | None = None
    title: str | None = None
    title_jp: str | None = None
    title_romaji: str | None = None
    poster: str | None = None
    banner: str | None = None
    synopsis: str | None = None
    type: str | None = None
    sub: int | None = None
    dub: int | None = None
    eps: int | None = None
    rating: str | None = None
    duration: str | None = None
    status: str | None = None
    score: float | None = None
    genres: list[AniFamGenre] = Field(default_factory=list)
    recommended: list[AniFamAnimeItem] = Field(default_factory=list)
    related: list[AniFamAnimeItem] = Field(default_factory=list)
    seasons: list[AniFamAnimeItem] = Field(default_factory=list)


class AniFamQuality(BaseModel):
    model_config = ConfigDict(extra="ignore")

    height: int | None = None
    bandwidth: int | None = None


class AniFamSubtitle(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lang: str | None = None
    label: str | None = None
    url: str | None = None
    default: bool | None = False


class AniFamSkipInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intro: list[int] | None = None
    outro: list[int] | None = None


class AniFamPlaySource(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str | None = None
    server: str | None = None
    server_id: int | None = None
    url: str | None = None
    media_headers: dict[str, str] | None = None
    qualities: list[AniFamQuality] = Field(default_factory=list)
    subtitles: list[AniFamSubtitle] = Field(default_factory=list)
    skip: AniFamSkipInfo | None = None


class AniFamPlayResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    episode_id: int | None = None
    track: str | None = None
    tracks: list[str] = Field(default_factory=list)
    sources: list[AniFamPlaySource] = Field(default_factory=list)


@dataclass(frozen=True)
class InternalStreamSource:
    """Server-side playback record retaining full upstream headers for future proxy use.

    Must NEVER be serialized directly into public FastAPI responses.
    """

    source_id: str
    stream_url: str
    stream_type: str
    server_name: str
    upstream_headers: dict[str, str] = field(default_factory=dict)
    server_id: int | None = None
    language: str | None = None
