"""Pure normalization helpers converting AniFam upstream JSON models to Wought+ schemas."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from ..schemas import (
    AudioTrack,
    EpisodeItem,
    MediaDetails,
    MediaItem,
    MediaType,
    SkipTimestamps,
    StreamSource,
    StreamType,
    SubtitleTrack,
    sanitize_public_headers,
)
from .config import ANIFAM_BASE_URL, infer_fallback_media_headers
from .models import (
    AniFamAnimeDetail,
    AniFamAnimeItem,
    AniFamEpisodeItem,
    AniFamPlaySource,
    AniFamSkipInfo,
    AniFamSubtitle,
    InternalStreamSource,
)

_PROVIDER_ID = "anifam"
_SUBTITLE_UPLOADER_RE = re.compile(r"\s*\(subtitled by[^)]*\)", re.IGNORECASE)


def full_anifam_url(raw: str | None, base_url: str = ANIFAM_BASE_URL) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    return f"{base_url.rstrip('/')}/{cleaned.lstrip('/')}"


def _parse_bool_flag(value: object, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    return default


def _media_type_from_anifam(raw_type: str | None) -> MediaType:
    if raw_type and raw_type.strip().lower() == "movie":
        return "movie"
    return "anime"


def _available_languages(sub_count: int | None, dub_count: int | None) -> list[str]:
    langs: list[str] = []
    if (sub_count or 0) > 0:
        langs.append("sub")
    if (dub_count or 0) > 0:
        langs.append("dub")
    return langs


def parse_anime_item(item: AniFamAnimeItem, *, base_url: str = ANIFAM_BASE_URL) -> MediaItem:
    title = (item.title or item.name or item.title_jp or item.title_romaji or f"Anime #{item.id}").strip()
    rating = round(float(item.score), 2) if item.score is not None and item.score > 0 else None
    poster = full_anifam_url(item.poster, base_url)
    backdrop = full_anifam_url(item.banner, base_url) or poster
    genres = [g for g in (item.type, item.status) if g and g.strip()]

    return MediaItem(
        provider_id=_PROVIDER_ID,
        external_id=str(item.id),
        title=title,
        media_type=_media_type_from_anifam(item.type),
        poster=poster,
        backdrop=backdrop,
        description=item.synopsis,
        rating=rating,
        genres=genres,
        available_languages=_available_languages(item.sub, item.dub),
    )


def parse_anime_detail(detail: AniFamAnimeDetail, *, base_url: str = ANIFAM_BASE_URL) -> MediaDetails:
    title = (detail.title or detail.title_jp or detail.title_romaji or f"Anime #{detail.id}").strip()
    rating = round(float(detail.score), 2) if detail.score is not None and detail.score > 0 else None
    poster = full_anifam_url(detail.poster, base_url)
    backdrop = full_anifam_url(detail.banner, base_url) or poster
    genres = [g.name for g in detail.genres if g.name]

    return MediaDetails(
        provider_id=_PROVIDER_ID,
        external_id=str(detail.id),
        title=title,
        media_type=_media_type_from_anifam(detail.type),
        poster=poster,
        backdrop=backdrop,
        description=detail.synopsis,
        rating=rating,
        genres=genres,
        available_languages=_available_languages(detail.sub, detail.dub),
        total_seasons=len(detail.seasons) if detail.seasons else 1,
        total_episodes=detail.eps,
        status=detail.status,
    )


def parse_episode_item(ep: AniFamEpisodeItem) -> EpisodeItem:
    ep_num = int(ep.number) if ep.number is not None else 1
    has_sub = _parse_bool_flag(ep.has_sub, default=True)
    has_dub = _parse_bool_flag(ep.has_dub, default=False)
    langs: list[str] = []
    if has_sub:
        langs.append("sub")
    if has_dub:
        langs.append("dub")

    is_filler = _parse_bool_flag(ep.is_filler, default=False) if ep.is_filler is not None else None

    return EpisodeItem(
        external_id=str(ep.id),
        season_number=1,
        episode_number=ep_num,
        title=ep.title or f"Episode {ep_num}",
        is_filler=is_filler,
        available_languages=langs,
    )


def _detect_subtitle_format(url: str) -> str:
    path = urlparse(url).path.lower()
    if path.endswith(".vtt"):
        return "vtt"
    if path.endswith(".srt"):
        return "srt"
    if path.endswith(".ass"):
        return "ass"
    if path.endswith(".ssa"):
        return "ssa"
    return "unknown"


def _clean_subtitle_label(sub: AniFamSubtitle) -> str:
    if sub.label and sub.label.strip():
        cleaned = _SUBTITLE_UPLOADER_RE.sub("", sub.label.strip()).strip()
        if cleaned:
            return cleaned
    if sub.lang and sub.lang.strip().lower() == "en":
        return "English"
    if sub.lang and sub.lang.strip():
        return sub.lang.strip().upper()
    return "Unknown"


def parse_subtitle(sub: AniFamSubtitle) -> SubtitleTrack | None:
    if not sub.url or not sub.url.strip():
        return None
    url = sub.url.strip()
    if not url.startswith(("http://", "https://")):
        return None
    lang = (sub.lang or "").strip().lower() or _clean_subtitle_label(sub).lower()
    return SubtitleTrack(
        language=lang,
        label=_clean_subtitle_label(sub),
        format=_detect_subtitle_format(url),  # type: ignore[arg-type]
        url=url,
        is_default=bool(sub.default),
    )


def deduplicate_subtitles(tracks: list[SubtitleTrack]) -> list[SubtitleTrack]:
    seen_urls: set[str] = set()
    result: list[SubtitleTrack] = []
    for track in tracks:
        if not track.url:
            continue
        norm = track.url.strip().lower()
        if norm in seen_urls:
            continue
        seen_urls.add(norm)
        result.append(track)
    return result


def parse_skip_timestamps(skip: AniFamSkipInfo | None) -> SkipTimestamps | None:
    if skip is None:
        return None

    def _valid_pair(pair: list[int] | None) -> tuple[int | None, int | None]:
        if not pair or len(pair) < 2:
            return None, None
        start, end = int(pair[0]), int(pair[1])
        if start < 0 or end <= start:
            return None, None
        return start, end

    intro_s, intro_e = _valid_pair(skip.intro)
    outro_s, outro_e = _valid_pair(skip.outro)
    if intro_s is None and outro_s is None:
        return None
    return SkipTimestamps(
        intro_start=intro_s,
        intro_end=intro_e,
        outro_start=outro_s,
        outro_end=outro_e,
    )


def _infer_stream_type(raw_kind: str | None, url: str) -> StreamType:
    kind = (raw_kind or "").strip().lower()
    if kind in ("hls", "dash", "mp4", "iframe"):
        return kind  # type: ignore[return-value]
    path = urlparse(url).path.lower()
    if path.endswith(".m3u8"):
        return "hls"
    if path.endswith(".mpd"):
        return "dash"
    if path.endswith(".mp4"):
        return "mp4"
    return "unknown"


def _highest_quality_label(source: AniFamPlaySource) -> str | None:
    heights = [q.height for q in source.qualities if q.height and q.height > 0]
    if not heights:
        return None
    return f"{max(heights)}p"


def build_source_id(source: AniFamPlaySource, index: int) -> str:
    if source.server_id is not None:
        return f"anifam_srv_{source.server_id}"
    slug = re.sub(r"[^a-z0-9]+", "_", (source.server or f"src_{index}").lower()).strip("_")
    return f"anifam_{slug or f'src_{index}'}"


def parse_stream_source(
    source: AniFamPlaySource,
    *,
    index: int,
    requested_track: str,
    available_tracks: list[str] | None = None,
) -> tuple[StreamSource, InternalStreamSource] | None:
    """Parse one AniFam source into (public_schema, internal_server_record).

    The internal record retains ALL upstream headers (for Phase 4's server-side
    proxy); the public schema exposes only allowlisted non-credential headers.
    """
    raw_url = (source.url or "").strip()
    if not raw_url or not raw_url.startswith(("http://", "https://")):
        return None

    stream_type = _infer_stream_type(source.kind, raw_url)
    source_id = build_source_id(source, index)
    server_name = (source.server or f"Server {index + 1}").strip()

    # Preserve explicit upstream media_headers internally; fall back to known domain defaults
    # only when upstream omits media_headers on non-iframe streams.
    internal_headers: dict[str, str] = {}
    if source.media_headers:
        internal_headers.update({str(k): str(v) for k, v in source.media_headers.items()})
    elif stream_type != "iframe":
        internal_headers.update(infer_fallback_media_headers(raw_url))

    subtitles = deduplicate_subtitles(
        [s for raw in source.subtitles if (s := parse_subtitle(raw)) is not None]
    )
    skip = parse_skip_timestamps(source.skip)

    audio_tracks: list[AudioTrack] = []
    seen_langs: set[str] = set()
    for t in [requested_track, *(available_tracks or [])]:
        norm = t.strip().lower()
        if not norm or norm in seen_langs:
            continue
        seen_langs.add(norm)
        audio_tracks.append(
            AudioTrack(
                language=norm,
                label="Japanese (Sub)" if norm == "sub" else ("English (Dub)" if norm == "dub" else norm.upper()),
                is_default=(norm == requested_track.lower()),
            )
        )

    # Any non-iframe AniFam stream requires server-side header forwarding (verified HTTP 403 in Phase 0).
    requires_proxy = stream_type != "iframe"

    public_source = StreamSource(
        source_id=source_id,
        provider_id=_PROVIDER_ID,
        server_name=server_name,
        stream_url=raw_url,
        stream_type=stream_type,
        quality=_highest_quality_label(source),
        language=requested_track.lower(),
        audio_tracks=audio_tracks,
        subtitles=subtitles,
        required_headers=sanitize_public_headers(internal_headers),
        requires_proxy=requires_proxy,
        skip=skip,
    )

    internal_source = InternalStreamSource(
        source_id=source_id,
        stream_url=raw_url,
        stream_type=stream_type,
        server_name=server_name,
        upstream_headers=internal_headers,
        server_id=source.server_id,
        language=requested_track.lower(),
    )

    return public_source, internal_source
