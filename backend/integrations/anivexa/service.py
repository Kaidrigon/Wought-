"""Service layer for normalizing Anivexa responses with caching and health tracking."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlparse

from .cache import BoundedTTLCache, SingleFlight
from .client import AnivexaClient
from .config import AnivexaSettings
from .exceptions import (
    AnivexaDisabledError,
    AnivexaInvalidParameterError,
    AnivexaMalformedResponseError,
    AnivexaNotFoundError,
    AnivexaProviderCooldownError,
    AnivexaProviderUnavailableError,
    AnivexaUpstreamError,
)
from .models import (
    AnivexaAudioTrack,
    AnivexaEpisode,
    AnivexaEpisodesResponse,
    AnivexaFailedServer,
    AnivexaFranchiseEntry,
    AnivexaMappingResponse,
    AnivexaProviderEpisodes,
    AnivexaProviderInfo,
    AnivexaProvidersResponse,
    AnivexaSingleProviderEpisodesResponse,
    AnivexaSkipRange,
    AnivexaStatusResponse,
    AnivexaStreamSource,
    AnivexaSubtitleTrack,
    AnivexaSubtitlesResponse,
    AnivexaWatchResponse,
    AudioMode,
    StreamType,
    SubtitleFormat,
    sanitize_public_headers,
)

_SAFE_EPISODE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_VALID_SUBTITLE_FORMATS: frozenset[str] = frozenset({"vtt", "srt", "ass", "ssa", "ttml"})

# Verified metadata extracted from Anivexa-API v2.3.0 source audit.
_PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "anihq": {
        "display_name": "AniHQ",
        "requires_wreq": False,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "reanime": {
        "display_name": "Reanime",
        "requires_wreq": False,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "anikoto": {
        "display_name": "AniKoto",
        "requires_wreq": False,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "animegg": {
        "display_name": "AnimeGG",
        "requires_wreq": False,
        "stream_types": ["hls", "mp4", "embed"],
        "supports_dub": True,
        "supports_subtitles": False,
    },
    "animenosub": {
        "display_name": "AnimeNoSub",
        "requires_wreq": True,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": False,
    },
    "anizone": {
        "display_name": "AniZone",
        "requires_wreq": False,
        "stream_types": ["hls"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "pahenime": {
        "display_name": "Pahenime",
        "requires_wreq": True,
        "stream_types": ["hls", "mp4", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "animesalt": {
        "display_name": "AnimeSalt",
        "requires_wreq": False,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "kaa": {
        "display_name": "Kickassanime",
        "requires_wreq": False,
        "stream_types": ["hls"],
        "supports_dub": True,
        "supports_subtitles": False,
    },
    "animedunya": {
        "display_name": "AnimeDunya",
        "requires_wreq": False,
        "stream_types": ["hls"],
        "supports_dub": False,
        "supports_subtitles": True,
    },
    "animeonsen": {
        "display_name": "AnimeOnsen",
        "requires_wreq": False,
        "stream_types": ["dash"],
        "supports_dub": False,
        "supports_subtitles": True,
    },
    "anipm": {
        "display_name": "Ani.pm",
        "requires_wreq": True,
        "stream_types": ["hls", "embed"],
        "supports_dub": True,
        "supports_subtitles": True,
    },
    "animeheaven": {
        "display_name": "AnimeHeaven",
        "requires_wreq": False,
        "stream_types": ["mp4"],
        "supports_dub": False,
        "supports_subtitles": False,
    },
    "mmani": {
        "display_name": "MMani",
        "requires_wreq": True,
        "stream_types": ["hls", "embed"],
        "supports_dub": False,
        "supports_subtitles": True,
    },
}


@dataclass
class _ProviderHealth:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_error: str | None = None


def _is_safe_http_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    trimmed = value.strip()
    if not trimmed:
        return False
    parsed = urlparse(trimmed)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc) and not parsed.username and not parsed.password


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num else None  # guard against NaN


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        trimmed = value.strip()
        return trimmed or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _infer_subtitle_format(raw_format: Any, url: str) -> SubtitleFormat:
    declared = str(raw_format or "").strip().lower()
    if declared in _VALID_SUBTITLE_FORMATS:
        return declared  # type: ignore[return-value]
    if "vtt" in declared:
        return "vtt"
    if "srt" in declared:
        return "srt"
    if "ass" in declared:
        return "ass"
    if "ssa" in declared:
        return "ssa"
    path = urlparse(url).path.lower()
    for ext in _VALID_SUBTITLE_FORMATS:
        if path.endswith(f".{ext}"):
            return ext  # type: ignore[return-value]
    return "unknown"


def _normalize_subtitles(raw_items: Any) -> list[AnivexaSubtitleTrack]:
    if not isinstance(raw_items, list):
        return []
    tracks: list[AnivexaSubtitleTrack] = []
    seen_urls: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = item.get("url") or item.get("file")
        if not _is_safe_http_url(url):
            continue
        clean_url = str(url).strip()
        if clean_url in seen_urls:
            continue
        # Exclude sprite/preview thumbnail VTTs from selectable caption tracks.
        if "/preview/thumbnails.vtt" in clean_url.lower() or urlparse(clean_url).path.lower().endswith("thumbnails.vtt"):
            continue
        seen_urls.add(clean_url)
        label = str(item.get("label") or item.get("title") or item.get("name") or "").strip()
        language = str(
            item.get("srclang") or item.get("language") or item.get("lang") or ""
        ).strip()
        fmt = _infer_subtitle_format(item.get("format") or item.get("type"), clean_url)
        tracks.append(
            AnivexaSubtitleTrack(
                url=clean_url,
                label=label,
                language=language,
                format=fmt,
                is_default=bool(item.get("default") or item.get("defaultTrack")),
            )
        )
    return tracks


def _normalize_audio_tracks(raw_items: Any) -> list[AnivexaAudioTrack]:
    if not isinstance(raw_items, list):
        return []
    tracks: list[AnivexaAudioTrack] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        tracks.append(
            AnivexaAudioTrack(
                language=str(item.get("language") or item.get("lang") or "").strip(),
                label=str(item.get("label") or item.get("name") or item.get("title") or "").strip(),
                codec=str(item.get("codec") or item.get("format") or "").strip(),
                is_default=bool(item.get("default") or item.get("isDefault")),
            )
        )
    return tracks


def _normalize_skip(raw: Any, *, start_val: Any = None, end_val: Any = None) -> AnivexaSkipRange | None:
    if isinstance(raw, dict):
        s = _to_float(raw.get("start") if "start" in raw else raw.get("from"))
        e = _to_float(raw.get("end") if "end" in raw else raw.get("to"))
        if s is not None or e is not None:
            return AnivexaSkipRange(start=s, end=e)
    s = _to_float(start_val)
    e = _to_float(end_val)
    if s is not None or e is not None:
        return AnivexaSkipRange(start=s, end=e)
    return None


def _normalize_stream_type(raw_type: Any, url: str) -> StreamType:
    declared = str(raw_type or "").strip().lower()
    if declared in {"mp4", "hls", "dash", "embed"}:
        return declared  # type: ignore[return-value]
    if declared == "iframe":
        return "embed"
    if "m3u8" in declared:
        return "hls"
    if "mpd" in declared:
        return "dash"
    path = urlparse(url).path.lower()
    if path.endswith(".m3u8"):
        return "hls"
    if path.endswith(".mpd"):
        return "dash"
    if path.endswith((".mp4", ".m4v", ".webm")):
        return "mp4"
    return "unknown"


def _normalize_mapping(anilist_id: int, raw: Any) -> AnivexaMappingResponse | None:
    if not isinstance(raw, dict):
        return None
    mapping = raw.get("mappings") if isinstance(raw.get("mappings"), dict) else raw
    if not isinstance(mapping, dict):
        return None

    franchise: list[AnivexaFranchiseEntry] = []
    raw_franchise = mapping.get("franchise")
    if isinstance(raw_franchise, list):
        for entry in raw_franchise:
            if not isinstance(entry, dict):
                continue
            franchise.append(
                AnivexaFranchiseEntry(
                    relation=_to_str(entry.get("relation")),
                    anilist_id=_to_int(entry.get("anilistId")),
                    title=_to_str(entry.get("title")),
                    type=_to_str(entry.get("type")),
                    format=_to_str(entry.get("format")),
                )
            )

    raw_synonyms = mapping.get("synonyms")
    synonyms = [str(s).strip() for s in raw_synonyms if isinstance(s, str) and s.strip()] if isinstance(raw_synonyms, list) else []

    return AnivexaMappingResponse(
        anilist_id=_to_int(mapping.get("aniId")) or _to_int(mapping.get("id")) or anilist_id,
        title=_to_str(mapping.get("title")),
        format=_to_str(mapping.get("format")),
        episodes=_to_int(mapping.get("episodes")),
        mal_id=_to_int(mapping.get("malId")),
        kitsu_id=_to_int(mapping.get("kitsuId")),
        anidb_id=_to_int(mapping.get("anidbId")),
        tmdb_id=_to_int(mapping.get("themoviedbId")),
        tvdb_id=_to_int(mapping.get("thetvdbId")),
        imdb_id=_to_str(mapping.get("imdbId")),
        simkl_id=_to_int(mapping.get("simklId")),
        anime_planet_id=_to_str(mapping.get("animePlanetId")),
        synonyms=synonyms,
        franchise=franchise,
    )


def _normalize_episode_id(provider: str, raw_ep: dict[str, Any], number: float) -> str:
    raw_id = raw_ep.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        tail = raw_id.strip().rstrip("/").split("/")[-1]
        if _SAFE_EPISODE_ID_RE.match(tail):
            return tail
    if number.is_integer():
        return f"{provider}-{int(number)}"
    return f"{provider}-{number}"


def _normalize_episode_list(provider: str, audio: AudioMode, raw_list: Any) -> list[AnivexaEpisode]:
    if not isinstance(raw_list, list):
        return []
    episodes: list[AnivexaEpisode] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        number = _to_float(item.get("number"))
        if number is None:
            number = _to_float(item.get("sourceNumber"))
        if number is None:
            continue
        episodes.append(
            AnivexaEpisode(
                episode_id=_normalize_episode_id(provider, item, number),
                number=number,
                source_number=_to_float(item.get("sourceNumber")),
                audio=audio,
                title=_to_str(item.get("title")),
                description=_to_str(item.get("description")),
                image=_to_str(item.get("image")) if _is_safe_http_url(item.get("image")) else None,
                duration=_to_int(item.get("duration")),
                is_filler=bool(item["filler"]) if isinstance(item.get("filler"), bool) else None,
                is_uncensored=bool(item["uncensored"]) if isinstance(item.get("uncensored"), bool) else None,
                air_date=_to_str(item.get("airDate")),
            )
        )
    episodes.sort(key=lambda ep: ep.number)
    return episodes


def _normalize_provider_episodes(provider: str, raw_entry: Any) -> AnivexaProviderEpisodes:
    if not isinstance(raw_entry, dict):
        return AnivexaProviderEpisodes(
            provider=provider,
            available=False,
            error="Provider returned no data.",
        )
    if isinstance(raw_entry.get("error"), str) and raw_entry["error"].strip():
        return AnivexaProviderEpisodes(
            provider=provider,
            available=False,
            error=raw_entry["error"].strip()[:240],
        )
    raw_meta = raw_entry.get("meta")
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    safe_meta = {
        k: v
        for k, v in meta.items()
        if k in {"id", "title", "source", "matchScore", "numbering", "episodeOffset", "malId", "animeId"}
    }
    raw_eps = raw_entry.get("episodes")
    ep_dict = raw_eps if isinstance(raw_eps, dict) else {}
    sub = _normalize_episode_list(provider, "sub", ep_dict.get("sub"))
    dub = _normalize_episode_list(provider, "dub", ep_dict.get("dub"))
    return AnivexaProviderEpisodes(
        provider=provider,
        available=bool(sub or dub),
        error=None if (sub or dub) else "No episodes found.",
        meta=safe_meta,
        sub=sub,
        dub=dub,
    )


class AnivexaService:
    """High-level orchestration layer for the Anivexa anime integration."""

    def __init__(
        self,
        settings: AnivexaSettings,
        client: AnivexaClient,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._client = client
        self._clock = clock
        self._lock = Lock()
        self._health: dict[str, _ProviderHealth] = {}
        self._cache: BoundedTTLCache[Any] = BoundedTTLCache(
            max_entries=settings.cache_max_entries,
            clock=clock,
        )
        self._flight = SingleFlight()

    # ---- Guard / validation helpers ----

    def _ensure_enabled(self) -> None:
        if not self._settings.enabled:
            raise AnivexaDisabledError("Anivexa integration is disabled by configuration.")

    def _validate_anilist_id(self, anilist_id: int) -> int:
        if isinstance(anilist_id, bool) or anilist_id <= 0 or anilist_id > 99_999_999:
            raise AnivexaInvalidParameterError("Invalid AniList ID; must be a positive integer.")
        return anilist_id

    def _validate_provider(self, provider: str) -> str:
        pid = provider.strip().lower()
        allowed = self._settings.enabled_providers()
        if pid not in allowed:
            raise AnivexaProviderUnavailableError(
                f"Provider '{pid}' is not available.",
                provider=pid or None,
            )
        return pid

    def _validate_audio(self, audio: str) -> AudioMode:
        normalized = audio.strip().lower()
        if normalized not in {"sub", "dub"}:
            raise AnivexaInvalidParameterError("Audio must be 'sub' or 'dub'.")
        return normalized  # type: ignore[return-value]

    def _validate_episode_id(self, provider: str, episode_id: str) -> str:
        raw = episode_id.strip()
        if not raw or len(raw) > 64 or not _SAFE_EPISODE_ID_RE.match(raw):
            raise AnivexaInvalidParameterError("Invalid episode identifier.", provider=provider)
        if ".." in raw:
            raise AnivexaInvalidParameterError("Invalid episode identifier.", provider=provider)
        # Allow callers to pass either bare "1" or canonical "{provider}-1".
        prefix = f"{provider}-"
        if raw.lower().startswith(prefix):
            return raw
        return f"{provider}-{raw}"

    # ---- Per-provider health tracking ----

    def _check_cooldown(self, provider: str) -> None:
        now = self._clock()
        with self._lock:
            rec = self._health.get(provider)
            if rec and rec.cooldown_until > now:
                raise AnivexaProviderCooldownError(
                    f"Provider '{provider}' is temporarily cooling down after repeated failures.",
                    provider=provider,
                )

    def _record_success(self, provider: str) -> None:
        with self._lock:
            rec = self._health.setdefault(provider, _ProviderHealth())
            rec.consecutive_failures = 0
            rec.cooldown_until = 0.0
            rec.last_error = None

    def _record_failure(self, provider: str, message: str) -> None:
        now = self._clock()
        with self._lock:
            rec = self._health.setdefault(provider, _ProviderHealth())
            rec.consecutive_failures += 1
            rec.last_error = message[:240]
            if rec.consecutive_failures >= self._settings.failure_threshold:
                rec.cooldown_until = now + self._settings.cooldown_seconds

    def _provider_info(self, pid: str) -> AnivexaProviderInfo:
        meta = _PROVIDER_CATALOG.get(pid, {})
        now = self._clock()
        with self._lock:
            rec = self._health.get(pid)
            cooling = bool(rec and rec.cooldown_until > now)
            failures = rec.consecutive_failures if rec else 0
            last_error = rec.last_error if rec else None
        return AnivexaProviderInfo(
            provider=pid,
            display_name=meta.get("display_name", pid),
            enabled=True,
            cooling_down=cooling,
            consecutive_failures=failures,
            requires_wreq=bool(meta.get("requires_wreq", False)),
            primary_stream_types=list(meta.get("stream_types", [])),
            supports_dub=bool(meta.get("supports_dub", False)),
            supports_subtitles=bool(meta.get("supports_subtitles", False)),
            last_error=last_error,
        )

    # ---- Public API methods ----

    async def get_status(self, *, probe_upstream: bool = False) -> AnivexaStatusResponse:
        providers = self._settings.enabled_providers()
        reachable: bool | None = None
        healthy: bool | None = None
        upstream_name: str | None = None
        if self._settings.enabled and probe_upstream:
            cache_key = "status:probe"
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached
            reachable, upstream_name = await self._client.probe_health()
            if reachable:
                try:
                    data = await self._client.get_json("/map/16498")
                    healthy = isinstance(data.get("mappings"), dict)
                except Exception:
                    healthy = False
            else:
                healthy = False
            resp = AnivexaStatusResponse(
                enabled=self._settings.enabled,
                provider_count=len(providers),
                upstream_configured=bool(self._settings.base_url),
                upstream_reachable=reachable,
                upstream_healthy=healthy,
                upstream_name=upstream_name,
            )
            self._cache.set(cache_key, resp, 30.0)
            return resp
        return AnivexaStatusResponse(
            enabled=self._settings.enabled,
            provider_count=len(providers) if self._settings.enabled else 0,
            upstream_configured=bool(self._settings.base_url),
            upstream_reachable=reachable,
            upstream_healthy=healthy,
            upstream_name=upstream_name,
        )

    def list_providers(self) -> AnivexaProvidersResponse:
        if not self._settings.enabled:
            return AnivexaProvidersResponse(enabled=False, providers=[])
        providers = [self._provider_info(pid) for pid in self._settings.enabled_providers()]
        return AnivexaProvidersResponse(enabled=True, providers=providers)

    async def get_mapping(self, anilist_id: int) -> AnivexaMappingResponse:
        self._ensure_enabled()
        aid = self._validate_anilist_id(anilist_id)
        cache_key = f"map:{aid}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        async def _load() -> AnivexaMappingResponse:
            raw = await self._client.get_json(f"/map/{aid}")
            mapped = _normalize_mapping(aid, raw)
            if mapped is None:
                raise AnivexaMalformedResponseError("Anivexa mapping response was malformed.")
            self._cache.set(cache_key, mapped, self._settings.map_cache_ttl_seconds)
            return mapped

        return await self._flight.do(cache_key, _load)

    async def get_episodes(
        self,
        anilist_id: int,
        *,
        providers: list[str] | None = None,
    ) -> AnivexaEpisodesResponse:
        self._ensure_enabled()
        aid = self._validate_anilist_id(anilist_id)
        allowed = self._settings.enabled_providers()

        if providers:
            selected: list[str] = []
            seen: set[str] = set()
            for raw_p in providers:
                pid = self._validate_provider(raw_p)
                if pid not in seen:
                    seen.add(pid)
                    selected.append(pid)
        else:
            selected = list(allowed)

        if not selected:
            raise AnivexaProviderUnavailableError("No Anivexa providers are enabled.")

        sorted_key = ",".join(sorted(selected))
        cache_key = f"eps:{aid}:{sorted_key}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        upstream_path = f"/episodes/{'/'.join(selected)}/{aid}"

        async def _load() -> AnivexaEpisodesResponse:
            raw = await self._client.get_json(upstream_path)
            mapping = _normalize_mapping(aid, raw.get("mappings"))
            provider_results: list[AnivexaProviderEpisodes] = []
            for pid in selected:
                normalized = _normalize_provider_episodes(pid, raw.get(pid))
                if normalized.available:
                    self._record_success(pid)
                elif normalized.error and normalized.error != "No episodes found.":
                    self._record_failure(pid, normalized.error)
                provider_results.append(normalized)
            result = AnivexaEpisodesResponse(
                anilist_id=aid,
                mappings=mapping,
                providers=provider_results,
            )
            self._cache.set(cache_key, result, self._settings.episodes_cache_ttl_seconds)
            return result

        return await self._flight.do(cache_key, _load)

    async def get_provider_episodes(
        self,
        provider: str,
        anilist_id: int,
    ) -> AnivexaSingleProviderEpisodesResponse:
        self._ensure_enabled()
        pid = self._validate_provider(provider)
        aid = self._validate_anilist_id(anilist_id)
        cache_key = f"eps-one:{pid}:{aid}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        self._check_cooldown(pid)

        async def _load() -> AnivexaSingleProviderEpisodesResponse:
            try:
                raw = await self._client.get_json(
                    f"/episodes/{pid}/{aid}",
                    params={"map": "false"},
                    provider=pid,
                )
            except AnivexaUpstreamError as exc:
                self._record_failure(pid, exc.message)
                raise

            entry = _normalize_provider_episodes(pid, raw.get(pid))
            if not entry.available:
                if entry.error and entry.error != "No episodes found.":
                    self._record_failure(pid, entry.error)
                    raise AnivexaUpstreamError(entry.error, provider=pid)
                raise AnivexaNotFoundError(
                    f"No episodes found on '{pid}' for AniList ID {aid}.",
                    provider=pid,
                )

            self._record_success(pid)
            result = AnivexaSingleProviderEpisodesResponse(
                anilist_id=aid,
                provider=pid,
                meta=entry.meta,
                sub=entry.sub,
                dub=entry.dub,
            )
            self._cache.set(cache_key, result, self._settings.episodes_cache_ttl_seconds)
            return result

        return await self._flight.do(cache_key, _load)

    async def get_watch_sources(
        self,
        provider: str,
        anilist_id: int,
        episode_id: str,
        *,
        audio: str = "sub",
    ) -> AnivexaWatchResponse:
        self._ensure_enabled()
        pid = self._validate_provider(provider)
        aid = self._validate_anilist_id(anilist_id)
        audio_mode = self._validate_audio(audio)
        canonical_ep_id = self._validate_episode_id(pid, episode_id)

        cache_key = f"watch:{pid}:{aid}:{audio_mode}:{canonical_ep_id}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        self._check_cooldown(pid)

        async def _load() -> AnivexaWatchResponse:
            try:
                raw = await self._client.get_json(
                    f"/watch/{pid}/{aid}/{audio_mode}/{canonical_ep_id}",
                    provider=pid,
                )
            except AnivexaUpstreamError as exc:
                self._record_failure(pid, exc.message)
                raise

            normalized = self._normalize_watch_response(
                provider=pid,
                anilist_id=aid,
                episode_id=canonical_ep_id,
                audio=audio_mode,
                raw=raw,
            )
            if not normalized.sources:
                raise AnivexaNotFoundError(
                    f"No playable sources returned by '{pid}' for {canonical_ep_id} ({audio_mode}).",
                    provider=pid,
                )
            self._record_success(pid)
            self._cache.set(cache_key, normalized, self._settings.watch_cache_ttl_seconds)
            return normalized

        return await self._flight.do(cache_key, _load)

    async def get_subtitles(
        self,
        provider: str,
        anilist_id: int,
        episode_id: str,
        *,
        audio: str = "sub",
    ) -> AnivexaSubtitlesResponse:
        watch = await self.get_watch_sources(provider, anilist_id, episode_id, audio=audio)
        return AnivexaSubtitlesResponse(
            provider=watch.provider,
            anilist_id=watch.anilist_id,
            episode_id=watch.episode_id,
            audio=watch.audio,
            subtitles=watch.subtitles,
        )

    def _normalize_watch_response(
        self,
        *,
        provider: str,
        anilist_id: int,
        episode_id: str,
        audio: AudioMode,
        raw: dict[str, Any],
    ) -> AnivexaWatchResponse:
        raw_streams = raw.get("streams")
        if raw_streams is not None and not isinstance(raw_streams, list):
            raise AnivexaMalformedResponseError(
                "Anivexa watch response 'streams' field must be a list.",
                provider=provider,
            )

        top_subtitles = _normalize_subtitles(raw.get("subtitles"))
        top_audio_tracks = _normalize_audio_tracks(raw.get("audioTracks") or raw.get("audio_tracks"))
        top_headers = sanitize_public_headers(raw.get("headers") if isinstance(raw.get("headers"), dict) else None)

        sources: list[AnivexaStreamSource] = []
        merged_subtitles: list[AnivexaSubtitleTrack] = []
        seen_sub_urls: set[str] = set()

        def _add_subtitles(tracks: list[AnivexaSubtitleTrack]) -> None:
            for track in tracks:
                if track.url not in seen_sub_urls:
                    seen_sub_urls.add(track.url)
                    merged_subtitles.append(track)

        _add_subtitles(top_subtitles)

        for idx, item in enumerate(raw_streams or []):
            if not isinstance(item, dict):
                continue
            raw_url = item.get("url") or item.get("stream_url") or item.get("hls") or item.get("dash")
            if not _is_safe_http_url(raw_url):
                continue
            stream_url = str(raw_url).strip()
            stream_type = _normalize_stream_type(item.get("type") or item.get("format"), stream_url)
            is_embed = stream_type == "embed"
            is_direct = stream_type in {"mp4", "hls", "dash"}

            raw_headers: dict[str, Any] = dict(top_headers)
            if isinstance(item.get("headers"), dict):
                raw_headers.update(item["headers"])
            if _is_safe_http_url(item.get("referer")):
                raw_headers.setdefault("referer", str(item["referer"]).strip())
            clean_headers = sanitize_public_headers(raw_headers)

            item_subs = _normalize_subtitles(item.get("subtitles") or item.get("tracks"))
            _add_subtitles(item_subs)
            item_audio = _normalize_audio_tracks(item.get("audioTracks") or item.get("audio_tracks"))

            raw_audio = str(item.get("audio") or audio).strip().lower()
            src_audio: AudioMode | None = raw_audio if raw_audio in {"sub", "dub"} else audio  # type: ignore[assignment]

            needs_manifest_decode = bool(
                item.get("playlist_key")
                or item.get("playlistKey")
                or item.get("key")
                or (stream_type == "hls" and "flixcloud.cc" in urlparse(stream_url).netloc.lower())
            )
            download_obj = item.get("download")
            download_url: str | None = None
            if isinstance(download_obj, dict) and _is_safe_http_url(download_obj.get("url")):
                download_url = str(download_obj["url"]).strip()
            elif _is_safe_http_url(download_obj):
                download_url = str(download_obj).strip()

            embed_url = str(item["embed"]).strip() if _is_safe_http_url(item.get("embed")) else None
            server_name = _to_str(item.get("server") or item.get("serverName") or item.get("name")) or f"{provider} #{idx + 1}"

            sources.append(
                AnivexaStreamSource(
                    source_id=f"{provider}-{idx + 1}",
                    provider=provider,
                    server_name=server_name,
                    stream_url=stream_url,
                    stream_type=stream_type,
                    is_direct=is_direct,
                    is_embed=is_embed,
                    quality=_to_str(item.get("quality")),
                    audio=src_audio,
                    required_headers=clean_headers,
                    requires_referer="referer" in clean_headers,
                    needs_manifest_decode=needs_manifest_decode,
                    is_active=bool(item.get("isActive")),
                    priority=_to_int(item.get("priority")),
                    download_url=download_url,
                    embed_url=embed_url,
                    subtitles=item_subs,
                    audio_tracks=item_audio,
                )
            )

        # Fallback: if streams was empty but top-level stream_url exists, expose it.
        if not sources and _is_safe_http_url(raw.get("stream_url")):
            fallback_url = str(raw["stream_url"]).strip()
            fallback_type = _normalize_stream_type(None, fallback_url)
            sources.append(
                AnivexaStreamSource(
                    source_id=f"{provider}-1",
                    provider=provider,
                    server_name=_to_str(raw.get("server")) or provider,
                    stream_url=fallback_url,
                    stream_type=fallback_type,
                    is_direct=fallback_type in {"mp4", "hls", "dash"},
                    is_embed=fallback_type == "embed",
                    audio=audio,
                    is_active=True,
                    subtitles=top_subtitles,
                    audio_tracks=top_audio_tracks,
                )
            )

        sources.sort(key=lambda s: (1 if s.is_active else 0, s.priority or 0), reverse=True)

        failed_servers: list[AnivexaFailedServer] = []
        raw_failed = raw.get("failedServers")
        if isinstance(raw_failed, list):
            for entry in raw_failed:
                if not isinstance(entry, dict):
                    continue
                failed_servers.append(
                    AnivexaFailedServer(
                        name=_to_str(entry.get("name")) or "unknown",
                        type=_to_str(entry.get("type")),
                        error=_to_str(entry.get("error")) or "Failed to resolve server.",
                    )
                )

        intro = _normalize_skip(raw.get("intro"), start_val=raw.get("intro_start"), end_val=raw.get("intro_end"))
        outro = _normalize_skip(raw.get("outro"), start_val=raw.get("outro_start"), end_val=raw.get("outro_end"))

        ep_num = _to_float(raw.get("episode") or raw.get("ep"))

        return AnivexaWatchResponse(
            provider=provider,
            anilist_id=anilist_id,
            episode_id=episode_id,
            episode_number=ep_num,
            audio=audio,
            sources=sources,
            subtitles=merged_subtitles,
            audio_tracks=top_audio_tracks,
            intro=intro,
            outro=outro,
            failed_servers=failed_servers,
        )

    def clear_cache(self) -> None:
        self._cache.clear()
        with self._lock:
            self._health.clear()
