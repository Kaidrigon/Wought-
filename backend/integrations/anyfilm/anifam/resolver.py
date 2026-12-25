"""Multi-server AniFam playback resolver.

Preserves all direct and resolved server variants independently, merges
subtitles from the alternate track without changing the requested audio
language, and separates public response schemas from internal proxy headers.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from ..exceptions import UpstreamAccessError, UpstreamError
from ..schemas import SkipTimestamps, StreamSource, SubtitleTrack
from .client import AniFamClient
from .config import AniFamConfig
from .models import AniFamPlaySource, InternalStreamSource
from .parser import (
    deduplicate_subtitles,
    parse_skip_timestamps,
    parse_stream_source,
    parse_subtitle,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedPlaybackBundle:
    """Internal result holding both sanitized public sources and server-side records."""

    public_sources: list[StreamSource]
    internal_sources: dict[str, InternalStreamSource] = field(default_factory=dict)
    merged_subtitles: list[SubtitleTrack] = field(default_factory=list)
    skip: SkipTimestamps | None = None
    available_tracks: list[str] = field(default_factory=list)


def _parse_server_id_filter(server_id: str | None) -> int | None:
    if not server_id or not server_id.strip():
        return None
    raw = server_id.strip()
    if raw.isdigit():
        return int(raw)
    match = re.search(r"(\d+)$", raw)
    return int(match.group(1)) if match else None


class AniFamResolver:
    """Resolves AniFam episode sources without hardcoding a single server."""

    def __init__(self, client: AniFamClient, config: AniFamConfig) -> None:
        self._client = client
        self._config = config

    async def resolve_episode(
        self,
        episode_id: int,
        *,
        track: str = "sub",
        requested_server_id: str | None = None,
    ) -> ResolvedPlaybackBundle:
        normalized_track = track.strip().lower()
        if normalized_track not in ("sub", "dub"):
            normalized_track = "sub"

        play_resp = await self._client.play_episode(episode_id, track=normalized_track)
        available_tracks = [t.strip().lower() for t in play_resp.tracks if t and t.strip()]
        target_srv_int = _parse_server_id_filter(requested_server_id)

        public_sources: list[StreamSource] = []
        internal_sources: dict[str, InternalStreamSource] = {}
        collected_subs: list[SubtitleTrack] = []
        skip_info: SkipTimestamps | None = None
        seen_source_ids: set[str] = set()

        def _register(raw_src: AniFamPlaySource, idx: int) -> None:
            nonlocal skip_info
            parsed = parse_stream_source(
                raw_src,
                index=idx,
                requested_track=normalized_track,
                available_tracks=available_tracks,
            )
            if parsed is None:
                return
            pub, internal = parsed
            if pub.source_id in seen_source_ids:
                return
            seen_source_ids.add(pub.source_id)
            public_sources.append(pub)
            internal_sources[internal.source_id] = internal
            collected_subs.extend(pub.subtitles)
            if skip_info is None and pub.skip is not None:
                skip_info = pub.skip

        # Track servers eligible for /resolve (bounded fan-out).
        resolvable_candidates: list[AniFamPlaySource] = []
        for idx, raw_src in enumerate(play_resp.sources):
            kind = (raw_src.kind or "").strip().lower()
            has_direct_stream = kind in ("hls", "dash", "mp4") and bool(raw_src.url)

            if target_srv_int is not None:
                if raw_src.server_id == target_srv_int:
                    if has_direct_stream:
                        _register(raw_src, idx)
                    else:
                        resolvable_candidates.append(raw_src)
                continue

            if has_direct_stream:
                _register(raw_src, idx)
            if raw_src.server_id is not None and not has_direct_stream:
                resolvable_candidates.append(raw_src)

        # Resolve iframe/unresolved servers (bounded, never aggressively retrying access errors).
        to_resolve = resolvable_candidates[: max(0, self._config.max_resolve_servers)]
        for offset, candidate in enumerate(to_resolve):
            if candidate.server_id is None:
                continue
            try:
                resolved = await self._client.resolve_source(
                    episode_id,
                    server_id=candidate.server_id,
                    track=normalized_track,
                )
                # Ensure server metadata stays attached even if /resolve omits it.
                merged = resolved.model_copy(
                    update={
                        "server_id": resolved.server_id if resolved.server_id is not None else candidate.server_id,
                        "server": resolved.server or candidate.server,
                    }
                )
                if merged.url:
                    _register(merged, len(play_resp.sources) + offset)
                else:
                    # Keep original iframe entry only if /resolve returned no URL.
                    _register(candidate, len(play_resp.sources) + offset)
            except UpstreamAccessError:
                # Never hammer remaining servers after an upstream 401/403 denial.
                logger.warning(
                    "Stopping AniFam server resolution after access denial: episode_id=%s server_id=%s",
                    episode_id,
                    candidate.server_id,
                )
                break
            except UpstreamError as exc:
                logger.info(
                    "AniFam /resolve failed for server_id=%s: %s",
                    candidate.server_id,
                    exc.code,
                )
                # Preserve the original iframe metadata as a distinct fallback entry.
                if candidate.url:
                    _register(candidate, len(play_resp.sources) + offset)

        # If caller explicitly asked for a server ID not present in /play, try /resolve once.
        if target_srv_int is not None and not public_sources:
            resolved = await self._client.resolve_source(
                episode_id,
                server_id=target_srv_int,
                track=normalized_track,
            )
            merged = resolved.model_copy(
                update={
                    "server_id": resolved.server_id if resolved.server_id is not None else target_srv_int,
                }
            )
            _register(merged, 0)

        # Optionally merge subtitle tracks from the alternate audio track (sub <-> dub)
        # without altering requested stream audio language.
        alt_track = "dub" if normalized_track == "sub" else "sub"
        if not available_tracks or alt_track in available_tracks:
            try:
                alt_play = await self._client.play_episode(episode_id, track=alt_track)
                for src in alt_play.sources:
                    for raw_sub in src.subtitles:
                        parsed_sub = parse_subtitle(raw_sub)
                        if parsed_sub is not None:
                            collected_subs.append(parsed_sub)
                    if skip_info is None and src.skip is not None:
                        skip_info = parse_skip_timestamps(src.skip)
            except (UpstreamAccessError, UpstreamError):
                # Alternate track is strictly best-effort for extra subtitles.
                pass

        return ResolvedPlaybackBundle(
            public_sources=public_sources,
            internal_sources=internal_sources,
            merged_subtitles=deduplicate_subtitles(collected_subs),
            skip=skip_info,
            available_tracks=available_tracks,
        )
