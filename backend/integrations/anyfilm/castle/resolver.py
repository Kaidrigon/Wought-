"""Stream resolver for Castle's ``getVideo2`` endpoint.

Safety rules enforced:
- NEVER implements ``expandPreviewPlaylistInMemory()`` or synthesizes segments
  past preview cutoffs.
- NEVER mutates signed CDN URLs (``Signature=`` / ``KeyName=`` / ``Expires=``).
- Preserves internal playback headers server-side inside ``CastleInternalSource``.
"""

from __future__ import annotations

from typing import Any

from ..exceptions import UpstreamError
from ..schemas import StreamSource
from .client import CastleClient
from .config import CASTLE_KNOWN_LANGUAGE_IDS, CASTLE_USER_AGENT
from .models import CastleInternalSource
from .parser import parse_audio_tracks, parse_subtitles

_PROVIDER_ID = "castle"


def _select_language_id(
    requested_language: str | None,
    raw_ep: dict[str, Any] | None,
) -> tuple[str | None, str | None]:
    """Return ``(language_id, display_language)`` matching track metadata."""
    tracks = (raw_ep or {}).get("tracks") or []
    valid_tracks = [t for t in tracks if isinstance(t, dict) and t.get("languageId")]

    if not requested_language or not requested_language.strip():
        if valid_tracks:
            first = valid_tracks[0]
            return str(first["languageId"]), str(first.get("languageName") or "").lower() or None
        return None, None

    req = requested_language.strip().lower()
    if req.isdigit():
        for tr in valid_tracks:
            if str(tr.get("languageId")) == req:
                return req, str(tr.get("languageName") or "").lower() or None
        return req, None

    # Friendly anime alias mapping (Castle stores explicit audio track names).
    aliases = [req]
    if req == "sub":
        aliases = ["japanese", "english"]
    elif req == "dub":
        aliases = ["english", "hindi"]

    for alias in aliases:
        for tr in valid_tracks:
            name = str(tr.get("languageName") or "").strip().lower()
            abbr = str(tr.get("abbreviate") or "").strip().lower()
            if name == alias or abbr == alias:
                return str(tr["languageId"]), name
        known = CASTLE_KNOWN_LANGUAGE_IDS.get(alias)
        if known and not valid_tracks:
            return known, alias

    # Fallback to first available track only if it matches requested alias; never silently swap unknown explicit languages.
    if req in ("sub", "dub") and valid_tracks:
        first = valid_tracks[0]
        return str(first["languageId"]), str(first.get("languageName") or "").lower() or None

    return CASTLE_KNOWN_LANGUAGE_IDS.get(req), req


def _resolve_target_season_data(
    detail_data: dict[str, Any],
    *,
    movie_id: str,
    season_number: int,
) -> tuple[str, dict[str, Any] | None]:
    seasons = detail_data.get("seasons") or []
    if isinstance(seasons, list) and seasons:
        for idx, season in enumerate(seasons):
            if not isinstance(season, dict):
                continue
            try:
                num = int(season.get("number") or (idx + 1))
            except (TypeError, ValueError):
                num = idx + 1
            if num == season_number:
                s_id = str(season.get("movieId") or movie_id).strip()
                return s_id, None if s_id != movie_id else detail_data
    return movie_id, detail_data


class CastleResolver:
    """Resolves Castle episodes into normalized public + internal stream objects."""

    def __init__(self, client: CastleClient) -> None:
        self._client = client

    async def resolve_stream(
        self,
        *,
        movie_id: str,
        season_number: int = 1,
        episode_number: int = 1,
        language: str | None = None,
    ) -> tuple[list[StreamSource], dict[str, CastleInternalSource], list, bool]:
        detail_resp = await self._client.get_detail(movie_id)
        detail_data = detail_resp.get("data")
        if not isinstance(detail_data, dict):
            raise UpstreamError("Castle media details were unavailable.", provider_id=_PROVIDER_ID)

        target_movie_id, target_data = _resolve_target_season_data(
            detail_data,
            movie_id=movie_id,
            season_number=season_number,
        )
        if target_data is None:
            s_resp = await self._client.get_detail(target_movie_id)
            target_data = s_resp.get("data") if isinstance(s_resp.get("data"), dict) else detail_data

        raw_episodes = target_data.get("episodes") or []
        chosen_ep: dict[str, Any] | None = None
        if isinstance(raw_episodes, list) and raw_episodes:
            for ep in raw_episodes:
                if isinstance(ep, dict):
                    try:
                        if int(ep.get("number") or 0) == episode_number:
                            chosen_ep = ep
                            break
                    except (TypeError, ValueError):
                        continue
            if chosen_ep is None and isinstance(raw_episodes[0], dict):
                chosen_ep = raw_episodes[0]

        episode_id = str((chosen_ep or {}).get("id") or target_movie_id).strip()
        lang_id, resolved_lang = _select_language_id(language, chosen_ep)

        vid_resp = await self._client.get_video_info(
            movie_id=target_movie_id,
            episode_id=episode_id,
            resolution="2",  # Verified 720p base (res=3 returned empty on live anime test)
            language_id=lang_id,
        )
        vid_data = vid_resp.get("data")
        if not isinstance(vid_data, dict):
            return [], {}, [], False

        video_url = str(vid_data.get("videoUrl") or "").strip()
        if not video_url:
            return [], {}, [], False

        is_preview = bool(vid_data.get("isPreview")) or ("index_preview" in video_url.lower())
        if is_preview:
            # Do NOT bypass or expand preview playlists; surface honestly with no full stream.
            return [], {}, [], True

        audio_tracks = parse_audio_tracks(chosen_ep)
        subtitles = parse_subtitles(vid_data.get("subtitles"))
        internal_headers = {"User-Agent": CASTLE_USER_AGENT}

        source_id = "castle_primary"
        internal = CastleInternalSource(
            source_id=source_id,
            upstream_url=video_url,
            upstream_headers=internal_headers,
            is_preview=False,
        )

        # Castle manifests & subtitles lack CORS headers; segments disguise MPEG-TS as image/jpeg.
        # Proxy all resources through Wought+'s SSRF-hardened proxy with empty public headers.
        public_source = StreamSource(
            source_id=source_id,
            provider_id=_PROVIDER_ID,
            server_name="Castle",
            stream_url=video_url,
            stream_type="hls",
            quality="720p",
            language=resolved_lang or language,
            audio_tracks=audio_tracks,
            subtitles=subtitles,
            required_headers={},
            requires_proxy=True,
        )

        return [public_source], {source_id: internal}, subtitles, False
