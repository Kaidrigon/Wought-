import asyncio
import base64
import json
import logging
import os
import time
from typing import Any

import httpx

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


# ============================================================
# CONFIGURATION
# ============================================================

MEOWTV_BASE_URL = "https://api.hlowb.com"

CHANNEL = "IndiaA"
CLIENT_TYPE = "1"
LANGUAGE = "en-US"
PACKAGE_NAME = "com.external.castle"

USER_AGENT = "okhttp/4.9.0"

REQUEST_TIMEOUT = 20.0
SECURITY_KEY_TTL = 240
CACHE_TTL = 300

logger = logging.getLogger(__name__)


# ============================================================
# CACHES
# ============================================================

_security_key_cache: dict[str, Any] = {
    "key": None,
    "expires_at": 0.0,
}

_response_cache: dict[str, tuple[float, Any]] = {}


# ============================================================
# ERRORS
# ============================================================

class MeowTVError(Exception):
    pass


# ============================================================
# CACHE HELPERS
# ============================================================

def _cache_get(key: str) -> Any | None:
    entry = _response_cache.get(key)

    if not entry:
        return None

    expires_at, value = entry

    if time.monotonic() >= expires_at:
        _response_cache.pop(key, None)
        return None

    return value


def _cache_set(key: str, value: Any) -> None:
    if len(_response_cache) > 500:
        now = time.monotonic()

        expired = [
            cache_key
            for cache_key, (expires_at, _) in _response_cache.items()
            if expires_at <= now
        ]

        for cache_key in expired:
            _response_cache.pop(cache_key, None)

        if len(_response_cache) > 500:
            _response_cache.clear()

    _response_cache[key] = (
        time.monotonic() + CACHE_TTL,
        value,
    )


# ============================================================
# ENCRYPTION / KEY DIAGNOSTICS
# ============================================================

def _derive_aes_key(api_key_b64: str) -> bytes:
    try:
        key_material = base64.b64decode(
            "".join(api_key_b64.split())
        )

    except Exception as exc:
        raise MeowTVError(
            "MeowTV returned an invalid security key."
        ) from exc

    suffix = os.getenv("CASTLE_SUFFIX", "")

    try:
        key_material += suffix.encode("ascii")

    except UnicodeEncodeError as exc:
        raise MeowTVError(
            "CASTLE_SUFFIX must contain ASCII characters."
        ) from exc

    # Matches the original MeowTV implementation.
    if len(key_material) < 16:
        key_material = key_material.ljust(16, b"\x00")
    else:
        key_material = key_material[:16]

    return key_material


def _log_key_diagnostics(api_key_b64: str) -> None:
    key = _derive_aes_key(api_key_b64)

    logger.info(
        "MeowTV key diagnostic: "
        "encoded_key_chars=%s, "
        "derived_key_bytes=%s, "
        "castle_suffix_chars=%s",
        len(api_key_b64),
        len(key),
        len(os.getenv("CASTLE_SUFFIX", "")),
    )


def _decrypt_response(
    encrypted_b64: str,
    api_key_b64: str,
) -> str:
    stage = "key derivation"
    encrypted_length = len(encrypted_b64 or "")
    ciphertext_length = 0

    try:
        aes_key = _derive_aes_key(api_key_b64)

        stage = "Base64 decoding"

        cleaned = "".join((encrypted_b64 or "").split())
        encrypted_data = base64.b64decode(cleaned)

        ciphertext_length = len(encrypted_data)

        if not encrypted_data:
            raise ValueError("Decoded ciphertext is empty.")

        if len(encrypted_data) % 16 != 0:
            raise ValueError(
                "Ciphertext length is not a multiple of 16."
            )

        stage = "AES-CBC decryption"

        cipher = Cipher(
            algorithms.AES(aes_key),
            modes.CBC(aes_key),
        )

        decryptor = cipher.decryptor()

        padded_data = (
            decryptor.update(encrypted_data)
            + decryptor.finalize()
        )

        stage = "PKCS7 padding validation"

        unpadder = padding.PKCS7(128).unpadder()

        plain_data = (
            unpadder.update(padded_data)
            + unpadder.finalize()
        )

        stage = "UTF-8 decoding"

        return plain_data.decode("utf-8")

    except Exception as exc:
        logger.warning(
            "MeowTV decryption diagnostic: "
            "stage=%s, "
            "encrypted_chars=%s, "
            "ciphertext_bytes=%s, "
            "error_type=%s",
            stage,
            encrypted_length,
            ciphertext_length,
            type(exc).__name__,
        )

        raise MeowTVError(
            f"MeowTV decryption failed during {stage}."
        ) from exc


# ============================================================
# SECURITY KEY
# ============================================================

