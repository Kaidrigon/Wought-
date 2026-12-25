"""Isolated configuration for the MovieBox provider integration.

Grounded in AnyFilm's ``MovieBoxTokenSigner.kt`` and ``MovieBoxLocalRouter.kt``
plus Phase 10 live verification (2026-12-25).

No signing keys, app IDs, or certificate hashes are hardcoded here — supply
them via ``ANYFILM_MOVIEBOX_*`` environment variables.
No IP-spoofing headers or VIP flags are used anywhere in this package.
"""

from __future__ import annotations

from dataclasses import dataclass

MOVIEBOX_CLIENT_VERSION_NAME = "4.0.03.0930.03"
MOVIEBOX_CLIENT_VERSION_CODE = 50020132
MOVIEBOX_BUILD_TAG_SALT = "oneroom"
MOVIEBOX_PACKAGE_NAME = "com.community.oneroom"

MOVIEBOX_MOBILE_HOSTS: tuple[str, ...] = (
    "https://apig.inmoviebox.com",
    "https://api6.aoneroom.com",
    "https://api5.aoneroom.com",
    "https://api4.aoneroom.com",
    "https://api4sg.aoneroom.com",
    "https://api3.aoneroom.com",
    "https://api6sg.aoneroom.com",
    "https://api.inmoviebox.com",
)

MOVIEBOX_TV_HOSTS: tuple[str, ...] = (
    "https://tv.aoneroom.com",
    "https://api6.aoneroom.com",
    "https://api4sg.aoneroom.com",
    "https://api.inmoviebox.com",
)

MOVIEBOX_ALLOWED_API_HOSTS: frozenset[str] = frozenset(
    {
        "apig.inmoviebox.com",
        "tv.aoneroom.com",
        "api6.aoneroom.com",
        "api5.aoneroom.com",
        "api4.aoneroom.com",
        "api4sg.aoneroom.com",
        "api3.aoneroom.com",
        "api6sg.aoneroom.com",
        "api.inmoviebox.com",
    }
)

# Verified anti-piracy / 23-second placeholder clip markers from MovieBoxLocalRouter.kt.
MOVIEBOX_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "notice.mp4",
    "macdn.aoneroom.com",
    "please_update",
    "update_app",
    "1c7de0bd3393702d9191801f15f88f8d",
    "9a0461bc39da389663bf3dbb17091d3f",
    "80da52722ee7de7a4303290af6783424",
    "b164fbfb43",
)


@dataclass(frozen=True)
class MovieBoxConfig:
    """Immutable runtime config for the MovieBox HTTP client and signer."""

    mobile_hosts: tuple[str, ...] = MOVIEBOX_MOBILE_HOSTS
    tv_hosts: tuple[str, ...] = MOVIEBOX_TV_HOSTS
    allowed_api_hosts: frozenset[str] = MOVIEBOX_ALLOWED_API_HOSTS
    request_timeout_seconds: float = 15.0
    connect_timeout_seconds: float = 8.0
    max_response_bytes: int = 4 * 1024 * 1024
    cache_max_entries: int = 256
    token_ttl_seconds: float = 1800.0

    # Runtime-supplied app signing constants (env-only; never hardcoded).
    sign_key: str = ""
    app_id: str = ""
    cert_sha256: str = ""
