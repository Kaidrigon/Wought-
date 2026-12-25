"""HMAC-MD5 request signing and JWT expiry checks for MovieBox APIs.

Strictly matches ``MovieBoxTokenSigner.kt``'s canonical signing algorithm,
with ZERO IP-spoofing headers (no ``X-Forwarded-For`` / ``X-Real-IP`` /
``CF-Connecting-IP``) and ZERO VIP flags.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from urllib.parse import urlparse

from ..exceptions import UpstreamError
from .config import (
    MOVIEBOX_BUILD_TAG_SALT,
    MOVIEBOX_CLIENT_VERSION_CODE,
    MOVIEBOX_CLIENT_VERSION_NAME,
    MOVIEBOX_PACKAGE_NAME,
    MovieBoxConfig,
)

_PROVIDER_ID = "moviebox"


def md5_hex(value: str | bytes) -> str:
    data = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.md5(data).hexdigest()


def is_jwt_expired(jwt: str | None, *, skew_seconds: float = 60.0) -> bool:
    """Return True when a JWT is missing, malformed, or within ``skew_seconds`` of expiry."""
    if not jwt or "." not in jwt:
        return True
    parts = jwt.split(".")
    if len(parts) < 2:
        return True
    try:
        padded = parts[1] + ("=" * ((4 - len(parts[1]) % 4) % 4))
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            return float(exp) <= (time.time() + skew_seconds)
        return False
    except Exception:
        return True


def build_signed_headers(
    config: MovieBoxConfig,
    *,
    method: str,
    url: str,
    params: dict[str, str],
    body: str,
    device_id: str,
    token: str | None = None,
    now_ms: int | None = None,
) -> dict[str, str]:
    """Build legitimate signed headers without any IP spoofing or VIP parameters."""
    if not config.sign_key or not config.app_id or not config.cert_sha256:
        raise UpstreamError(
            "MovieBox signing constants are not configured (set ANYFILM_MOVIEBOX_* env vars).",
            provider_id=_PROVIDER_ID,
        )

    current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    ts = str(current_ms)
    sec = current_ms // 1000
    ms_part = str(current_ms % 1000).zfill(3)
    stamp = f"{sec}{ms_part}000123"
    client_build = f"{stamp}.{md5_hex(config.cert_sha256 + MOVIEBOX_BUILD_TAG_SALT + stamp)}"
    client_token = f"{ts},{md5_hex(ts[::-1])}"

    accept = "application/json"
    content_type = "application/json;charset=UTF-8"
    body_bytes = body.encode("utf-8") if body else b""
    body_len = str(len(body_bytes)) if body_bytes else ""
    body_hash = md5_hex(body_bytes[:102400]) if body_bytes else ""

    parsed = urlparse(url)
    sorted_query = "&".join(f"{k}={params[k]}" for k in sorted(params))
    canonical_pq = parsed.path + (f"?{sorted_query}" if sorted_query else "")
    canonical = f"{method.upper()}\n{accept}\n{content_type}\n{body_len}\n{ts}\n{body_hash}\n{canonical_pq}"

    try:
        key_bytes = base64.b64decode(config.sign_key)
    except Exception:
        key_bytes = config.sign_key.encode("utf-8")

    sig_digest = hmac.new(key_bytes, canonical.encode("utf-8"), hashlib.md5).digest()
    sig_b64 = base64.b64encode(sig_digest).decode("ascii")
    signature_header = f"{ts}|2|{sig_b64}"

    client_info = json.dumps(
        {
            "package_name": MOVIEBOX_PACKAGE_NAME,
            "version_name": MOVIEBOX_CLIENT_VERSION_NAME,
            "version_code": MOVIEBOX_CLIENT_VERSION_CODE,
            "os": "android",
            "os_version": "14",
            "install_ch": "ps",
            "device_id": device_id,
            "install_store": "ps",
            "gaid": str(uuid.uuid4()),
            "brand": "Google",
            "model": "Pixel 8",
            "system_language": "en",
            "net": "NETWORK_WIFI",
            "region": "IN",
            "timezone": "Asia/Kolkata",
            "sp_code": "404",
            "X-Play-Mode": "2",
            "X-Client-Build": client_build,
        }
    )

    host = parsed.hostname or ""
    headers = {
        "User-Agent": (
            f"{MOVIEBOX_PACKAGE_NAME}/{MOVIEBOX_CLIENT_VERSION_CODE} "
            "(Linux; U; Android 14; en_US; Pixel 8; Build/UP1A.231005.007; Cronet/135.0.7012.3)"
        ),
        "Accept": accept,
        "Content-Type": content_type,
        "X-M-Version": MOVIEBOX_CLIENT_VERSION_NAME,
        "X-Sign-Version": "2.0",
        "appid": config.app_id,
        "region": "IN",
        "lang": "en",
        "os": "android",
        "X-Timestamp": ts,
        "Referer": f"https://{host}/",
        "X-Client-Token": client_token,
        "X-Client-Build": client_build,
        "x-tr-signature": signature_header,
        "X-Play-Mode": "2",
        "X-Family-Mode": "0",
        "X-Client-Info": client_info,
        "X-Client-Status": "0" if token else "1",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers
