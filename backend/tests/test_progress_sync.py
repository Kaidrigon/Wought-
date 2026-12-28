"""Unit tests for Step 1.2A / 1.2A.3 atomic progress synchronization.

NOTE: Uses an in-memory MongoDB-semantics fake collection supporting unique
identity constraints, conditional `$or` / `$lt` / `$lte` / `$ne` / `$exists`
filters, `DuplicateKeyError` on non-matching conditional upserts, `$inc`,
`$push` + `$slice`, cursor `.sort()`, and deterministic `asyncio.Event` hooks.
These tests prove our logic under controlled interleavings, NOT real MongoDB
Atlas multi-process concurrency, which remains unverified until run against a
live test MongoDB instance.
"""

from __future__ import annotations

import asyncio
import copy
import unittest
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from progress_sync import (
    MAX_RECENT_EVENT_IDS,
    _flush_pending_history_mirror,
    _flush_pending_reset_tombstone,
    apply_progress_event,
    repair_pending_history_mirrors,
)
from routers import accounts
from schemas import ProgressRequest


class _FakeMongoCollection:
    """In-memory single-document atomic MongoDB simulation."""

    def __init__(self, *, unique_identity: bool = True) -> None:
        self._docs: list[dict] = []
        self._unique_identity = unique_identity
        self._next_id = 1
        self.before_update_hook: Callable[[dict, dict, bool], Awaitable[None]] | None = None

    @staticmethod
    def _identity_key(doc: dict) -> tuple:
        return (doc.get("user_id"), doc.get("media_id"), doc.get("media_source"))

    @staticmethod
    def _get_field(doc: dict, dotted_key: str) -> tuple[bool, object]:
        parts = dotted_key.split(".")
        curr: object = doc
        for part in parts:
            if isinstance(curr, dict) and part in curr:
                curr = curr[part]
            else:
                return False, None
        return True, curr

    @classmethod
    def _matches(cls, doc: dict, flt: dict) -> bool:
        for key, cond in flt.items():
            if key == "$or":
                if not any(cls._matches(doc, sub) for sub in cond):
                    return False
                continue
            exists, val = cls._get_field(doc, key)
            if isinstance(cond, dict):
                if "$ne" in cond:
                    target = cond["$ne"]
                    if isinstance(val, list):
                        if target in val:
                            return False
                    elif val == target:
                        return False
                if "$exists" in cond:
                    if bool(cond["$exists"]) != exists:
                        return False
                if "$lt" in cond:
                    if not exists or val is None or not (val < cond["$lt"]):
                        return False
                if "$lte" in cond:
                    if not exists or val is None or not (val <= cond["$lte"]):
                        return False
            else:
                if val != cond:
                    return False
        return True

    @staticmethod
    def _apply_update(doc: dict, update: dict) -> None:
        for k, v in update.get("$set", {}).items():
            doc[k] = copy.deepcopy(v)
        for k in update.get("$unset", {}).keys():
            doc.pop(k, None)
        for k, delta in update.get("$inc", {}).items():
            doc[k] = int(doc.get(k) or 0) + int(delta)
        for k, spec in update.get("$push", {}).items():
            arr = list(doc.get(k) or [])
            if isinstance(spec, dict) and "$each" in spec:
                arr.extend(spec["$each"])
                if "$slice" in spec and spec["$slice"] < 0:
                    arr = arr[spec["$slice"]:]
            else:
                arr.append(spec)
            doc[k] = arr

    def find(self, flt: dict):
        matched = [copy.deepcopy(d) for d in self._docs if self._matches(d, flt)]

        class _Cursor:
            def __init__(self, items: list[dict]) -> None:
                self._items = items

            def sort(self, field: str, direction: int = 1):
                reverse = direction < 0
                self._items.sort(
                    key=lambda d: (d.get(field) is not None, str(d.get(field) or "")),
                    reverse=reverse,
                )
                return self

            async def to_list(self, length: int | None = None):
                return self._items[:length] if length is not None else self._items

        return _Cursor(matched)

    async def find_one(self, flt: dict) -> dict | None:
        for doc in self._docs:
            if self._matches(doc, flt):
                return copy.deepcopy(doc)
        return None

    async def insert_one(self, doc: dict) -> SimpleNamespace:
        await asyncio.sleep(0)
        if self._unique_identity:
            key = self._identity_key(doc)
            if any(self._identity_key(d) == key for d in self._docs):
                raise DuplicateKeyError("duplicate identity")
        stored = copy.deepcopy(doc)
        if "_id" not in stored:
            stored["_id"] = f"fake-{self._next_id}"
            self._next_id += 1
        self._docs.append(stored)
        return SimpleNamespace(inserted_id=stored["_id"])

    async def update_one(self, flt: dict, update: dict, upsert: bool = False) -> SimpleNamespace:
        if self.before_update_hook is not None:
            await self.before_update_hook(flt, update, upsert)
        await asyncio.sleep(0)
        for doc in self._docs:
            if self._matches(doc, flt):
                self._apply_update(doc, update)
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            new_doc = {
                k: copy.deepcopy(v)
                for k, v in flt.items()
                if k != "$or" and not isinstance(v, dict)
            }
            self._apply_update(new_doc, update)
            if self._unique_identity:
                key = self._identity_key(new_doc)
                if any(self._identity_key(d) == key for d in self._docs):
                    raise DuplicateKeyError("E11000 duplicate key error on conditional upsert")
            if "_id" not in new_doc:
                new_doc["_id"] = f"fake-{self._next_id}"
                self._next_id += 1
            self._docs.append(new_doc)
            return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=new_doc["_id"])
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def delete_one(self, flt: dict) -> SimpleNamespace:
        for idx, doc in enumerate(self._docs):
            if self._matches(doc, flt):
                self._docs.pop(idx)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def find_all(self) -> list[dict]:
        return copy.deepcopy(self._docs)


class ProgressSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.progress = _FakeMongoCollection()
        self.history = _FakeMongoCollection()
        self.user = {"_id": "user-1", "email": "u@gmail.com"}
        self.now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)

    async def test_legacy_request_without_event_id_remains_compatible(self) -> None:
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            resp = await accounts.save_progress(
                ProgressRequest(
                    media_id="movie:550",
                    media_type="movie",
                    title="Fight Club",
                    current_time=300,
                    duration=600,
                ),
                current_user=self.user,
            )
        self.assertEqual(resp, {"message": "Progress saved."})
        docs = self.progress.find_all()
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["current_time"], 300)

    async def test_rejects_invalid_event_id_and_malformed_timestamp(self) -> None:
        with self.assertRaises(HTTPException) as bad_id:
            await apply_progress_event(
                progress_col=self.progress,
                history_col=self.history,
                user_id="user-1",
                progress=ProgressRequest(
                    media_id="movie:1",
                    media_type="movie",
                    title="Test",
                    current_time=100,
                    duration=500,
                    event_id="bad id with spaces!",
                ),
                server_now=self.now,
            )
        self.assertEqual(bad_id.exception.status_code, 400)

        with self.assertRaises(HTTPException) as bad_ts:
            await apply_progress_event(
                progress_col=self.progress,
                history_col=self.history,
                user_id="user-1",
                progress=ProgressRequest(
                    media_id="movie:1",
                    media_type="movie",
                    title="Test",
                    current_time=100,
                    duration=500,
                    event_id="evt_valid_1",
                    client_created_at="not-a-date",
                ),
                server_now=self.now,
            )
        self.assertEqual(bad_ts.exception.status_code, 400)

    async def test_duplicate_event_id_is_idempotent_and_repairs_history_mirror(self) -> None:
        req = ProgressRequest(
            media_id="movie:550",
            media_type="movie",
            title="Fight Club",
            current_time=590,
            duration=600,
            event_id="evt_complete_1",
        )
        first = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=req,
            server_now=self.now,
        )
        self.assertEqual(first["outcome"], "applied")
        self.assertEqual(first["server_version"], 1)
        self.assertEqual(len(self.history.find_all()), 1)

        # Simulate crash between progress update and history mirror write:
        # mark pending_history_mirror=True and delete the watch_history entry.
        await self.history.delete_one({"user_id": "user-1", "media_id": "movie:550", "media_source": "cinema"})
        await self.progress.update_one(
            {"user_id": "user-1", "media_id": "movie:550", "media_source": "cinema"},
            {
                "$set": {
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": {
                        "event_id": "evt_complete_1",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "title": "Fight Club",
                        "poster": None,
                        "episode": None,
                        "season": None,
                        "completed_at": self.now.isoformat(),
                        "record_epoch": 0,
                        "server_version": 1,
                    },
                }
            },
        )
        self.assertEqual(len(self.history.find_all()), 0)

        replay = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=req,
            server_now=self.now + timedelta(seconds=10),
        )
        self.assertEqual(replay["outcome"], "duplicate_ignored")
        self.assertEqual(replay["server_version"], 1)
        self.assertEqual(replay["first_accepted_at"], self.now.isoformat())
        self.assertEqual(replay["effective_ordering_ts"], self.now.isoformat())
        # History mirror repaired safely on duplicate replay.
        self.assertEqual(len(self.history.find_all()), 1)
        self.assertFalse(self.progress.find_all()[0]["pending_history_mirror"])

    async def test_retry_preserves_original_ordering_timestamp_deterministically(self) -> None:
        created = self.now - timedelta(minutes=2)
        req_first = ProgressRequest(
            media_id="movie:88",
            media_type="movie",
            title="Retry Determinism",
            current_time=200,
            duration=600,
            event_id="evt_retry_det",
            client_created_at=created.isoformat(),
            client_sent_at=self.now.isoformat(),
        )
        first = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=req_first,
            server_now=self.now,
        )
        self.assertEqual(first["outcome"], "applied")

        # Lost ack retry arrives 30 minutes later with new server_now and even omitted client_sent_at.
        later = self.now + timedelta(minutes=30)
        req_retry = ProgressRequest(
            media_id="movie:88",
            media_type="movie",
            title="Retry Determinism",
            current_time=200,
            duration=600,
            event_id="evt_retry_det",
            client_created_at=created.isoformat(),
        )
        retry = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=req_retry,
            server_now=later,
        )
        self.assertEqual(retry["outcome"], "duplicate_ignored")
        self.assertEqual(retry["first_accepted_at"], first["first_accepted_at"])
        self.assertEqual(retry["effective_ordering_ts"], first["effective_ordering_ts"])

    async def test_evicted_old_event_cannot_beat_evicted_high_water_mark(self) -> None:
        t0 = self.now
        old_req = ProgressRequest(
            media_id="movie:55",
            media_type="movie",
            title="Watermark Test",
            current_time=100,
            duration=600,
            event_id="evt_very_old",
            client_created_at=t0.isoformat(),
            client_sent_at=t0.isoformat(),
        )
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=old_req,
            server_now=t0,
        )

        # Push > MAX_RECENT_EVENT_IDS newer events to evict evt_very_old completely.
        for i in range(1, MAX_RECENT_EVENT_IDS + 5):
            ti = t0 + timedelta(seconds=i * 5)
            await apply_progress_event(
                progress_col=self.progress,
                history_col=self.history,
                user_id="user-1",
                progress=ProgressRequest(
                    media_id="movie:55",
                    media_type="movie",
                    title="Watermark Test",
                    current_time=100 + i,
                    duration=600,
                    event_id=f"evt_newer_{i}",
                    client_created_at=ti.isoformat(),
                    client_sent_at=ti.isoformat(),
                ),
                server_now=ti,
            )

        doc = self.progress.find_all()[0]
        self.assertNotIn("evt_very_old", doc["recent_event_ids"])
        self.assertIn("evicted_high_water_ts", doc)

        # Replay evicted event far in the future without client_sent_at.
        replay_after_eviction = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:55",
                media_type="movie",
                title="Watermark Test",
                current_time=500,
                duration=600,
                event_id="evt_very_old",
                client_created_at=t0.isoformat(),
            ),
            server_now=t0 + timedelta(days=30),
        )
        self.assertEqual(replay_after_eviction["outcome"], "stale_ignored")
        self.assertEqual(
            self.progress.find_all()[0]["current_time"],
            100 + MAX_RECENT_EVENT_IDS + 4,
        )

    async def test_pending_history_mirror_recovers_even_after_later_event_and_get_history(self) -> None:
        # Step 1: Complete movie E1.
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:300",
                media_type="movie",
                title="Crash Movie",
                current_time=595,
                duration=600,
                event_id="evt_c_e1",
                record_epoch=0,
            ),
            server_now=self.now,
        )

        # Step 2: Simulate crash BEFORE watch_history updated (durable marker still pending).
        await self.history.delete_one({"user_id": "user-1", "media_id": "movie:300", "media_source": "cinema"})
        await self.progress.update_one(
            {"user_id": "user-1", "media_id": "movie:300", "media_source": "cinema"},
            {
                "$set": {
                    "last_applied_event_id": "evt_some_later_event",
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": {
                        "event_id": "evt_c_e1",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "title": "Crash Movie",
                        "poster": None,
                        "episode": None,
                        "season": None,
                        "completed_at": self.now.isoformat(),
                        "record_epoch": 0,
                        "server_version": 1,
                    },
                }
            },
        )
        self.assertEqual(len(self.history.find_all()), 0)

        # Step 3: Even if last_applied_event_id was overwritten by E2, GET /history heals it!
        repaired = await repair_pending_history_mirrors(self.progress, self.history, "user-1")
        self.assertEqual(repaired, 1)
        self.assertEqual(len(self.history.find_all()), 1)
        self.assertEqual(self.history.find_all()[0]["title"], "Crash Movie")
        self.assertFalse(self.progress.find_all()[0]["pending_history_mirror"])

        # Step 4: Verify explicit reset never resurrects an older-epoch pending snapshot.
        await self.history.delete_one({"user_id": "user-1", "media_id": "movie:300", "media_source": "cinema"})
        await self.progress.update_one(
            {"user_id": "user-1", "media_id": "movie:300", "media_source": "cinema"},
            {
                "$set": {
                    "record_epoch": 1,
                    "completed": False,
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": {
                        "event_id": "evt_old_epoch",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "title": "Crash Movie",
                        "poster": None,
                        "episode": None,
                        "season": None,
                        "completed_at": self.now.isoformat(),
                        "record_epoch": 0,
                        "server_version": 1,
                    },
                }
            },
        )
        await repair_pending_history_mirrors(self.progress, self.history, "user-1")
        self.assertEqual(len(self.history.find_all()), 0)
        self.assertFalse(self.progress.find_all()[0]["pending_history_mirror"])

    async def test_sticky_completion_and_explicit_reset_epoch_protection(self) -> None:
        # Complete in epoch 0.
        c = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:10",
                media_type="movie",
                title="Film",
                current_time=595,
                duration=600,
                event_id="evt_done_0",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        self.assertEqual(c["outcome"], "applied")

        # Non-reset upsert in same epoch cannot revert completion.
        revert = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:10",
                media_type="movie",
                title="Film",
                current_time=200,
                duration=600,
                event_id="evt_late_upsert",
                record_epoch=0,
                client_created_at=(self.now + timedelta(minutes=5)).isoformat(),
            ),
            server_now=self.now + timedelta(minutes=5),
        )
        self.assertEqual(revert["outcome"], "stale_ignored")
        self.assertTrue(revert["authoritative_record"]["completed"])

        # Explicit reset advances epoch -> 1 and writes a durable hidden tombstone.
        reset = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:10",
                media_type="movie",
                title="Film",
                current_time=0,
                duration=600,
                event_id="evt_reset_1",
                record_epoch=0,
                explicit_reset=True,
            ),
            server_now=self.now + timedelta(minutes=6),
        )
        self.assertEqual(reset["outcome"], "applied")
        self.assertEqual(reset["record_epoch"], 1)
        self.assertFalse(reset["authoritative_record"]["completed"])
        hist_docs = self.history.find_all()
        self.assertEqual(len(hist_docs), 1)
        self.assertTrue(hist_docs[0]["deleted"])
        self.assertEqual(hist_docs[0]["record_epoch"], 1)

        # Even if event_id rotates completely out of recent_event_ids, old epoch is rejected permanently!
        for i in range(MAX_RECENT_EVENT_IDS + 5):
            await apply_progress_event(
                progress_col=self.progress,
                history_col=self.history,
                user_id="user-1",
                progress=ProgressRequest(
                    media_id="movie:10",
                    media_type="movie",
                    title="Film",
                    current_time=100 + i,
                    duration=600,
                    event_id=f"evt_epoch1_{i}",
                    record_epoch=1,
                    client_created_at=(self.now + timedelta(minutes=7, seconds=i)).isoformat(),
                ),
                server_now=self.now + timedelta(minutes=7, seconds=i),
            )

        stale_epoch_replay = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:10",
                media_type="movie",
                title="Film",
                current_time=595,
                duration=600,
                event_id="evt_done_0",
                record_epoch=0,
            ),
            server_now=self.now + timedelta(days=40),
        )
        self.assertEqual(stale_epoch_replay["outcome"], "stale_epoch")
        self.assertEqual(stale_epoch_replay["record_epoch"], 1)
        self.assertEqual(len(self.progress.find_all()[0]["recent_event_ids"]), MAX_RECENT_EVENT_IDS)

    async def test_clock_skew_future_device_cannot_win_over_newer_server_state(self) -> None:
        # Device A saves real progress at server_now.
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:77",
                media_type="movie",
                title="Skew Test",
                current_time=400,
                duration=600,
                event_id="evt_a",
                client_created_at=self.now.isoformat(),
                client_sent_at=self.now.isoformat(),
            ),
            server_now=self.now,
        )

        # Device B clock is set to year 2099, created event 2 minutes before sending.
        skewed_res = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:77",
                media_type="movie",
                title="Skew Test",
                current_time=120,
                duration=600,
                event_id="evt_skew_b",
                client_created_at="2099-01-01T00:00:00Z",
                client_sent_at="2099-01-01T00:02:00Z",
            ),
            server_now=self.now + timedelta(seconds=30),
        )
        # Effective time is (now + 30s) - 120s = now - 90s < now -> rejected as stale!
        self.assertEqual(skewed_res["outcome"], "stale_ignored")
        self.assertEqual(skewed_res["authoritative_record"]["current_time"], 400)

    async def test_anime_completion_auto_advances_episode(self) -> None:
        res = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="154587",
                media_type="tv",
                media_source="anime",
                title="Frieren",
                episode=3,
                total_episodes=28,
                current_time=1400,
                duration=1420,
                event_id="evt_anime_ep3",
            ),
            server_now=self.now,
        )
        self.assertEqual(res["outcome"], "applied")
        self.assertEqual(res["next_episode"], 4)
        self.assertEqual(res["authoritative_record"]["episode"], 4)
        self.assertFalse(res["authoritative_record"]["completed"])

    async def test_concurrent_duplicate_submissions_apply_exactly_once(self) -> None:
        req = ProgressRequest(
            media_id="movie:999",
            media_type="movie",
            title="Race Test",
            current_time=250,
            duration=600,
            event_id="evt_race_1",
        )
        results = await asyncio.gather(
            *[
                apply_progress_event(
                    progress_col=self.progress,
                    history_col=self.history,
                    user_id="user-1",
                    progress=req,
                    server_now=self.now,
                )
                for _ in range(6)
            ]
        )
        applied = [r for r in results if r["outcome"] == "applied"]
        dups = [r for r in results if r["outcome"] == "duplicate_ignored"]
        self.assertEqual(len(applied), 1)
        self.assertEqual(len(dups), 5)
        self.assertEqual(self.progress.find_all()[0]["server_version"], 1)

    # ------------------------------------------------------------------
    # Step 1.2A.3 regression tests (T1-T8) using deterministic barriers
    # ------------------------------------------------------------------

    async def test_t1_reset_resurrection_blocked_by_tombstone(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:101", "media_source": "cinema"}
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:101",
                media_type="movie",
                title="Ghost Movie",
                current_time=595,
                duration=600,
                event_id="evt_t1_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        # Simulate crash before history write completed.
        await self.history.delete_one(identity)
        snapshot = {
            "event_id": "evt_t1_comp",
            "media_type": "movie",
            "media_source": "cinema",
            "title": "Ghost Movie",
            "poster": None,
            "episode": None,
            "season": None,
            "completed_at": self.now.isoformat(),
            "record_epoch": 0,
            "server_version": 1,
        }
        await self.progress.update_one(
            identity,
            {"$set": {"pending_history_mirror": True, "history_mirror_snapshot": snapshot}},
        )
        stale_prog_doc = await self.progress.find_one(identity)
        self.assertIsNotNone(stale_prog_doc)

        paused = asyncio.Event()
        release = asyncio.Event()

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("deleted") is False and not paused.is_set():
                paused.set()
                await release.wait()

        self.history.before_update_hook = _hook
        repair_task = asyncio.create_task(
            _flush_pending_history_mirror(self.progress, self.history, stale_prog_doc)
        )
        await paused.wait()

        # Process B runs explicit reset while Process A is paused after reading snapshot.
        reset_ack = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:101",
                media_type="movie",
                title="Ghost Movie",
                current_time=0,
                duration=600,
                event_id="evt_t1_reset",
                record_epoch=0,
                explicit_reset=True,
            ),
            server_now=self.now + timedelta(minutes=2),
        )
        self.assertEqual(reset_ack["record_epoch"], 1)

        # Resume stale repair A.
        release.set()
        repair_status = await repair_task
        self.history.before_update_hook = None
        self.assertEqual(repair_status, "superseded")

        # Verify durable tombstone won and GET /history does not return old completion.
        hist_docs = self.history.find_all()
        self.assertEqual(len(hist_docs), 1)
        self.assertTrue(hist_docs[0]["deleted"])
        self.assertEqual(hist_docs[0]["record_epoch"], 1)
        self.assertEqual(hist_docs[0]["server_version"], 2)

        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            visible = await accounts.get_history(current_user=self.user)
        self.assertEqual(visible, [])
        self.assertFalse(self.progress.find_all()[0]["pending_history_mirror"])

    async def test_t2_older_repair_cannot_overwrite_newer_completion(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:102", "media_source": "cinema"}
        old_snapshot = {
            "event_id": "evt_t2_old",
            "media_type": "movie",
            "media_source": "cinema",
            "title": "Old Snapshot Title",
            "poster": None,
            "episode": None,
            "season": None,
            "completed_at": self.now.isoformat(),
            "record_epoch": 0,
            "server_version": 1,
        }
        new_snapshot = {
            "event_id": "evt_t2_new",
            "media_type": "movie",
            "media_source": "cinema",
            "title": "Newer Completion Title",
            "poster": None,
            "episode": None,
            "season": None,
            "completed_at": (self.now + timedelta(minutes=5)).isoformat(),
            "record_epoch": 1,
            "server_version": 3,
        }
        await self.progress.insert_one(
            {
                **identity,
                "record_epoch": 0,
                "server_version": 1,
                "completed": True,
                "pending_history_mirror": True,
                "history_mirror_snapshot": old_snapshot,
            }
        )
        old_prog_doc = await self.progress.find_one(identity)

        paused = asyncio.Event()
        release = asyncio.Event()

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("last_applied_event_id") == "evt_t2_old":
                paused.set()
                await release.wait()

        self.history.before_update_hook = _hook
        old_task = asyncio.create_task(
            _flush_pending_history_mirror(self.progress, self.history, old_prog_doc)
        )
        await paused.wait()

        # Newer epoch/version completion lands in watch_history AND sets a newer pending marker.
        await self.history.update_one(
            identity,
            {
                "$set": {
                    **identity,
                    "media_type": "movie",
                    "title": "Newer Completion Title",
                    "completed_at": self.now + timedelta(minutes=5),
                    "record_epoch": 1,
                    "server_version": 3,
                    "last_applied_event_id": "evt_t2_new",
                    "deleted": False,
                }
            },
            upsert=True,
        )
        await self.progress.update_one(
            identity,
            {
                "$set": {
                    "record_epoch": 1,
                    "server_version": 3,
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": new_snapshot,
                }
            },
        )

        release.set()
        old_status = await old_task
        self.history.before_update_hook = None
        self.assertEqual(old_status, "superseded")

        # Newer completion preserved AND newer pending snapshot marker NOT cleared by old repair!
        hist = await self.history.find_one(identity)
        self.assertEqual(hist["title"], "Newer Completion Title")
        self.assertEqual(hist["record_epoch"], 1)
        self.assertEqual(hist["server_version"], 3)
        prog = await self.progress.find_one(identity)
        self.assertTrue(prog["pending_history_mirror"])
        self.assertEqual(prog["history_mirror_snapshot"]["event_id"], "evt_t2_new")

    async def test_t3_get_history_repair_vs_concurrent_reset(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:103", "media_source": "cinema"}
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:103",
                media_type="movie",
                title="GET History Race",
                current_time=595,
                duration=600,
                event_id="evt_t3_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        await self.history.delete_one(identity)
        await self.progress.update_one(
            identity,
            {
                "$set": {
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": {
                        "event_id": "evt_t3_comp",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "title": "GET History Race",
                        "poster": None,
                        "episode": None,
                        "season": None,
                        "completed_at": self.now.isoformat(),
                        "record_epoch": 0,
                        "server_version": 1,
                    },
                }
            },
        )

        paused = asyncio.Event()
        release = asyncio.Event()

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("deleted") is False and not paused.is_set():
                paused.set()
                await release.wait()

        self.history.before_update_hook = _hook
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            get_task = asyncio.create_task(accounts.get_history(current_user=self.user))
            await paused.wait()

            await apply_progress_event(
                progress_col=self.progress,
                history_col=self.history,
                user_id="user-1",
                progress=ProgressRequest(
                    media_id="movie:103",
                    media_type="movie",
                    title="GET History Race",
                    current_time=0,
                    duration=600,
                    event_id="evt_t3_reset",
                    record_epoch=0,
                    explicit_reset=True,
                ),
                server_now=self.now + timedelta(minutes=1),
            )

            release.set()
            visible = await get_task
        self.history.before_update_hook = None

        self.assertEqual(visible, [])
        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 1)

    async def test_t4_concurrent_duplicate_repairs_are_idempotent(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:104", "media_source": "cinema"}
        doc = {
            **identity,
            "record_epoch": 0,
            "server_version": 1,
            "completed": True,
            "pending_history_mirror": True,
            "history_mirror_snapshot": {
                "event_id": "evt_t4_dup",
                "media_type": "movie",
                "media_source": "cinema",
                "title": "Idempotent Repair",
                "poster": None,
                "episode": None,
                "season": None,
                "completed_at": self.now.isoformat(),
                "record_epoch": 0,
                "server_version": 1,
            },
        }
        await self.progress.insert_one(doc)
        results = await asyncio.gather(
            *[
                _flush_pending_history_mirror(self.progress, self.history, copy.deepcopy(doc))
                for _ in range(4)
            ]
        )
        self.assertTrue(all(r in ("applied", "already_applied") for r in results))
        hist_docs = self.history.find_all()
        self.assertEqual(len(hist_docs), 1)
        self.assertFalse(hist_docs[0]["deleted"])
        self.assertEqual(hist_docs[0]["last_applied_event_id"], "evt_t4_dup")
        prog = await self.progress.find_one(identity)
        self.assertFalse(prog["pending_history_mirror"])
        self.assertNotIn("history_mirror_snapshot", prog)

    async def test_t5_crash_after_history_write_before_marker_clear(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:105", "media_source": "cinema"}
        await self.history.insert_one(
            {
                **identity,
                "media_type": "movie",
                "title": "Half-Finished Crash",
                "completed_at": self.now,
                "record_epoch": 0,
                "server_version": 1,
                "last_applied_event_id": "evt_t5_crash",
                "deleted": False,
            }
        )
        await self.progress.insert_one(
            {
                **identity,
                "record_epoch": 0,
                "server_version": 1,
                "completed": True,
                "pending_history_mirror": True,
                "history_mirror_snapshot": {
                    "event_id": "evt_t5_crash",
                    "media_type": "movie",
                    "media_source": "cinema",
                    "title": "Half-Finished Crash",
                    "poster": None,
                    "episode": None,
                    "season": None,
                    "completed_at": self.now.isoformat(),
                    "record_epoch": 0,
                    "server_version": 1,
                },
            }
        )
        repaired = await repair_pending_history_mirrors(self.progress, self.history, "user-1")
        self.assertEqual(repaired, 1)
        prog = await self.progress.find_one(identity)
        self.assertFalse(prog["pending_history_mirror"])
        self.assertNotIn("history_mirror_snapshot", prog)
        self.assertEqual(len(self.history.find_all()), 1)

    async def test_t6_duplicate_key_error_classification_all_three_cases(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:106", "media_source": "cinema"}
        snapshot = {
            "event_id": "evt_t6_snap",
            "media_type": "movie",
            "media_source": "cinema",
            "title": "DKE Test",
            "poster": None,
            "episode": None,
            "season": None,
            "completed_at": self.now.isoformat(),
            "record_epoch": 0,
            "server_version": 2,
        }

        async def _reset_progress() -> dict:
            await self.progress.delete_one(identity)
            doc = {
                **identity,
                "record_epoch": 0,
                "server_version": 2,
                "completed": True,
                "pending_history_mirror": True,
                "history_mirror_snapshot": copy.deepcopy(snapshot),
            }
            await self.progress.insert_one(doc)
            return doc

        async def _raise_dke(flt: dict, update: dict, upsert: bool) -> None:
            raise DuplicateKeyError("simulated E11000")

        # 6a: Existing doc demonstrably supersedes snapshot -> clear marker.
        prog = await _reset_progress()
        await self.history.insert_one(
            {**identity, "record_epoch": 1, "server_version": 1, "deleted": True}
        )
        self.history.before_update_hook = _raise_dke
        self.assertEqual(
            await _flush_pending_history_mirror(self.progress, self.history, prog),
            "superseded",
        )
        self.assertFalse((await self.progress.find_one(identity))["pending_history_mirror"])

        # 6b: Existing doc equals exact same snapshot -> clear marker.
        prog = await _reset_progress()
        await self.history.delete_one(identity)
        await self.history.insert_one(
            {
                **identity,
                "record_epoch": 0,
                "server_version": 2,
                "deleted": False,
                "last_applied_event_id": "evt_t6_snap",
            }
        )
        self.assertEqual(
            await _flush_pending_history_mirror(self.progress, self.history, prog),
            "already_applied",
        )
        self.assertFalse((await self.progress.find_one(identity))["pending_history_mirror"])

        # 6c: Older, missing, legacy, or ambiguous event_id -> RETAIN pending marker!
        unproven_docs = [
            {"record_epoch": 0, "server_version": 1, "deleted": False},  # older
            None,  # missing
            {"title": "Legacy Without Epoch"},  # legacy (no record_epoch)
            {
                "record_epoch": 0,
                "server_version": 2,
                "deleted": False,
                "last_applied_event_id": "evt_different_id",
            },  # ambiguous same version
        ]
        for unproven in unproven_docs:
            prog = await _reset_progress()
            await self.history.delete_one(identity)
            if unproven is not None:
                await self.history.insert_one({**identity, **unproven})
            status = await _flush_pending_history_mirror(self.progress, self.history, prog)
            self.assertEqual(status, "retry_needed")
            after = await self.progress.find_one(identity)
            self.assertTrue(after["pending_history_mirror"])
            self.assertEqual(after["history_mirror_snapshot"]["event_id"], "evt_t6_snap")

        self.history.before_update_hook = None

    async def test_t7_manual_delete_history_tombstone_blocks_pending_mirror(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:107", "media_source": "cinema"}
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:107",
                media_type="movie",
                title="Manual Delete Target",
                current_time=595,
                duration=600,
                event_id="evt_t7_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        # Keep a stale pending mirror snapshot in flight.
        await self.progress.update_one(
            identity,
            {
                "$set": {
                    "pending_history_mirror": True,
                    "history_mirror_snapshot": {
                        "event_id": "evt_t7_comp",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "title": "Manual Delete Target",
                        "poster": None,
                        "episode": None,
                        "season": None,
                        "completed_at": self.now.isoformat(),
                        "record_epoch": 0,
                        "server_version": 1,
                    },
                }
            },
        )
        stale_prog_doc = await self.progress.find_one(identity)

        paused = asyncio.Event()
        release = asyncio.Event()

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("deleted") is False and not paused.is_set():
                paused.set()
                await release.wait()

        self.history.before_update_hook = _hook
        repair_task = asyncio.create_task(
            _flush_pending_history_mirror(self.progress, self.history, stale_prog_doc)
        )
        await paused.wait()

        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            resp = await accounts.delete_history("movie:107", current_user=self.user)
            self.assertEqual(resp, {"message": "History item removed"})
            with self.assertRaises(HTTPException) as exc:
                await accounts.delete_history("movie:107", current_user=self.user)
            self.assertEqual(exc.exception.status_code, 404)

        release.set()
        repair_status = await repair_task
        self.history.before_update_hook = None
        self.assertEqual(repair_status, "superseded")

        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 0)
        self.assertEqual(hist["server_version"], 2)

        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            visible = await accounts.get_history(current_user=self.user)
        self.assertEqual(visible, [])

    async def test_t8_legacy_history_and_progress_compatibility(self) -> None:
        # Legacy history record without record_epoch, server_version, deleted, or media_source.
        await self.history.insert_one(
            {
                "user_id": "user-1",
                "media_id": "movie:legacy",
                "media_type": "movie",
                "title": "Legacy Film",
                "completed_at": self.now,
            }
        )
        # Modern history record with internal sync metadata that should not leak.
        await self.history.insert_one(
            {
                "user_id": "user-1",
                "media_id": "movie:modern",
                "media_type": "movie",
                "media_source": "cinema",
                "title": "Modern Film",
                "completed_at": self.now + timedelta(minutes=1),
                "deleted": False,
                "record_epoch": 1,
                "server_version": 2,
                "last_applied_event_id": "evt_mod",
            }
        )
        # Hidden tombstone must never be returned.
        await self.history.insert_one(
            {
                "user_id": "user-1",
                "media_id": "movie:gone",
                "media_type": "movie",
                "media_source": "cinema",
                "deleted": True,
                "record_epoch": 1,
                "server_version": 2,
                "reset_at": self.now,
            }
        )

        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            items = await accounts.get_history(media_source="cinema", current_user=self.user)
            self.assertEqual({d["media_id"] for d in items}, {"movie:legacy", "movie:modern"})
            for item in items:
                for hidden_key in ("deleted", "reset_at", "record_epoch", "server_version", "last_applied_event_id"):
                    self.assertNotIn(hidden_key, item)

            # Manual delete on legacy history doc creates tombstone and hides it.
            del_resp = await accounts.delete_history("movie:legacy", current_user=self.user)
            self.assertEqual(del_resp, {"message": "History item removed"})
            after_del = await accounts.get_history(media_source="cinema", current_user=self.user)
            self.assertEqual([d["media_id"] for d in after_del], ["movie:modern"])

            # Legacy POST /progress without event_id stays unchanged.
            legacy_prog = await accounts.save_progress(
                ProgressRequest(
                    media_id="movie:legacy_p",
                    media_type="movie",
                    title="Legacy Progress",
                    current_time=200,
                    duration=600,
                ),
                current_user=self.user,
            )
            self.assertEqual(legacy_prog, {"message": "Progress saved."})

    # ------------------------------------------------------------------
    # Step 1.2A.4 regression tests (R1-R6)
    # ------------------------------------------------------------------

    async def test_r1_failed_reset_tombstone_recovered_by_get_history(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:201", "media_source": "cinema"}
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:201",
                media_type="movie",
                title="Transient Reset Failure",
                current_time=595,
                duration=600,
                event_id="evt_r1_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        self.assertEqual(len(self.history.find_all()), 1)

        # Fail the watch_history tombstone write during explicit reset.
        async def _fail_tombstone(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("deleted") is True:
                raise RuntimeError("simulated mongo outage")

        self.history.before_update_hook = _fail_tombstone
        reset_ack = await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:201",
                media_type="movie",
                title="Transient Reset Failure",
                current_time=0,
                duration=600,
                event_id="evt_r1_reset",
                record_epoch=0,
                explicit_reset=True,
            ),
            server_now=self.now + timedelta(minutes=1),
        )
        self.assertEqual(reset_ack["outcome"], "applied")
        self.assertEqual(reset_ack["record_epoch"], 1)

        # Marker MUST remain pending in watch_progress while watch_history still holds old completion.
        prog_after_fail = await self.progress.find_one(identity)
        self.assertTrue(prog_after_fail["pending_reset_tombstone"])
        self.assertEqual(prog_after_fail["reset_tombstone_snapshot"]["event_id"], "evt_r1_reset")
        self.assertFalse((await self.history.find_one(identity)).get("deleted", False))

        # Even while recovery is STILL failing, GET /history must NOT expose the old pre-reset completion.
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            hidden_during_outage = await accounts.get_history(current_user=self.user)
        self.assertEqual(hidden_during_outage, [])
        self.assertTrue((await self.progress.find_one(identity))["pending_reset_tombstone"])

        # Restore history DB; subsequent GET /history recovers the tombstone and clears the marker.
        self.history.before_update_hook = None
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            visible_after_recovery = await accounts.get_history(current_user=self.user)
        self.assertEqual(visible_after_recovery, [])

        prog_after_recovery = await self.progress.find_one(identity)
        self.assertFalse(prog_after_recovery["pending_reset_tombstone"])
        self.assertNotIn("reset_tombstone_snapshot", prog_after_recovery)
        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 1)
        self.assertEqual(hist["server_version"], 2)

    async def test_r2_reset_recovery_retried_multiple_times_is_idempotent(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:202", "media_source": "cinema"}
        reset_snapshot = {
            "event_id": "evt_r2_reset",
            "media_type": "movie",
            "media_source": "cinema",
            "record_epoch": 1,
            "server_version": 2,
            "reset_at": self.now.isoformat(),
        }
        prog_doc = {
            **identity,
            "record_epoch": 1,
            "server_version": 2,
            "completed": False,
            "pending_reset_tombstone": True,
            "reset_tombstone_snapshot": reset_snapshot,
        }
        await self.progress.insert_one(prog_doc)

        first = await _flush_pending_reset_tombstone(self.progress, self.history, copy.deepcopy(prog_doc))
        second = await _flush_pending_reset_tombstone(self.progress, self.history, copy.deepcopy(prog_doc))
        repaired_again = await repair_pending_history_mirrors(self.progress, self.history, "user-1")

        self.assertEqual(first, "applied")
        self.assertEqual(second, "applied")
        self.assertEqual(repaired_again, 0)

        hist_docs = self.history.find_all()
        self.assertEqual(len(hist_docs), 1)
        self.assertTrue(hist_docs[0]["deleted"])
        self.assertEqual(hist_docs[0]["record_epoch"], 1)
        self.assertEqual(hist_docs[0]["server_version"], 2)
        self.assertFalse((await self.progress.find_one(identity))["pending_reset_tombstone"])

    async def test_r3_older_reset_recovery_cannot_clear_newer_reset_marker(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:203", "media_source": "cinema"}
        older_snapshot = {
            "event_id": "evt_r3_reset_1",
            "media_type": "movie",
            "media_source": "cinema",
            "record_epoch": 1,
            "server_version": 2,
            "reset_at": self.now.isoformat(),
        }
        newer_snapshot = {
            "event_id": "evt_r3_reset_2",
            "media_type": "movie",
            "media_source": "cinema",
            "record_epoch": 2,
            "server_version": 4,
            "reset_at": (self.now + timedelta(minutes=5)).isoformat(),
        }
        await self.progress.insert_one(
            {
                **identity,
                "record_epoch": 1,
                "server_version": 2,
                "completed": False,
                "pending_reset_tombstone": True,
                "reset_tombstone_snapshot": older_snapshot,
            }
        )
        stale_prog_doc = await self.progress.find_one(identity)

        paused = asyncio.Event()
        release = asyncio.Event()

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            if update.get("$set", {}).get("record_epoch") == 1 and not paused.is_set():
                paused.set()
                await release.wait()

        self.history.before_update_hook = _hook
        older_task = asyncio.create_task(
            _flush_pending_reset_tombstone(self.progress, self.history, stale_prog_doc)
        )
        await paused.wait()

        # Newer reset advances progress marker & writes newer tombstone in watch_history.
        await self.progress.update_one(
            identity,
            {
                "$set": {
                    "record_epoch": 2,
                    "server_version": 4,
                    "pending_reset_tombstone": True,
                    "reset_tombstone_snapshot": newer_snapshot,
                }
            },
        )
        await self.history.update_one(
            identity,
            {
                "$set": {
                    **identity,
                    "deleted": True,
                    "record_epoch": 2,
                    "server_version": 4,
                    "reset_at": self.now + timedelta(minutes=5),
                }
            },
            upsert=True,
        )

        release.set()
        old_status = await older_task
        self.history.before_update_hook = None
        self.assertEqual(old_status, "superseded")

        # Newer tombstone AND newer pending marker must BOTH survive untouched!
        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 2)
        self.assertEqual(hist["server_version"], 4)
        prog = await self.progress.find_one(identity)
        self.assertTrue(prog["pending_reset_tombstone"])
        self.assertEqual(prog["reset_tombstone_snapshot"]["event_id"], "evt_r3_reset_2")

    async def test_r4_legacy_post_progress_cannot_overwrite_reset_tombstone(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:204", "media_source": "cinema"}
        # Complete then explicitly reset so a durable tombstone exists.
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:204",
                media_type="movie",
                title="Tombstone Protected",
                current_time=595,
                duration=600,
                event_id="evt_r4_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:204",
                media_type="movie",
                title="Tombstone Protected",
                current_time=0,
                duration=600,
                event_id="evt_r4_reset",
                record_epoch=0,
                explicit_reset=True,
            ),
            server_now=self.now + timedelta(minutes=1),
        )

        # Legacy POST /progress completion (no event_id, no record_epoch).
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            resp = await accounts.save_progress(
                ProgressRequest(
                    media_id="movie:204",
                    media_type="movie",
                    title="Tombstone Protected",
                    current_time=599,
                    duration=600,
                    completed=True,
                ),
                current_user=self.user,
            )
            self.assertIn("message", resp)
            visible = await accounts.get_history(current_user=self.user)

        self.assertEqual(visible, [])
        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 1)
        self.assertEqual(hist["server_version"], 2)
        self.assertNotIn("completed_at", hist)
        # watch_progress epoch record MUST NOT have been deleted by legacy path!
        prog = await self.progress.find_one(identity)
        self.assertIsNotNone(prog)
        self.assertEqual(prog["record_epoch"], 1)

    async def test_r5_legacy_post_progress_without_tombstone_keeps_existing_behavior(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:205", "media_source": "cinema"}
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            save_resp = await accounts.save_progress(
                ProgressRequest(
                    media_id="movie:205",
                    media_type="movie",
                    title="Legacy Complete Film",
                    current_time=590,
                    duration=600,
                ),
                current_user=self.user,
            )
            visible = await accounts.get_history(current_user=self.user)

        self.assertEqual(save_resp, {"message": "Content added to Watch History."})
        self.assertEqual(len(visible), 1)
        self.assertEqual(visible[0]["media_id"], "movie:205")
        self.assertEqual(visible[0]["title"], "Legacy Complete Film")
        self.assertIsNone(await self.progress.find_one(identity))

    async def test_r6_concurrent_pending_reset_recovery_and_history_reads(self) -> None:
        identity = {"user_id": "user-1", "media_id": "movie:206", "media_source": "cinema"}
        await apply_progress_event(
            progress_col=self.progress,
            history_col=self.history,
            user_id="user-1",
            progress=ProgressRequest(
                media_id="movie:206",
                media_type="movie",
                title="Concurrent Reset Read",
                current_time=595,
                duration=600,
                event_id="evt_r6_comp",
                record_epoch=0,
            ),
            server_now=self.now,
        )
        # Simulate crash where watch_progress has reset + pending_reset_tombstone=True
        # while watch_history STILL holds the old epoch-0 completion.
        await self.progress.update_one(
            identity,
            {
                "$set": {
                    "record_epoch": 1,
                    "server_version": 2,
                    "completed": False,
                    "pending_history_mirror": False,
                    "pending_reset_tombstone": True,
                    "reset_tombstone_snapshot": {
                        "event_id": "evt_r6_reset",
                        "media_type": "movie",
                        "media_source": "cinema",
                        "record_epoch": 1,
                        "server_version": 2,
                        "reset_at": (self.now + timedelta(minutes=1)).isoformat(),
                    },
                },
                "$unset": {"history_mirror_snapshot": ""},
            },
        )

        paused = asyncio.Event()
        release = asyncio.Event()
        call_count = 0

        async def _hook(flt: dict, update: dict, upsert: bool) -> None:
            nonlocal call_count
            if update.get("$set", {}).get("deleted") is True:
                call_count += 1
                if call_count == 1:
                    paused.set()
                    await release.wait()

        self.history.before_update_hook = _hook
        with patch.object(accounts, "progress_collection", self.progress), \
             patch.object(accounts, "history_collection", self.history):
            task_a = asyncio.create_task(accounts.get_history(current_user=self.user))
            await paused.wait()
            # Concurrent reader B completes while A is paused in tombstone recovery.
            result_b = await accounts.get_history(current_user=self.user)
            release.set()
            result_a = await task_a
        self.history.before_update_hook = None

        self.assertEqual(result_b, [])
        self.assertEqual(result_a, [])
        hist = await self.history.find_one(identity)
        self.assertTrue(hist["deleted"])
        self.assertEqual(hist["record_epoch"], 1)
        self.assertEqual(hist["server_version"], 2)
        self.assertFalse((await self.progress.find_one(identity))["pending_reset_tombstone"])


if __name__ == "__main__":
    unittest.main()
