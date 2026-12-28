"""Milestone A security and data-integrity tests."""

from __future__ import annotations

import importlib
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import accounts, roasts
from utils import create_access_token, decode_access_token, utc_now


class MilestoneASecurityTests(unittest.TestCase):
    def test_db_has_no_hardcoded_mongodb_uri(self) -> None:
        db_source = (Path(__file__).resolve().parent.parent / "db.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("mongodb+srv://", db_source)
        self.assertNotIn("mongodb://", db_source)

    def test_db_fails_safely_when_mongo_url_missing(self) -> None:
        original_db = sys.modules.pop("db", None)
        try:
            with patch.dict(os.environ, {"MONGO_URL": ""}, clear=False), \
                 patch("dotenv.load_dotenv", return_value=False):
                db_mod = importlib.import_module("db")
                self.assertIsNone(db_mod.MONGO_URL)
                self.assertIsNone(db_mod.client)
                with self.assertRaises(RuntimeError) as ctx:
                    _ = db_mod.users_collection.find_one
                self.assertIn("MONGO_URL", str(ctx.exception))
        finally:
            sys.modules.pop("db", None)
            if original_db is not None:
                sys.modules["db"] = original_db

    def test_utc_now_and_jwt_expiry_are_timezone_aware(self) -> None:
        now = utc_now()
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(now.tzinfo, timezone.utc)

        token = create_access_token({"sub": "user@gmail.com"}, "test-secret-key")
        payload = decode_access_token(token, "test-secret-key")
        self.assertEqual(payload["sub"], "user@gmail.com")
        self.assertGreater(payload["exp"], int(now.timestamp()))


class MilestoneATimestampTests(unittest.IsolatedAsyncioTestCase):
    async def test_favorite_and_opening_and_progress_write_utc_timestamps(self) -> None:
        fake_user = {"_id": "u1", "email": "user@gmail.com"}

        favorites = MagicMock()
        favorites.find_one = AsyncMock(return_value=None)
        favorites.insert_one = AsyncMock()

        progress = MagicMock()
        progress.find_one = AsyncMock(return_value=None)
        progress.update_one = AsyncMock()
        progress.delete_one = AsyncMock()

        history = MagicMock()
        history.find_one = AsyncMock(return_value=None)
        history.update_one = AsyncMock()

        opening_seen = MagicMock()
        opening_seen.update_one = AsyncMock()

        with patch.object(accounts, "favorites_collection", favorites), \
             patch.object(accounts, "progress_collection", progress), \
             patch.object(accounts, "history_collection", history), \
             patch.object(accounts, "opening_seen_collection", opening_seen):
            from schemas import FavoriteRequest, OpeningSeenRequest, ProgressRequest

            await accounts.add_favorite(
                FavoriteRequest(media_id="1", media_type="movie", title="Test"),
                current_user=fake_user,
            )
            fav_doc = favorites.insert_one.call_args.args[0]
            self.assertIsInstance(fav_doc["created_at"], datetime)
            self.assertEqual(fav_doc["created_at"].tzinfo, timezone.utc)

            await accounts.save_progress(
                ProgressRequest(
                    media_id="1",
                    media_type="movie",
                    title="Test",
                    current_time=120,
                    duration=600,
                ),
                current_user=fake_user,
            )
            prog_update = progress.update_one.call_args.args[1]["$set"]
            self.assertIsInstance(prog_update["updated_at"], datetime)
            self.assertEqual(prog_update["updated_at"].tzinfo, timezone.utc)

            await accounts.save_progress(
                ProgressRequest(
                    media_id="2",
                    media_type="tv",
                    media_source="anime",
                    title="Anime",
                    episode=1,
                    total_episodes=12,
                    current_time=1400,
                    duration=1420,
                ),
                current_user=fake_user,
            )
            anime_update = progress.update_one.call_args.args[1]["$set"]
            self.assertIsInstance(anime_update["updated_at"], datetime)
            self.assertEqual(anime_update["updated_at"].tzinfo, timezone.utc)
            self.assertEqual(anime_update["episode"], 2)

            await accounts.save_progress(
                ProgressRequest(
                    media_id="3",
                    media_type="movie",
                    title="Done",
                    current_time=590,
                    duration=600,
                ),
                current_user=fake_user,
            )
            hist_update = history.update_one.call_args.args[1]["$set"]
            self.assertIsInstance(hist_update["completed_at"], datetime)
            self.assertEqual(hist_update["completed_at"].tzinfo, timezone.utc)

            await accounts.mark_opening_seen(
                OpeningSeenRequest(media_id="1", media_type="movie", title="Test"),
                current_user=fake_user,
            )
            seen_update = opening_seen.update_one.call_args.args[1]["$set"]
            self.assertIsInstance(seen_update["seen_at"], datetime)
            self.assertEqual(seen_update["seen_at"].tzinfo, timezone.utc)


class MilestoneARoastProtectionTests(unittest.TestCase):
    def setUp(self) -> None:
        roasts._rate_buckets.clear()
        app = FastAPI()
        app.include_router(roasts.router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        roasts._rate_buckets.clear()

    def test_roast_rejects_empty_and_oversized_description(self) -> None:
        empty = self.client.post("/roast", json={"description": ""})
        self.assertEqual(empty.status_code, 422)

        oversized = self.client.post("/roast", json={"description": "x" * 4001})
        self.assertEqual(oversized.status_code, 422)

    def test_roast_rate_limits_excessive_requests(self) -> None:
        with patch.object(roasts, "generate_roast", new=AsyncMock(return_value="sarcastic")):
            for _ in range(roasts.ROAST_RATE_LIMIT_MAX_REQUESTS):
                resp = self.client.post("/roast", json={"description": "A normal synopsis."})
                self.assertEqual(resp.status_code, 200)

            blocked = self.client.post("/roast", json={"description": "One too many."})
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("Retry-After", blocked.headers)

    def test_roast_returns_502_without_leaking_error_details(self) -> None:
        with patch.object(roasts, "generate_roast", new=AsyncMock(side_effect=RuntimeError("secret"))):
            resp = self.client.post("/roast", json={"description": "A synopsis."})
            self.assertEqual(resp.status_code, 502)
            self.assertNotIn("secret", resp.text)


if __name__ == "__main__":
    unittest.main()
