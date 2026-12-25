"""Normalizers mapping Castle JSON payloads into shared AnyFilm schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..schemas import (
    AudioTrack,
    EpisodeItem,
    MediaDetails,
    MediaItem,
    MediaType,
    SeasonItem,
    SubtitleTrack,
)

_PROVIDER_ID = "castle"


def parse_media_type(raw_movie_type: Any) -> MediaType:
    """Match Castle's movieType codes (5=anime, 1/3=tv, else movie)."""
    try:
        code = int(raw_movie_type)
    except (TypeError, ValueError):
        return "movie"
    if code == 5:
        return "anime"
    if code in (1, 3):
        return "tv"
    return "movie"


def _parse_year(publish_time: Any) -> int | None:
    try:
        ms = int(publish_time)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).year
    except (OverflowError, OSError, ValueError):
        return None


def _parse_genres(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, list):
        return []
    genres: list[str] = []
    for tag in raw_tags:
        if isinstance(tag, dict):
            name = str(tag.get("name") or "").strip()
        else:
            name = str(tag or "").strip()
        if name:
            genres.append(name)
    return genres


def _parse_languages(item: dict[str, Any]) -> list[str]:
    raw = item.get("languages")
    if not isinstance(raw, list):
        return []
    return [str(lang).strip() for lang in raw if str(lang or "").strip()]


def _extract_item_id(item: dict[str, Any]) -> str | None:
    for key in ("movieId", "id", "redirectId"):
        val = item.get(key)
        if val is not None:
            s = str(val).strip()
            if s and s not in ("0", "null", "None"):
                return s
    return None


def _parse_float(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 1) if num > 0 else None


def parse_media_item(item: dict[str, Any]) -> MediaItem | None:
    external_id = _extract_item_id(item)
    title = str(item.get("title") or item.get("name") or "").strip()
    if not external_id or not title:
        return None

    poster = str(item.get("coverVerticalImage") or item.get("coverImage") or "").strip() or None
    backdrop = str(item.get("coverHorizontalImage") or item.get("backgroundImage") or "").strip() or poster
    description = str(item.get("briefIntroduction") or item.get("introduction") or "").strip() or None

    return MediaItem(
        provider_id=_PROVIDER_ID,
        external_id=external_id,
        title=title,
        media_type=parse_media_type(item.get("movieType")),
        poster=poster,
        backdrop=backdrop,
        description=description,
        release_year=_parse_year(item.get("publishTime")),
        rating=_parse_float(item.get("score")),
        genres=_parse_genres(item.get("tags")),
        available_languages=_parse_languages(item),
    )


def parse_episode_item(raw_ep: dict[str, Any], *, season_number: int = 1, fallback_thumb: str | None = None) -> EpisodeItem | None:
    ep_id = str(raw_ep.get("id") or "").strip()
    if not ep_id:
        return None
    try:
        ep_num = int(raw_ep.get("number") or 1)
    except (TypeError, ValueError):
        ep_num = 1
    tracks = raw_ep.get("tracks") or []
    langs = [
        str(t.get("languageName")).strip()
        for t in tracks
        if isinstance(t, dict) and str(t.get("languageName") or "").strip()
    ]
    return EpisodeItem(
        external_id=ep_id,
        season_number=season_number,
        episode_number=ep_num,
        title=str(raw_ep.get("title") or f"Episode {ep_num}").strip(),
        thumbnail=str(raw_ep.get("coverImage") or fallback_thumb or "").strip() or None,
        available_languages=langs,
    )


def parse_media_details(data: dict[str, Any], *, fallback_id: str) -> MediaDetails | None:
    external_id = str(data.get("id") or fallback_id).strip()
    title = str(data.get("title") or data.get("name") or "").strip()
    if not external_id or not title:
        return None

    poster = str(data.get("coverVerticalImage") or data.get("coverImage") or "").strip() or None
    backdrop = str(data.get("coverHorizontalImage") or "").strip() or poster
    description = str(data.get("briefIntroduction") or data.get("introduction") or "").strip() or None

    raw_episodes = data.get("episodes") or []
    parsed_episodes: list[EpisodeItem] = []
    for raw_ep in raw_episodes:
        if isinstance(raw_ep, dict):
            ep = parse_episode_item(raw_ep, season_number=1, fallback_thumb=backdrop)
            if ep is not None:
                parsed_episodes.append(ep)

    raw_seasons = data.get("seasons") or []
    seasons: list[SeasonItem] = []
    if isinstance(raw_seasons, list) and raw_seasons:
        for idx, raw_season in enumerate(raw_seasons):
            if not isinstance(raw_season, dict):
                continue
            try:
                s_num = int(raw_season.get("number") or (idx + 1))
            except (TypeError, ValueError):
                s_num = idx + 1
            s_movie_id = str(raw_season.get("movieId") or "").strip()
            s_eps = parsed_episodes if (s_movie_id == external_id or (idx == 0 and not seasons and parsed_episodes)) else []
            seasons.append(
                SeasonItem(
                    season_number=s_num,
                    name=f"Season {s_num}",
                    episodes=s_eps,
                )
            )
    elif parsed_episodes:
        seasons.append(SeasonItem(season_number=1, name="Season 1", episodes=parsed_episodes))

    return MediaDetails(
        provider_id=_PROVIDER_ID,
        external_id=external_id,
        title=title,
        media_type=parse_media_type(data.get("movieType")),
        poster=poster,
        backdrop=backdrop,
        description=description,
        release_year=_parse_year(data.get("publishTime")),
        rating=_parse_float(data.get("score")),
        genres=_parse_genres(data.get("tags")),
        available_languages=_parse_languages(data),
        total_seasons=len(seasons) if seasons else 1,
        total_episodes=len(parsed_episodes) if parsed_episodes else None,
        seasons=seasons,
    )


def parse_audio_tracks(raw_ep: dict[str, Any] | None) -> list[AudioTrack]:
    if not raw_ep:
        return []
    raw_tracks = raw_ep.get("tracks") or []
    out: list[AudioTrack] = []
    for idx, tr in enumerate(raw_tracks):
        if not isinstance(tr, dict):
            continue
        name = str(tr.get("languageName") or "").strip()
        if not name:
            continue
        out.append(
            AudioTrack(
                language=name.lower(),
                label=name,
                is_default=idx == 0,
            )
        )
    return out


def parse_subtitles(raw_subs: Any) -> list[SubtitleTrack]:
    if not isinstance(raw_subs, list):
        return []
    out: list[SubtitleTrack] = []
    for idx, sub in enumerate(raw_subs):
        if not isinstance(sub, dict):
            continue
        url = str(sub.get("url") or "").strip()
        if not url:
            continue
        title = str(sub.get("title") or "English").strip()
        fmt = "vtt" if url.lower().split("?", 1)[0].endswith(".vtt") else "unknown"
        out.append(
            SubtitleTrack(
                language=title.lower(),
                label=title,
                format=fmt,
                url=url,
                is_default=idx == 0,
            )
        )
    return out
