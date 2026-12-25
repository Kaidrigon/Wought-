"""Deterministic smart source selector foundation for AnyFilm providers.

Key guarantees:
- Deterministic ordering when no health information exists.
- Never silently changes the user's requested audio or subtitle language.
- Stops bounded fallback immediately on authorization/access-control failures.
- Skips invalid or expired URLs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

from .health import ProviderHealthTracker
from .schemas import StreamSource

_STREAM_TYPE_RANK: dict[str, int] = {
    "hls": 40,
    "dash": 30,
    "mp4": 20,
    "iframe": 10,
    "unknown": 0,
}

_QUALITY_RE = re.compile(r"(\d{3,4})\s*p", re.IGNORECASE)


def _quality_score(quality: str | None) -> int:
    if not quality:
        return 0
    low = quality.strip().lower()
    if "4k" in low or "2160" in low:
        return 2160
    if "2k" in low or "1440" in low:
        return 1440
    match = _QUALITY_RE.search(low)
    if match:
        return int(match.group(1))
    return 0


def _is_valid_http_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _is_expired(source: StreamSource, now: datetime) -> bool:
    if source.expires_at is None:
        return False
    expires = source.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires <= now


@dataclass(frozen=True)
class SelectionContext:
    """User preferences and constraints guiding deterministic source ranking."""

    preferred_language: str | None = None
    preferred_subtitle_language: str | None = None
    preferred_quality: str | None = None
    preferred_server_id: str | None = None
    allow_language_mismatch: bool = False
    auto_fallback: bool = False
    max_fallback_attempts: int = 2
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class SourceSelector:
    """Ranks normalized ``StreamSource`` candidates and selects bounded fallbacks."""

    def __init__(self, health_tracker: ProviderHealthTracker | None = None) -> None:
        self._health = health_tracker

    def is_eligible(self, source: StreamSource, ctx: SelectionContext) -> bool:
        """Filter out invalid URLs, expired sources, and unrequested language swaps."""
        if not _is_valid_http_url(source.stream_url):
            return False
        if _is_expired(source, ctx.now):
            return False

        if ctx.preferred_language and not ctx.allow_language_mismatch:
            req_lang = ctx.preferred_language.strip().lower()
            src_lang = (source.language or "").strip().lower()
            audio_langs = {a.language.strip().lower() for a in source.audio_tracks}
            # Allow only when the source matches the requested language or carries no language tag.
            if src_lang and src_lang != req_lang and req_lang not in audio_langs:
                return False

        return True

    def _score_key(
        self,
        source: StreamSource,
        ctx: SelectionContext,
    ) -> tuple[int, int, int, int, int, int, int, int, str]:
        """Deterministic tuple key (higher numeric values sort earlier, then source_id asc)."""
        # 1. Preferred server bonus.
        preferred_server = (
            1
            if ctx.preferred_server_id and source.source_id == ctx.preferred_server_id
            else 0
        )

        # 2. Health penalty/bonus (all zeros when no tracker/data exists).
        not_cooling = 1
        success_bonus = 0
        failure_penalty = 0
        if self._health is not None:
            if self._health.is_source_cooling_down(source.provider_id, source.source_id):
                not_cooling = 0
            success_bonus = min(
                self._health.get_source_success_count(source.provider_id, source.source_id),
                15,
            )
            failure_penalty = min(
                self._health.get_source_failure_count(source.provider_id, source.source_id),
                10,
            )

        # 3. Exact language match preference.
        lang_match = 0
        if ctx.preferred_language:
            req_lang = ctx.preferred_language.strip().lower()
            if (source.language or "").strip().lower() == req_lang:
                lang_match = 2
            elif req_lang in {a.language.strip().lower() for a in source.audio_tracks}:
                lang_match = 1

        # 4. Subtitle availability / match.
        sub_match = 0
        if ctx.preferred_subtitle_language:
            req_sub = ctx.preferred_subtitle_language.strip().lower()
            if any(s.language.strip().lower() == req_sub for s in source.subtitles):
                sub_match = 2
            elif source.subtitles:
                sub_match = 1
        elif source.subtitles:
            sub_match = 1

        # 5. Stream type rank (HLS preferred over DASH/MP4/iframe).
        type_rank = _STREAM_TYPE_RANK.get(source.stream_type, 0)

        # 6. Quality preference (closest to preferred_quality, else highest numeric height).
        q_val = _quality_score(source.quality)
        if ctx.preferred_quality:
            target_q = _quality_score(ctx.preferred_quality)
            if target_q > 0 and q_val > 0:
                quality_rank = -abs(q_val - target_q)
            else:
                quality_rank = q_val
        else:
            quality_rank = q_val

        # Deterministic final tie-breaker: invert source_id comparison via separate sort.
        return (
            preferred_server,
            not_cooling,
            lang_match,
            sub_match,
            type_rank,
            quality_rank,
            success_bonus - failure_penalty,
            0 if source.requires_proxy else 1,
            "",
        )

    def rank(
        self,
        sources: list[StreamSource],
        ctx: SelectionContext | None = None,
    ) -> list[StreamSource]:
        """Return eligible sources sorted deterministically from best to worst."""
        context = ctx or SelectionContext()
        eligible = [src for src in sources if self.is_eligible(src, context)]
        # Stable deterministic sort: source_id ascending first, then descending score tuple.
        by_id = sorted(eligible, key=lambda s: s.source_id)
        return sorted(by_id, key=lambda s: self._score_key(s, context), reverse=True)

    def select_best(
        self,
        sources: list[StreamSource],
        ctx: SelectionContext | None = None,
    ) -> StreamSource | None:
        ranked = self.rank(sources, ctx)
        return ranked[0] if ranked else None

    def next_fallback(
        self,
        ranked_sources: list[StreamSource],
        *,
        failed_source_ids: set[str],
        ctx: SelectionContext,
        is_access_error: bool = False,
    ) -> StreamSource | None:
        """Return the next eligible fallback source within bounded attempt limits.

        Never retries on authorization/access-control failures (e.g., 401/403).
        """
        if not ctx.auto_fallback:
            return None
        if is_access_error:
            return None
        if len(failed_source_ids) > max(0, ctx.max_fallback_attempts):
            return None

        for source in ranked_sources:
            if source.source_id in failed_source_ids:
                continue
            if not self.is_eligible(source, ctx):
                continue
            return source
        return None
