"""Server-only dataclasses for MovieBox visitor sessions and internal stream metadata."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

CodecClass = Literal["h264", "hevc", "unknown"]


@dataclass(frozen=True)
class MovieBoxSession:
    """Cached guest visitor session (never exposed publicly)."""

    token: str
    device_id: str
    base_url: str
    expires_at: float


@dataclass(frozen=True)
class MovieBoxInternalSource:
    """Server-side playback metadata kept strictly out of public API responses."""

    source_id: str
    upstream_url: str
    upstream_headers: dict[str, str] = field(default_factory=dict)
    codec: CodecClass = "unknown"