async def _get_security_key(
    client: httpx.AsyncClient,
) -> str:
    cached_key = _security_key_cache["key"]

    if (
        cached_key
        and time.monotonic() < _security_key_cache["expires_at"]
    ):
        return cached_key

    url = (
        f"{MEOWTV_BASE_URL}"
        "/v0.1/system/getSecurityKey/1"
    )

    params = {
        "channel": CHANNEL,
        "clientType": CLIENT_TYPE,
        "lang": LANGUAGE,
    }

    last_error: Exception | None = None

    for _ in range(3):
        try:
            response = await client.get(
                url,
                params=params,
                headers={
                    "User-Agent": USER_AGENT,
                },
            )

            response.raise_for_status()

            payload = response.json()

            if (
                isinstance(payload, dict)
                and payload.get("code") == 200
                and payload.get("data")
            ):
                security_key = str(payload["data"])

                _security_key_cache["key"] = security_key
                _security_key_cache["expires_at"] = (
                    time.monotonic() + SECURITY_KEY_TTL
                )

                return security_key

            last_error = MeowTVError(
                "MeowTV did not provide a security key."
            )

        except (
            httpx.HTTPError,
            ValueError,
            MeowTVError,
        ) as exc:
            last_error = exc

        await asyncio.sleep(0.25)

    raise MeowTVError(
        "Unable to obtain the MeowTV security key."
    ) from last_error


# ============================================================
# ENCRYPTED RESPONSE DECODER
# ============================================================

async def _decode_encrypted_response(
    response: httpx.Response,
    security_key: str,
    unwrap_outer_json: bool = False,
) -> dict[str, Any]:

    endpoint = response.request.url.path
    raw_text = response.text.strip()

    logger.info(
        "MeowTV response diagnostic: "
        "endpoint=%s, status=%s, content_type=%s, "
        "content_encoding=%s, body_chars=%s",
        endpoint,
        response.status_code,
        response.headers.get("content-type"),
        response.headers.get("content-encoding"),
        len(raw_text),
    )

    response.raise_for_status()

    if not raw_text:
        raise MeowTVError(
            "MeowTV returned an empty response."
        )

    encrypted_payload = raw_text

    try:
        outer = json.loads(raw_text)

        if isinstance(outer, dict):
            possible_data = outer.get("data")

            logger.info(
                "MeowTV wrapper diagnostic: "
                "endpoint=%s, wrapper_keys=%s, data_type=%s",
                endpoint,
                list(outer.keys()),
                type(possible_data).__name__,
            )

            if (
                unwrap_outer_json
                and isinstance(possible_data, str)
            ):
                encrypted_payload = possible_data

    except json.JSONDecodeError:
        logger.info(
            "MeowTV response is not an outer JSON wrapper: %s",
            endpoint,
        )

    logger.info(
        "MeowTV encrypted payload diagnostic: "
        "endpoint=%s, payload_chars=%s",
        endpoint,
        len(encrypted_payload),
    )

    # Log metadata only. Never log the key or response body.
    _log_key_diagnostics(security_key)

    try:
        decrypted_text = _decrypt_response(
            encrypted_payload,
            security_key,
        )

    except MeowTVError as exc:
        logger.warning(
            "MeowTV payload decryption failed: "
            "endpoint=%s, reason=%s",
            endpoint,
            str(exc),
        )
        raise

    try:
        payload = json.loads(decrypted_text)

    except json.JSONDecodeError as exc:
        logger.warning(
            "MeowTV decrypted content is not JSON: "
            "endpoint=%s, decrypted_chars=%s",
            endpoint,
            len(decrypted_text),
        )

        raise MeowTVError(
            "MeowTV decrypted response was not valid JSON."
        ) from exc

    if not isinstance(payload, dict):
        raise MeowTVError(
            "Unexpected MeowTV response format."
        )

    if payload.get("code") not in (None, 200):
        raise MeowTVError(
            str(
                payload.get("msg")
                or "MeowTV request failed."
            )
        )

    data = payload.get("data")

    if isinstance(data, dict):
        return data

    if isinstance(data, list):
        return {"rows": data}

    return payload


# ============================================================
# NORMALIZATION HELPERS
# ============================================================

def _string_id(value: Any) -> str | None:
    if value is None:
        return None

    return str(value)


def _content_type(movie_type: Any) -> str:
    try:
        value = int(movie_type)
    except (TypeError, ValueError):
        value = 0

    if value in (1, 3, 5):
        return "tv"

    return "movie"


