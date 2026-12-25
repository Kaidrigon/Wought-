"""Server-only dataclasses for Castle runtime keys and internal stream headers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CastleSecurityKeys:
    """Cached Castle API host and derived AES-128-CBC keys (never exposed publicly)."""

    base_url: str
    mobile_key: bytes
    tv_key: bytes | None
    expires_at: float


@dataclass(frozen=True)
class CastleInternalSource:
    """Server-side playback metadata kept strictly out of public API responses."""

    source_id: str
    upstream_url: str
    upstream_headers: dict[str, str] = field(default_factory=dict)
    is_preview: bool = False
