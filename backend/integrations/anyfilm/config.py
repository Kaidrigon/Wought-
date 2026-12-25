"""Environment-driven configuration for the isolated AnyFilm integration system.

All feature flags default to False so nothing activates unless explicitly enabled.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AnyFilmSettings(BaseSettings):
    """Immutable settings snapshot loaded from ``ANYFILM_*`` environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="ANYFILM_",
        env_file="apki.env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # Master and per-provider feature flags (all default False).
    integrations_enabled: bool = False
    anifam_enabled: bool = False
    castle_enabled: bool = False
    moviebox_enabled: bool = False
    auto_fallback: bool = False

    # Bounded networking / resilience parameters.
    request_timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    connect_timeout_seconds: float = Field(default=8.0, ge=1.0, le=30.0)
    max_fallback_attempts: int = Field(default=2, ge=0, le=5)

    # Health tracking parameters.
    health_failure_threshold: int = Field(default=2, ge=1, le=10)
    health_cooldown_seconds: float = Field(default=60.0, ge=5.0, le=3600.0)
    health_cache_ttl_seconds: float = Field(default=300.0, ge=10.0, le=3600.0)

    # Phase 4 proxy security, allowlist & resource bounds.
    # Comma-separated override/extension via ANYFILM_ANIFAM_ALLOWED_MEDIA_HOSTS.
    anifam_allowed_media_hosts: str = (
        "hls.dramahot.top,hls1.drama1.cfd,ncdn.imgnex.top,hc6kp.mysubsplay.com"
    )
    # Isolated Castle media allowlist verified in Phase 0 + Phase 8 live checks:
    # - img1.hscow.com (HLS playlists; no CORS -> requires proxy)
    # - img.hscow.com (MPEG-TS segments disguised as image/jpeg)
    # - img1.fodcyy.com / img1.fhxod.com (WebVTT subtitles; no CORS -> requires proxy)
    castle_allowed_media_hosts: str = (
        "img1.hscow.com,img.hscow.com,img1.fodcyy.com,img1.fhxod.com"
    )
    # Runtime-only Castle app constants (never hardcoded in source).
    castle_jni_suffix: str = ""
    castle_jni_suffix_tv: str = ""
    castle_apk_sign_key: str = ""
    # Isolated MovieBox media allowlist verified in Phase 10 live TV BFF checks:
    # - bcdnt.hakunaymatata.com (direct full-length H.264 MP4s, CORS: *, Range/206)
    moviebox_allowed_media_hosts: str = "bcdnt.hakunaymatata.com"
    # Runtime-only MovieBox signing constants (never hardcoded in source).
    moviebox_sign_key: str = ""
    moviebox_app_id: str = ""
    moviebox_cert_sha256: str = ""
    # Dedicated bounded MP4 Range proxy limits (isolated from HLS 32 MiB segment cap).
    moviebox_mp4_chunk_bytes: int = Field(default=4 * 1024 * 1024, ge=65536, le=16 * 1024 * 1024)
    moviebox_mp4_min_total_bytes: int = Field(default=1 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    moviebox_mp4_max_total_bytes: int = Field(
        default=4 * 1024 * 1024 * 1024,
        ge=16 * 1024 * 1024,
        le=16 * 1024 * 1024 * 1024,
    )
    moviebox_mp4_max_concurrent_requests: int = Field(default=8, ge=1, le=64)
    proxy_ref_ttl_seconds: float = Field(default=7200.0, ge=60.0, le=86400.0)
    proxy_ref_max_entries: int = Field(default=4096, ge=64, le=50000)
    proxy_max_playlist_bytes: int = Field(default=2 * 1024 * 1024, ge=4096, le=10 * 1024 * 1024)
    proxy_max_subtitle_bytes: int = Field(default=5 * 1024 * 1024, ge=4096, le=20 * 1024 * 1024)
    proxy_max_key_bytes: int = Field(default=64 * 1024, ge=16, le=1024 * 1024)
    proxy_max_segment_bytes: int = Field(default=32 * 1024 * 1024, ge=65536, le=128 * 1024 * 1024)
    proxy_max_redirects: int = Field(default=3, ge=0, le=5)
    proxy_max_concurrent_requests: int = Field(default=16, ge=1, le=128)
    proxy_allow_cross_host_redirects: bool = False

    def allowed_media_hosts_for(self, provider_id: str) -> frozenset[str]:
        """Return explicit lowercase hostname allowlist for a provider's media proxy."""
        normalized = provider_id.strip().lower()
        if normalized == "anifam":
            return frozenset(
                host.strip().lower()
                for host in self.anifam_allowed_media_hosts.split(",")
                if host.strip()
            )
        if normalized == "castle":
            return frozenset(
                host.strip().lower()
                for host in self.castle_allowed_media_hosts.split(",")
                if host.strip()
            )
        if normalized == "moviebox":
            return frozenset(
                host.strip().lower()
                for host in self.moviebox_allowed_media_hosts.split(",")
                if host.strip()
            )
        return frozenset()

    def is_provider_enabled(self, provider_id: str) -> bool:
        """Return True only when both master switch and provider flag are enabled."""
        if not self.integrations_enabled:
            return False

        normalized = provider_id.strip().lower()
        flags = {
            "anifam": self.anifam_enabled,
            "castle": self.castle_enabled,
            "moviebox": self.moviebox_enabled,
        }
        return bool(flags.get(normalized, False))


def load_settings() -> AnyFilmSettings:
    """Create a fresh settings instance without mutating global state."""
    return AnyFilmSettings()
