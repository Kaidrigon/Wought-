"""AES-128-CBC key derivation and payload decryption for Castle API responses.

Algorithm verified against ``CastleNetworkClient.kt`` (``ensureKeysInitialized``
and ``decryptPayload``):
- Key derivation: ``base64_decode(server_key) + suffix_bytes``, truncated or
  zero-padded to 16 bytes.
- Cipher: ``AES-128-CBC``, ``IV = Key``, ``PKCS7`` padding.
- Accepts plaintext JSON directly, outer ``{"data": "<b64>"}`` wrappers, or raw
  Base64 ciphertext bodies.

Never logs keys, suffixes, ciphertext, or decrypted bodies.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..exceptions import UpstreamError

_PROVIDER_ID = "castle"


def derive_aes_key(key_b64: str, suffix: str) -> bytes:
    """Derive a 16-byte AES-128 key from Castle's Base64 key and app suffix."""
    if not key_b64 or not key_b64.strip():
        raise UpstreamError("Castle returned an empty security key.", provider_id=_PROVIDER_ID)

    if not suffix:
        raise UpstreamError(
            "Castle decryption suffix is not configured (set ANYFILM_CASTLE_JNI_SUFFIX).",
            provider_id=_PROVIDER_ID,
        )

    try:
        raw = base64.b64decode("".join(key_b64.split()))
    except Exception as exc:
        raise UpstreamError("Castle returned an invalid Base64 security key.", provider_id=_PROVIDER_ID) from exc

    full = raw + suffix.encode("utf-8")
    if len(full) < 16:
        return full.ljust(16, b"\x00")
    return full[:16]


def _decrypt_b64_cbc(ciphertext_b64: str, key: bytes) -> dict[str, Any]:
    ct = base64.b64decode("".join(ciphertext_b64.split()))
    if not ct or len(ct) % 16 != 0:
        raise ValueError("Invalid AES-CBC ciphertext length.")

    cipher = Cipher(algorithms.AES(key), modes.CBC(key))
    decryptor = cipher.decryptor()
    padded = decryptor.update(ct) + decryptor.finalize()

    unpadder = padding.PKCS7(128).unpadder()
    plaintext = unpadder.update(padded) + unpadder.finalize()
    parsed = json.loads(plaintext.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Decrypted Castle payload was not a JSON object.")
    return parsed


def decrypt_payload(
    raw_body: str,
    primary_key: bytes,
    *,
    fallback_key: bytes | None = None,
) -> dict[str, Any]:
    """Decode a Castle API response body using AES-128-CBC (IV = Key)."""
    trimmed = (raw_body or "").strip()
    if not trimmed:
        raise UpstreamError("Castle returned an empty response body.", provider_id=_PROVIDER_ID)

    candidate_b64 = trimmed

    if trimmed.startswith("{") and trimmed.endswith("}"):
        try:
            outer = json.loads(trimmed)
        except json.JSONDecodeError as exc:
            raise UpstreamError("Castle returned malformed JSON.", provider_id=_PROVIDER_ID) from exc

        if isinstance(outer, dict):
            outer_data = outer.get("data")
            if isinstance(outer_data, str) and outer_data.strip():
                candidate_b64 = outer_data.strip()
            else:
                return outer

    for key in (primary_key, fallback_key):
        if key is None:
            continue
        try:
            return _decrypt_b64_cbc(candidate_b64, key)
        except Exception:
            continue

    raise UpstreamError("Castle payload decryption failed.", provider_id=_PROVIDER_ID)
