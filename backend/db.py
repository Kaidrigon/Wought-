import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / "apki.env")


class _UnconfiguredCollection:
    """Fails fast on database use when MONGO_URL is not configured."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str):
        raise RuntimeError(
            f"MONGO_URL is not configured; cannot access collection '{self._name}.{attr}'."
        )


MONGO_URL = (os.getenv("MONGO_URL") or "").strip() or None

if MONGO_URL:
    client = AsyncIOMotorClient(MONGO_URL)
    db = client["movies"]
    users_collection = db["users"]
    favorites_collection = db["favorites"]
    progress_collection = db["watch_progress"]
    history_collection = db["watch_history"]
    opening_seen_collection = db["opening_seen"]
else:
    client = None
    db = None
    users_collection = _UnconfiguredCollection("users")
    favorites_collection = _UnconfiguredCollection("favorites")
    progress_collection = _UnconfiguredCollection("watch_progress")
    history_collection = _UnconfiguredCollection("watch_history")
    opening_seen_collection = _UnconfiguredCollection("opening_seen")

read_token = os.getenv("TMDB_READ_TOKEN")
fanart_key = os.getenv("FANART_API_KEY")
http_client = httpx.AsyncClient(timeout=20.0)
