"""Normalizers mapping MovieBox JSON responses into shared AnyFilm schemas."""

from __future__ import annotations

import re
from typing import Any

from ..schemas import (
    EpisodeItem,
    MediaDetails,
    MediaItem,
    MediaType,
    SeasonItem,
    StreamSource,
)
from .config import MOVIEBOX_PLACEHOLDER_MARKERS
from .models import CodecClass, MovieBoxInternalSource

_PROVIDER_ID = "moviebox"
_YEAR_RE = re.compile(r"^(\d{4})")
_RES_RE = re.compile(r"(\d{3,4})")
_MAX_GENERATED_EPISODES = 2000

_H264_MARKERS: tuple[str, ...] = ("h264", "h.264", "avc1", "avc", "x264")
_HEVC_MARKERS: tuple[str, ...] = ("h265", "h.265", "hevc", "hev1", "hvc1", "x265")
_CODEC_FIELD_NAMES: tuple[str, ...] = ("codecName", "codec", "videoCodec", "vcodec", "encoding")
_CODEC_RANK: dict[CodecClass, int] = {
    "h264": 0,
    "unknown": 1,
    "hevc": 2,
}


def _match_codec_text(value: str) -> CodecClass:
    low = value.strip().lower()
    if not low:
        return "unknown"
    if any(marker in low for marker in _HEVC_MARKERS):
        return "hevc"
    if any(marker in low for marker in _H264_MARKERS):
        return "h264"
    return "unknown"


def classify_stream_codec(resource: dict[str, Any], url: str) -> CodecClass:
    """Classify a stream conservatively as ``h264``, ``hevc``, or ``unknown``.

    Checks explicit structured codec metadata first, then conservative URL /
    filename tokens. Never guesses ``h264`` merely because HEVC markers are absent.
    """
    for field in _CODEC_FIELD_NAMES:
        raw_val = resource.get(field)
        if isinstance(raw_val, str) and raw_val.strip():
            detected = _match_codec_text(raw_val)
            if detected != "unknown":
                return detected

    url_detected = _match_codec_text(url)
    if url_detected != "unknown":
        return url_detected

    return "unknown"


def _make_unique_source_id(base_id: str, codec: CodecClass, used_ids: set[str]) -> str:
    candidate = base_id
    if candidate in used_ids and codec != "unknown":
        candidate = f"{base_id}_{codec}"
    suffix = 2
    while candidate in used_ids:
        candidate = f"{base_id}_{suffix}"
        suffix += 1
    used_ids.add(candidate)
    return candidate


def is_placeholder_url(url: str | None) -> bool:
    """Reject known 23-second anti-piracy trap / placeholder URLs."""
    if not url or not url.strip():
        return True
    lower = url.strip().lower()
    return any(marker in lower for marker in MOVIEBOX_PLACEHOLDER_MARKERS)


def _media_type(subject_type: Any) -> MediaType:
    try:
        code = int(subject_type)
    except (TypeError, ValueError):
        return "movie"
    return "tv" if code == 2 else "movie"


def _parse_year(raw_date: Any) -> int | None:
    text = str(raw_date or "").strip()
    match = _YEAR_RE.match(text)
    if not match:
        return None
    year = int(match.group(1))
    return year if 1880 < year < 2100 else None


def _parse_float(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 1) if num > 0 else None


def _parse_resolution_num(raw_res: Any) -> int:
    match = _RES_RE.search(str(raw_res or ""))
    return int(match.group(1)) if match else 0


def parse_media_item(item: dict[str, Any]) -> MediaItem | None:
    subject_id = str(item.get("subjectId") or item.get("id") or "").strip()
    title = str(item.get("title") or item.get("name") or "").strip()
    if not subject_id or not title:
        return None

    cover = item.get("cover") if isinstance(item.get("cover"), dict) else {}
    poster = str(cover.get("url") or item.get("poster") or "").strip() or None
    genre_raw = item.get("genre")
    genres: list[str] = []
    if isinstance(genre_raw, list):
        genres = [str(g).strip() for g in genre_raw if str(g or "").strip()]
    elif isinstance(genre_raw, str) and genre_raw.strip():
        genres = [g.strip() for g in genre_raw.split(",") if g.strip()]

    return MediaItem(
        provider_id=_PROVIDER_ID,
        external_id=subject_id,
        title=title,
        media_type=_media_type(item.get("subjectType")),
        poster=poster,
        backdrop=poster,
        description=str(item.get("description") or "").strip() or None,
        release_year=_parse_year(item.get("releaseDate")),
        rating=_parse_float(item.get("imdbRatingValue")),
        genres=genres,
    )


