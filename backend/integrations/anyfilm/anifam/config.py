"""Isolated configuration for the AniFam provider integration.

Values are grounded in AnyFilm's ``AniFamApi.kt`` / ``LocalCastProxy.kt`` and
Phase 0 live validation (2026-12-25).
"""

from __future__ import annotations

from dataclasses import dataclass, field


ANIFAM_BASE_URL = "https://anifam.net"
ANIFAM_API_PREFIX = "/api/v1/app"

ANIFAM_DEFAULT_API_HEADERS: dict[str, str] = {
    "accept": "application/json",
    "x-app-version": "20",
    "x-app-platform": "android",
    "user-agent": "okhttp/4.12.0",
}

# Fallback CDN playback headers observed in AnyFilm's LocalCastProxy.kt & Phase 0.
# Used only when upstream does not supply explicit ``media_headers``.
ANIFAM_MEGAPLAY_HOSTS: tuple[str, ...] = (
    "shiora",
    "embermeadow",
    "megaplay",
    "laggedduringcutscene",
    "imgnex",
)
ANIFAM_DEFAULT_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def infer_fallback_media_headers(stream_url: str) -> dict[str, str]:
    """Return conservative fallback upstream media headers when API omits ``media_headers``."""
    lower = stream_url.lower()
    if any(marker in lower for marker in ANIFAM_MEGAPLAY_HOSTS):
        return {
            "Referer": "https://megaplay.buzz/",
            "Origin": "https://megaplay.buzz",
            "User-Agent": ANIFAM_DEFAULT_CHROME_UA,
        }
    if "anipixcdn" in lower:
        return {"User-Agent": "okhttp/4.12.0"}
    if "dramahot" in lower or "zokoanime" in lower or "drama1" in lower:
        return {
            "Referer": "https://zokoanime.video/",
            "Origin": "https://zokoanime.video",
            "User-Agent": "okhttp/4.12.0",
        }
    return {}


@dataclass(frozen=True)
class AniFamConfig:
    """Immutable runtime config for the AniFam HTTP client and resolver."""

    base_url: str = ANIFAM_BASE_URL
    request_timeout_seconds: float = 15.0
    connect_timeout_seconds: float = 8.0
    max_response_bytes: int = 4 * 1024 * 1024  # 4 MiB hard cap
    max_resolve_servers: int = 3  # Bound /resolve fan-out per playback request
    episode_cache_max_entries: int = 500
    api_headers: dict[str, str] = field(
        default_factory=lambda: dict(ANIFAM_DEFAULT_API_HEADERS)
    )
    allowed_api_hosts: frozenset[str] = field(
        default_factory=lambda: frozenset({"anifam.net"})
    )
