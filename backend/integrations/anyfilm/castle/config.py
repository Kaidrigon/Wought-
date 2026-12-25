"""Isolated configuration for the Castle provider integration.

All endpoints, query params, and language mappings are verified from AnyFilm's
``CastleNetworkClient.kt`` and Phase 0 / Phase 8 live checks.
No secret app constants are hardcoded here — supply them via ``ANYFILM_CASTLE_*``
environment variables.
"""

from __future__ import annotations

from dataclasses import dataclass, field


# Active hosts verified in Phase 0 (api.castlemov.in returned 403 and is excluded).
CASTLE_BASE_URLS: tuple[str, ...] = (
    "https://api.hwnou.com",
    "https://api.flucn.com",
    "https://api.fszcxy.com",
)

CASTLE_ALLOWED_API_HOSTS: frozenset[str] = frozenset(
    {
        "api.hwnou.com",
        "api.flucn.com",
        "api.fszcxy.com",
    }
)

CASTLE_CHANNEL = "IndiaA"
CASTLE_CLIENT_TYPE = "1"
CASTLE_TV_CLIENT_TYPE = "6"
CASTLE_LANG = "en-US"
CASTLE_PACKAGE_NAME = "com.external.castle"
CASTLE_USER_AGENT = "okhttp/4.9.0"

CASTLE_KNOWN_LANGUAGE_IDS: dict[str, str] = {
    "english": "1003",
    "hindi": "1018",
    "tamil": "1033",
    "telugu": "1037",
    "malayalam": "1039",
    "kannada": "1035",
    "marathi": "1038",
    "punjabi": "1063",
    "bengali": "1041",
    "japanese": "1004",
    "korean": "1005",
    "chinese": "1002",
}


@dataclass(frozen=True)
class CastleConfig:
    """Immutable runtime config for the Castle HTTP client and crypto layer."""

    base_urls: tuple[str, ...] = CASTLE_BASE_URLS
    allowed_api_hosts: frozenset[str] = CASTLE_ALLOWED_API_HOSTS
    request_timeout_seconds: float = 15.0
    connect_timeout_seconds: float = 8.0
    security_key_ttl_seconds: float = 240.0
    max_response_bytes: int = 4 * 1024 * 1024
    cache_max_entries: int = 256

    # Runtime-supplied secrets (loaded from ANYFILM_CASTLE_* env vars; never hardcoded).
    jni_suffix: str = ""
    jni_suffix_tv: str = ""
    apk_sign_key: str = ""

    api_headers: dict[str, str] = field(
        default_factory=lambda: {"User-Agent": CASTLE_USER_AGENT}
    )

    def common_params(self) -> dict[str, str]:
        return {
            "channel": CASTLE_CHANNEL,
            "clientType": CASTLE_CLIENT_TYPE,
            "lang": CASTLE_LANG,
            "packageName": CASTLE_PACKAGE_NAME,
        }
