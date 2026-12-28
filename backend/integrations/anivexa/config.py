"""Environment-driven configuration for the Anivexa integration.

Feature flag defaults to False so nothing activates unless explicitly enabled.
"""

from __future__ import annotations

from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# All 14 provider route identifiers verified in Anivexa-API v2.3.0.
KNOWN_ANIVEXA_PROVIDERS: tuple[str, ...] = (
    "anihq",
    "reanime",
    "anikoto",
    "animegg",
    "animenosub",
    "anizone",
    "pahenime",
    "animesalt",
    "kaa",
    "animedunya",
    "animeonsen",
    "anipm",
    "animeheaven",
    "mmani",
)


class AnivexaSettings(BaseSettings):
    """Immutable settings snapshot loaded from ``ANIVEXA_*`` env vars."""

    model_config = SettingsConfigDict(
        env_prefix="ANIVEXA_",
        env_file="apki.env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # Master feature flag — strictly disabled by default.
    enabled: bool = False

    # Base URL of the upstream Anivexa-API Node.js server.
    base_url: str = "http://127.0.0.1:4000"

    # Server-to-server Bearer token for protected upstream Anivexa API routes.
    # Loaded from ANIVEXA_SERVICE_TOKEN. Never logged or exposed to clients.
    service_token: str = ""

    # Optional comma-separated allowlist of Anivexa provider IDs.
    # Empty string allows all KNOWN_ANIVEXA_PROVIDERS.
    allowed_providers: str = ""

    # Bounded HTTP networking limits.
    request_timeout_seconds: float = Field(default=35.0, ge=1.0, le=60.0)
    connect_timeout_seconds: float = Field(default=6.0, ge=1.0, le=30.0)
    max_response_bytes: int = Field(
        default=8 * 1024 * 1024,
        ge=64 * 1024,
        le=32 * 1024 * 1024,
    )

    # Bounded TTL caching (seconds).
    map_cache_ttl_seconds: float = Field(default=3600.0, ge=0.0, le=86400.0)
    episodes_cache_ttl_seconds: float = Field(default=900.0, ge=0.0, le=86400.0)
    watch_cache_ttl_seconds: float = Field(default=120.0, ge=0.0, le=3600.0)
    cache_max_entries: int = Field(default=512, ge=16, le=10000)

    # Per-provider circuit breaker / cooldown.
    failure_threshold: int = Field(default=3, ge=1, le=20)
    cooldown_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)

    # Opaque-reference SSRF-hardened playback proxy bounds.
    proxy_enabled: bool = True
    proxy_ref_ttl_seconds: float = Field(default=7200.0, ge=60.0, le=86400.0)
    proxy_ref_max_entries: int = Field(default=4096, ge=64, le=50000)
    proxy_max_playlist_bytes: int = Field(default=2 * 1024 * 1024, ge=4096, le=10 * 1024 * 1024)
    proxy_max_subtitle_bytes: int = Field(default=5 * 1024 * 1024, ge=4096, le=20 * 1024 * 1024)
    proxy_max_key_bytes: int = Field(default=64 * 1024, ge=16, le=1024 * 1024)
    proxy_max_segment_bytes: int = Field(default=32 * 1024 * 1024, ge=65536, le=128 * 1024 * 1024)
    proxy_max_redirects: int = Field(default=3, ge=0, le=5)
    proxy_max_concurrent_requests: int = Field(default=16, ge=1, le=128)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        trimmed = value.strip().rstrip("/")
        parsed = urlparse(trimmed)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("ANIVEXA_BASE_URL must be a valid http(s) URL.")
        return trimmed

    def enabled_providers(self) -> tuple[str, ...]:
        """Return ordered tuple of allowed provider IDs."""
        if not self.allowed_providers.strip():
            return KNOWN_ANIVEXA_PROVIDERS
        known = set(KNOWN_ANIVEXA_PROVIDERS)
        result: list[str] = []
        seen: set[str] = set()
        for raw in self.allowed_providers.split(","):
            pid = raw.strip().lower()
            if pid and pid in known and pid not in seen:
                seen.add(pid)
                result.append(pid)
        return tuple(result)


def load_anivexa_settings() -> AnivexaSettings:
    """Create a fresh settings snapshot from the environment."""
    return AnivexaSettings()