def _normalize_content(
    item: dict[str, Any],
) -> dict[str, Any] | None:

    content_id = _string_id(
        item.get("redirectId")
        or item.get("id")
        or item.get("movieId")
    )

    title = item.get("title")

    if not content_id or not title:
        return None

    return {
        "source_id": "meowtv",
        "source_media_id": content_id,
        "media_type": _content_type(item.get("movieType")),
        "title": str(title),
        "original_title": None,
        "description": item.get("briefIntroduction"),
        "poster": (
            item.get("coverVerticalImage")
            or item.get("coverImage")
            or item.get("coverHorizontalImage")
        ),
        "backdrop": (
            item.get("coverHorizontalImage")
            or item.get("backgroundImage")
        ),
        "release_year": None,
        "genres": item.get("tags") or [],
        "rating": item.get("score"),
    }


def _normalize_episode(
    episode: dict[str, Any],
    season_number: int,
    source_movie_id: str,
) -> dict[str, Any] | None:

    episode_id = _string_id(episode.get("id"))

    if not episode_id:
        return None

    try:
        episode_number = int(
            episode.get("number") or 0
        )
    except (TypeError, ValueError):
        episode_number = 0

    return {
        "id": episode_id,
        "source_id": "meowtv",
        "source_episode_id": episode_id,
        "source_movie_id": source_movie_id,
        "season_number": season_number,
        "episode_number": episode_number,
        "title": episode.get("title"),
        "description": episode.get("briefIntroduction"),
        "thumbnail": episode.get("coverImage"),
        "duration": None,
        "air_date": None,
    }


# ============================================================
# DETAILS REQUEST
# ============================================================

async def _fetch_movie_data(
    client: httpx.AsyncClient,
    security_key: str,
    movie_id: str,
) -> dict[str, Any]:

    url = f"{MEOWTV_BASE_URL}/film-api/v1.9.9/movie"

    params = {
        "channel": CHANNEL,
        "clientType": CLIENT_TYPE,
        "lang": LANGUAGE,
        "movieId": movie_id,
        "packageName": PACKAGE_NAME,
    }

    response = await client.get(
        url,
        params=params,
        headers={
            "User-Agent": USER_AGENT,
        },
    )

    return await _decode_encrypted_response(
        response,
        security_key,
    )


# ============================================================
# HOME
# ============================================================

async def fetch_home(
    page: int = 1,
) -> dict[str, Any]:

    if page < 1:
        raise MeowTVError("Page must be at least 1.")

    cache_key = f"home:{page}"
    cached = _cache_get(cache_key)

    if cached is not None:
        return cached

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:

        security_key = await _get_security_key(client)

        url = f"{MEOWTV_BASE_URL}/film-api/v0.1/category/home"

        params = {
            "channel": CHANNEL,
            "clientType": CLIENT_TYPE,
            "lang": LANGUAGE,
            "locationId": "1001",
            "mode": "1",
            "packageName": PACKAGE_NAME,
            "page": str(page),
            "size": "17",
        }

        response = await client.get(
            url,
            params=params,
            headers={
                "User-Agent": USER_AGENT,
            },
        )

        data = await _decode_encrypted_response(
            response,
            security_key,
            unwrap_outer_json=True,
        )

    rows = []

    for row in data.get("rows", []):
        if not isinstance(row, dict):
            continue

        contents = []

        for item in row.get("contents") or []:
            if not isinstance(item, dict):
                continue

            normalized = _normalize_content(item)

            if normalized:
                contents.append(normalized)

        if contents:
            rows.append({
                "name": row.get("name") or "Untitled",
                "contents": contents,
            })

    result = {
        "source_id": "meowtv",
        "page": page,
        "rows": rows,
    }

    _cache_set(cache_key, result)

    return result


# ============================================================
# SEARCH
# ============================================================

async def search(
    query: str,
    page: int = 1,
) -> dict[str, Any]:

    query = query.strip()

    if not query:
        raise MeowTVError(
            "Search query cannot be empty."
        )

    if page < 1:
        raise MeowTVError(
            "Page must be at least 1."
        )

    cache_key = f"search:{query.casefold()}:{page}"
    cached = _cache_get(cache_key)

    if cached is not None:
        return cached

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:

        security_key = await _get_security_key(client)

        url = (
            f"{MEOWTV_BASE_URL}"
            "/film-api/v1.1.0/movie/searchByKeyword"
        )

        params = {
            "channel": CHANNEL,
            "clientType": CLIENT_TYPE,
            "keyword": query,
            "lang": LANGUAGE,
            "mode": "1",
            "packageName": PACKAGE_NAME,
            "page": str(page),
            "size": "30",
        }

        response = await client.get(
            url,
            params=params,
            headers={
                "User-Agent": USER_AGENT,
            },
        )

        data = await _decode_encrypted_response(
            response,
            security_key,
        )

    results = []

    for item in data.get("rows", []):
        if not isinstance(item, dict):
            continue

        normalized = _normalize_content(item)

        if normalized:
            normalized["poster"] = (
                item.get("coverVerticalImage")
                or item.get("coverHorizontalImage")
                or normalized["poster"]
            )

            results.append(normalized)

    result = {
        "source_id": "meowtv",
        "query": query,
        "page": page,
        "results": results,
        "has_next_page": len(results) >= 30,
    }

    _cache_set(cache_key, result)

    return result