def parse_media_details(
    detail_data: dict[str, Any],
    *,
    fallback_id: str,
    season_data: dict[str, Any] | None = None,
) -> MediaDetails | None:
    subject = detail_data.get("subject") if isinstance(detail_data.get("subject"), dict) else detail_data
    base = parse_media_item(subject)
    if base is None:
        return None

    seasons: list[SeasonItem] = []
    raw_seasons = (season_data or {}).get("seasons") or []
    total_eps = 0
    for idx, raw_s in enumerate(raw_seasons):
        if not isinstance(raw_s, dict):
            continue
        try:
            s_num = int(raw_s.get("se") or raw_s.get("season") or (idx + 1))
        except (TypeError, ValueError):
            s_num = idx + 1
        if s_num < 0:
            s_num = idx + 1

        eps: list[EpisodeItem] = []
        seen_ep_nums: set[int] = set()

        for pool_key in ("allEp", "epList", "episodeList", "episodes", "list", "items"):
            pool = raw_s.get(pool_key)
            if not pool:
                continue
            if isinstance(pool, str):
                for part in pool.split(","):
                    part = part.strip()
                    if not part.isdigit():
                        continue
                    ep_num = int(part)
                    if 0 < ep_num <= _MAX_GENERATED_EPISODES and ep_num not in seen_ep_nums:
                        seen_ep_nums.add(ep_num)
                        eps.append(
                            EpisodeItem(
                                external_id=f"{fallback_id}_s{s_num}e{ep_num}",
                                season_number=s_num,
                                episode_number=ep_num,
                                title=f"Episode {ep_num}",
                            )
                        )
            elif isinstance(pool, list):
                for entry in pool:
                    ep_num: int | None = None
                    ep_title: str | None = None
                    if isinstance(entry, dict):
                        raw_en = entry.get("ep") or entry.get("episodeNumber") or entry.get("episode_number")
                        try:
                            ep_num = int(raw_en) if raw_en is not None else None
                        except (TypeError, ValueError):
                            ep_num = None
                        raw_t = entry.get("title")
                        ep_title = str(raw_t).strip() or None if raw_t else None
                    elif isinstance(entry, (int, str)) and str(entry).strip().isdigit():
                        ep_num = int(str(entry).strip())
                    if ep_num is not None and 0 < ep_num <= _MAX_GENERATED_EPISODES and ep_num not in seen_ep_nums:
                        seen_ep_nums.add(ep_num)
                        eps.append(
                            EpisodeItem(
                                external_id=f"{fallback_id}_s{s_num}e{ep_num}",
                                season_number=s_num,
                                episode_number=ep_num,
                                title=ep_title or f"Episode {ep_num}",
                            )
                        )
            if eps:
                eps.sort(key=lambda e: e.episode_number)
                break

        if not eps:
            try:
                max_ep = int(raw_s.get("maxEp") or raw_s.get("max_ep") or raw_s.get("episodeCount") or 0)
            except (TypeError, ValueError):
                max_ep = 0
            max_ep = max(0, min(max_ep, _MAX_GENERATED_EPISODES))
            eps = [
                EpisodeItem(
                    external_id=f"{fallback_id}_s{s_num}e{ep_num}",
                    season_number=s_num,
                    episode_number=ep_num,
                    title=f"Episode {ep_num}",
                )
                for ep_num in range(1, max_ep + 1)
            ]

        total_eps += len(eps)
        seasons.append(SeasonItem(season_number=s_num, name=f"Season {s_num}", episodes=eps))

    return MediaDetails(
        **base.model_dump(),
        total_seasons=len(seasons) if seasons else 1,
        total_episodes=total_eps if total_eps > 0 else None,
        seasons=seasons,
    )


def parse_tv_bff_resources(
    play_data: dict[str, Any],
) -> tuple[list[StreamSource], dict[str, MovieBoxInternalSource]]:
    """Extract only genuine non-placeholder full-length MP4 resources from TV BFF.

    Ranks candidates deterministically for browser compatibility:
    ``h264`` first, then ``unknown``, then ``hevc`` (kept as fallback when no
    browser-native stream exists), ordered highest resolution first within each group.
    """
    raw_resources = play_data.get("resources") or []
    if not isinstance(raw_resources, list):
        return [], {}

    candidates: list[tuple[int, int, StreamSource, MovieBoxInternalSource]] = []
    seen_urls: set[str] = set()
    used_source_ids: set[str] = set()

    for idx, res in enumerate(raw_resources):
        if not isinstance(res, dict):
            continue
        raw_url = res.get("url")
        if not isinstance(raw_url, str):
            continue
        url = raw_url.strip()
        if not url.startswith("https://") or is_placeholder_url(url) or url in seen_urls:
            continue
        # Reject short anti-piracy/preview clips (< 60s) when reported.
        try:
            duration = int(float(res.get("duration") or 0))
        except (TypeError, ValueError):
            duration = 0
        if 0 < duration < 60:
            continue

        seen_urls.add(url)
        res_label = str(res.get("resolution") or "").strip() or None
        res_num = _parse_resolution_num(res_label)
        codec = classify_stream_codec(res, url)
        base_id = f"moviebox_tv_{res_num or idx}"
        source_id = _make_unique_source_id(base_id, codec, used_source_ids)

        internal = MovieBoxInternalSource(
            source_id=source_id,
            upstream_url=url,
            upstream_headers={},
            codec=codec,
        )
        public = StreamSource(
            source_id=source_id,
            provider_id=_PROVIDER_ID,
            server_name="MovieBox",
            stream_url=url,
            stream_type="mp4",
            quality=res_label,
            required_headers={},
            requires_proxy=True,
        )
        candidates.append((_CODEC_RANK[codec], -res_num, public, internal))

    candidates.sort(key=lambda item: (item[0], item[1]))
    sources = [item[2] for item in candidates]
    internals = {item[2].source_id: item[3] for item in candidates}
    return sources, internals
