"""Unit tests for deterministic smart source selection and bounded fallback."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from integrations.anyfilm.health import ProviderHealthTracker
from integrations.anyfilm.schemas import AudioTrack, StreamSource, SubtitleTrack
from integrations.anyfilm.selector import SelectionContext, SourceSelector


def _make_source(
    source_id: str,
    *,
    stream_type: str = "hls",
    quality: str | None = "1080p",
    language: str | None = "sub",
    audio_langs: tuple[str, ...] = (),
    subs: tuple[str, ...] = (),
    url: str = "https://cdn.example/master.m3u8",
    requires_proxy: bool = True,
    expires_at: datetime | None = None,
) -> StreamSource:
    return StreamSource(
        source_id=source_id,
        provider_id="anifam",
        server_name=source_id,
        stream_url=url,
        stream_type=stream_type,
        quality=quality,
        language=language,
        audio_tracks=[AudioTrack(language=lang) for lang in audio_langs],
        subtitles=[SubtitleTrack(language=lang, format="vtt", url="https://sub.example/s.vtt") for lang in subs],
        requires_proxy=requires_proxy,
        expires_at=expires_at,
    )


class SourceSelectorTests(unittest.TestCase):
    def test_deterministic_when_no_health_info(self) -> None:
        selector = SourceSelector()
        s_b = _make_source("server_b", quality="720p")
        s_a = _make_source("server_a", quality="720p")
        s_c = _make_source("server_c", quality="1080p")

        first_run = [s.source_id for s in selector.rank([s_b, s_a, s_c])]
        second_run = [s.source_id for s in selector.rank([s_c, s_b, s_a])]
        self.assertEqual(first_run, ["server_c", "server_a", "server_b"])
        self.assertEqual(first_run, second_run)

    def test_filters_invalid_and_expired_urls(self) -> None:
        now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
        selector = SourceSelector()
        sources = [
            _make_source("bad_scheme", url="file:///etc/passwd"),
            _make_source("empty", url=""),
            _make_source("expired", expires_at=now - timedelta(seconds=1)),
            _make_source("valid", expires_at=now + timedelta(minutes=10)),
        ]
        ranked = selector.rank(sources, SelectionContext(now=now))
        self.assertEqual([s.source_id for s in ranked], ["valid"])

    def test_never_silently_changes_requested_language(self) -> None:
        selector = SourceSelector()
        sub_src = _make_source("sub_1", language="sub")
        dub_src = _make_source("dub_1", language="dub")

        ranked = selector.rank([sub_src], SelectionContext(preferred_language="dub"))
        self.assertEqual(ranked, [])

        ranked_match = selector.rank([sub_src, dub_src], SelectionContext(preferred_language="dub"))
        self.assertEqual([s.source_id for s in ranked_match], ["dub_1"])

    def test_cooling_down_source_ranked_below_healthy(self) -> None:
        tracker = ProviderHealthTracker(failure_threshold=2, cooldown_seconds=60.0)
        tracker.record_failure("anifam", source_id="s1")
        tracker.record_failure("anifam", source_id="s1")
        selector = SourceSelector(health_tracker=tracker)

        s1 = _make_source("s1", quality="1080p")
        s2 = _make_source("s2", quality="720p")
        ranked = selector.rank([s1, s2])
        self.assertEqual([s.source_id for s in ranked], ["s2", "s1"])

    def test_bounded_fallback_and_access_error_stop(self) -> None:
        selector = SourceSelector()
        ranked = [_make_source("s1"), _make_source("s2"), _make_source("s3")]

        # Disabled auto_fallback -> None.
        self.assertIsNone(
            selector.next_fallback(ranked, failed_source_ids={"s1"}, ctx=SelectionContext(auto_fallback=False))
        )

        # Access error (401/403) -> must stop immediately.
        self.assertIsNone(
            selector.next_fallback(
                ranked,
                failed_source_ids={"s1"},
                ctx=SelectionContext(auto_fallback=True, max_fallback_attempts=2),
                is_access_error=True,
            )
        )

        # Normal fallback within budget.
        fb = selector.next_fallback(
            ranked,
            failed_source_ids={"s1"},
            ctx=SelectionContext(auto_fallback=True, max_fallback_attempts=1),
        )
        self.assertIsNotNone(fb)
        self.assertEqual(fb.source_id, "s2")

        # Exhausted budget -> None.
        self.assertIsNone(
            selector.next_fallback(
                ranked,
                failed_source_ids={"s1", "s2"},
                ctx=SelectionContext(auto_fallback=True, max_fallback_attempts=1),
            )
        )


if __name__ == "__main__":
    unittest.main()