# ============================================================
# DETAILS
# ============================================================

async def get_details(
    movie_id: str,
    include_episodes: bool = True,
) -> dict[str, Any] | None:

    movie_id = movie_id.strip()

    if not movie_id:
        raise MeowTVError(
            "A MeowTV content ID is required."
        )

    cache_key = f"details:{movie_id}:{include_episodes}"
    cached = _cache_get(cache_key)

    if cached is not None:
        return cached

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:

        security_key = await _get_security_key(client)

        data = await _fetch_movie_data(
            client,
            security_key,
            movie_id,
        )

        content_id = (
            _string_id(data.get("id"))
            or movie_id
        )

        raw_seasons = data.get("seasons") or []
        seasons = []

        for season in raw_seasons:
            if not isinstance(season, dict):
                continue

            season_id = _string_id(season.get("movieId"))

            if not season_id:
                continue

            try:
                season_number = int(
                    season.get("number") or 1
                )
            except (TypeError, ValueError):
                season_number = 1

            seasons.append({
                "source_id": "meowtv",
                "source_season_id": season_id,
                "season_number": season_number,
                "name": f"Season {season_number}",
                "episodes": [],
            })

        episodes = []

        if include_episodes:

            if seasons:

                async def fetch_season(
                    season: dict[str, Any],
                ) -> list[dict[str, Any]]:

                    season_data = await _fetch_movie_data(
                        client,
                        security_key,
                        season["source_season_id"],
                    )

                    season_episodes = []

                    for episode in season_data.get("episodes") or []:
                        if not isinstance(episode, dict):
                            continue

                        normalized = _normalize_episode(
                            episode,
                            season["season_number"],
                            season["source_season_id"],
                        )

                        if normalized:
                            season_episodes.append(normalized)

                    season["episodes"] = season_episodes

                    return season_episodes

                season_results = await asyncio.gather(
                    *(
                        fetch_season(season)
                        for season in seasons
                    ),
                    return_exceptions=True,
                )

                for result in season_results:
                    if isinstance(result, list):
                        episodes.extend(result)

            else:

                try:
                    season_number = int(
                        data.get("seasonNumber") or 1
                    )
                except (TypeError, ValueError):
                    season_number = 1

                for episode in data.get("episodes") or []:
                    if not isinstance(episode, dict):
                        continue

                    normalized = _normalize_episode(
                        episode,
                        season_number,
                        content_id,
                    )

                    if normalized:
                        episodes.append(normalized)

                if episodes:
                    seasons = [{
                        "source_id": "meowtv",
                        "source_season_id": content_id,
                        "season_number": season_number,
                        "name": f"Season {season_number}",
                        "episodes": episodes,
                    }]

    episodes.sort(
        key=lambda episode: (
            episode["season_number"],
            episode["episode_number"],
        )
    )

    try:
        release_year = (
            time.gmtime(
                int(data["publishTime"]) / 1000
            ).tm_year
            if data.get("publishTime")
            else None
        )
    except (TypeError, ValueError, OverflowError):
        release_year = None

    result = {
        "source_id": "meowtv",
        "source_media_id": content_id,
        "media_type": _content_type(data.get("movieType")),
        "title": data.get("title") or "Untitled",
        "original_title": None,
        "description": data.get("briefIntroduction"),
        "poster": (
            data.get("coverVerticalImage")
            or data.get("coverHorizontalImage")
        ),
        "backdrop": data.get("coverHorizontalImage"),
        "release_year": release_year,
        "genres": data.get("tags") or [],
        "rating": data.get("score"),
        "seasons": seasons,
        "episodes": episodes,
        "cast": [
            {
                "name": actor.get("name"),
                "image": actor.get("avatar"),
            }
            for actor in data.get("actors") or []
            if isinstance(actor, dict) and actor.get("name")
        ],
    }

    _cache_set(cache_key, result)

    return result


# ============================================================
# HEALTH CHECK
# ============================================================

async def health_check() -> dict[str, Any]:

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:

        await _get_security_key(client)

    return {
        "source_id": "meowtv",
        "available": True,
        "message": (
            "MeowTV security-key endpoint "
            "responded successfully."
        ),
    }
