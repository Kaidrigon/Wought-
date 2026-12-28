"""Single-document atomic progress synchronization engine (Step 1.2A.1 hardened).

Zero-budget design (no multi-document transactions, no Redis, no paid queues):
- All idempotency, ordering, and mirror-recovery metadata live directly on the
  single `watch_progress` document so conditional CAS updates are strictly
  atomic even on MongoDB free-tier or standalone instances.
- Completed evented records stay in `watch_progress` with `completed: True` as
  durable epoch/dedup tombstones (hidden from `GET /progress`).
- Timestamps are explicitly separated:
  - `event_created_at` (`client_created_at`): immutable client creation time.
  - `retry_sent_at` (`client_sent_at`): informational transmit time used solely
    to estimate clock skew against `server_now`.
  - `first_accepted_at`: immutable server UTC timestamp recorded the first time
    an event was accepted (returned verbatim on retries within `recent_events`).
  - `effective_ts`: deterministic ordering timestamp capped at `server_now`
    (never advances in the future across retries).
- Permanent ordering after `recent_event_ids` / `recent_events` rotation (max 64):
  1. `record_epoch` (incremented only by explicit user reset).
  2. `evicted_high_water_ts` (advances monotonically whenever an entry is
     evicted out of the bounded 64-entry `recent_events` buffer).
  3. Sticky `completed: True` within the same epoch.
  4. Monotonic `updated_at` (`effective_ts`) + `current_time` tie-break.
- Eventual history mirror recovery (NOT claimed as cross-collection ACID):
  - When a completion event updates `watch_progress`, the same atomic write
    sets `pending_history_mirror: True` and embeds `history_mirror_snapshot`.
  - Mirroring into `watch_history` uses a conditional monotonic filter keyed on
    `(record_epoch, server_version, deleted)` so an older in-flight mirror can
    never resurrect a reset/deleted item or overwrite a newer completion.
  - Explicit progress resets and manual `DELETE /history/{media_id}` replace
    physical deletes with durable tombstones (`deleted: True`, `record_epoch`,
    `server_version`, `reset_at`) acting as permanent ordering barriers.
  - `DuplicateKeyError` on conditional mirror upserts re-reads `watch_history`
    and clears `pending_history_mirror` only when the existing document
    demonstrably supersedes or matches the snapshot; otherwise the marker is
    retained for recovery.
  - Clearing `pending_history_mirror` is conditional on
    `history_mirror_snapshot.event_id` so a newer pending snapshot is never
    cleared by an older repair.
  - Any subsequent event replay, later progress event, or `GET /history` read
    automatically repairs any pending mirror whose snapshot epoch matches the
    document's current `record_epoch`.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from schemas import ProgressRequest
from utils import utc_now

logger = logging.getLogger(__name__)

EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
MAX_RECENT_EVENT_IDS = 64
MAX_FUTURE_CLOCK_SKEW = timedelta(minutes=5)
MAX_PAST_OFFLINE_AGE = timedelta(days=365)


def validate_event_id(event_id: str) -> str:
    cleaned = event_id.strip()
    if not cleaned or not EVENT_ID_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Invalid event_id format.",
        )
    return cleaned


def parse_utc_iso(raw: str | None, *, field_name: str) -> datetime | None:
    if raw is None:
        return None
    trimmed = raw.strip()
    if not trimmed:
        return None
    try:
        normalized = trimmed[:-1] + "+00:00" if trimmed.endswith("Z") else trimmed
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Malformed ISO-8601 timestamp for '{field_name}'.",
        ) from exc

    if parsed.tzinfo is None:
        raise HTTPException(
            status_code=400,
            detail=f"Timestamp '{field_name}' must include timezone information.",
        )
    return parsed.astimezone(timezone.utc)


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
            parsed = datetime.fromisoformat(normalized)
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def compute_effective_timestamp(
    *,
    server_now: datetime,
    client_created_at: datetime | None,
    client_sent_at: datetime | None,
) -> datetime:
    """Compute a skew-bounded UTC ordering timestamp capped at `server_now`.

    - With both `client_created_at` and `client_sent_at`, computes elapsed
      offline age `max(0, sent - created)` anchored at `server_now` (so an
      honest device's event stays constant across retries even with clock skew).
    - Without `client_sent_at`, caps `client_created_at` strictly at `server_now`
      (never allowing a future-skewed clock to march forward into the future).
    - Bounds lower age to `server_now - MAX_PAST_OFFLINE_AGE`.
    """
    if client_created_at is None:
        return server_now

    lower = server_now - MAX_PAST_OFFLINE_AGE

    if client_sent_at is not None:
        if client_sent_at < client_created_at - MAX_FUTURE_CLOCK_SKEW:
            raise HTTPException(
                status_code=400,
                detail="client_sent_at cannot precede client_created_at.",
            )
        elapsed = max(timedelta(0), client_sent_at - client_created_at)
        if elapsed > MAX_PAST_OFFLINE_AGE:
            elapsed = MAX_PAST_OFFLINE_AGE
        return server_now - elapsed

    if client_created_at > server_now:
        return server_now
    if client_created_at < lower:
        return lower
    return client_created_at


def _append_recent_event(
    existing: dict[str, Any] | None,
    *,
    event_id: str,
    effective_ts: datetime,
    first_accepted_at: datetime,
) -> tuple[list[str], list[dict[str, Any]], datetime | None]:
    """Append event to bounded 64-entry ring buffer and advance evicted watermark."""
    ids = list((existing or {}).get("recent_event_ids") or [])
    events = list((existing or {}).get("recent_events") or [])
    high_water = _as_utc((existing or {}).get("evicted_high_water_ts"))

    if event_id not in ids:
        ids.append(event_id)
    events.append(
        {
            "event_id": event_id,
            "effective_ts": effective_ts.isoformat(),
            "first_accepted_at": first_accepted_at.isoformat(),
        }
    )

    while len(ids) > MAX_RECENT_EVENT_IDS:
        ids.pop(0)

    while len(events) > MAX_RECENT_EVENT_IDS:
        evicted = events.pop(0)
        evicted_ts = _as_utc(evicted.get("effective_ts"))
        if evicted_ts is not None and (high_water is None or evicted_ts > high_water):
            high_water = evicted_ts

    return ids, events, high_water


def _find_recent_event(existing: dict[str, Any], event_id: str) -> dict[str, Any] | None:
    for entry in existing.get("recent_events") or []:
        if isinstance(entry, dict) and entry.get("event_id") == event_id:
            return entry
    return None


def _serialize_record(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    updated = doc.get("updated_at")
    return {
        "media_id": doc.get("media_id"),
        "media_type": doc.get("media_type"),
        "media_source": doc.get("media_source", "cinema"),
        "title": doc.get("title", ""),
        "poster": doc.get("poster"),
        "current_time": int(doc.get("current_time") or 0),
        "duration": int(doc.get("duration") or 0),
        "completed": bool(doc.get("completed", False)),
        "episode": doc.get("episode"),
        "season": doc.get("season"),
        "total_episodes": doc.get("total_episodes"),
        "record_epoch": int(doc.get("record_epoch") or 0),
        "server_version": int(doc.get("server_version") or 0),
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else updated,
    }


def _is_incoming_newer(
    existing: dict[str, Any],
    *,
    effective_ts: datetime,
    current_time: int,
    episode: int | None,
    season: int | None,
) -> bool:
    high_water = _as_utc(existing.get("evicted_high_water_ts"))
    if high_water is not None and effective_ts <= high_water:
        return False

    existing_ts = _as_utc(existing.get("updated_at"))
    if existing_ts is None:
        return True
    if effective_ts > existing_ts:
        return True
    if effective_ts < existing_ts:
        return False

    same_unit = (
        existing.get("episode") == episode
        and existing.get("season") == season
    )
    if same_unit:
        return current_time > int(existing.get("current_time") or 0)
    return False


def _build_history_snapshot(
    doc: dict[str, Any],
    *,
    event_id: str,
    completed_at: datetime,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "media_type": doc.get("media_type"),
        "media_source": doc.get("media_source"),
        "title": doc.get("title"),
        "poster": doc.get("poster"),
        "episode": doc.get("episode"),
        "season": doc.get("season"),
        "completed_at": completed_at.isoformat(),
        "record_epoch": int(doc.get("record_epoch") or 0),
        "server_version": int(doc.get("server_version") or 0),
    }


def _monotonic_history_filter(
    identity: dict[str, Any],
    *,
    record_epoch: int,
    server_version: int,
    for_tombstone: bool = False,
) -> dict[str, Any]:
    """Build a conditional MongoDB filter enforcing monotonic `(record_epoch, server_version)`.

    - Legacy docs without `record_epoch` can be upgraded by either mirrors or tombstones.
    - Lower `record_epoch` always loses.
    - Within the same `record_epoch`:
      - Lower `server_version` (or missing `server_version`) always loses.
      - Equal `server_version` allows an idempotent mirror write ONLY when `deleted != True`,
        while tombstones always win/idempotently rewrite at equal version.
    """
    same_epoch_clauses: list[dict[str, Any]] = [
        {"record_epoch": record_epoch, "server_version": {"$lt": server_version}},
        {"record_epoch": record_epoch, "server_version": {"$exists": False}},
    ]
    if for_tombstone:
        same_epoch_clauses.append(
            {
                "record_epoch": record_epoch,
                "server_version": server_version,
            }
        )
    else:
        same_epoch_clauses.append(
            {
                "record_epoch": record_epoch,
                "server_version": server_version,
                "deleted": {"$ne": True},
            }
        )
    return {
        **identity,
        "$or": [
            {"record_epoch": {"$exists": False}},
            {"record_epoch": {"$lt": record_epoch}},
            *same_epoch_clauses,
        ],
    }


def _classify_history_doc(
    current: dict[str, Any] | None,
    *,
    snap_epoch: int,
    snap_version: int,
    snap_event_id: str | None,
) -> str:
    """Classify an existing `watch_history` doc after DuplicateKeyError.

    Returns:
      - "superseded": existing doc demonstrably supersedes the snapshot.
      - "already_applied": existing doc matches the exact snapshot already mirrored.
      - "retry_needed": missing, legacy, older, or ambiguous — never discard snapshot.
    """
    if not isinstance(current, dict) or "record_epoch" not in current:
        return "retry_needed"

    curr_epoch = int(current.get("record_epoch") or 0)
    if curr_epoch > snap_epoch:
        return "superseded"
    if curr_epoch < snap_epoch:
        return "retry_needed"

    if "server_version" not in current:
        return "retry_needed"

    curr_version = int(current.get("server_version") or 0)
    if curr_version > snap_version:
        return "superseded"
    if curr_version < snap_version:
        return "retry_needed"

    if bool(current.get("deleted")):
        return "superseded"

    curr_event_id = current.get("last_applied_event_id")
    if snap_event_id is None or curr_event_id == snap_event_id:
        return "already_applied"
    return "retry_needed"


def _is_tombstone_superseded(
    current: dict[str, Any] | None,
    *,
    record_epoch: int,
    server_version: int,
) -> bool:
    if not isinstance(current, dict) or "record_epoch" not in current:
        return False
    curr_epoch = int(current.get("record_epoch") or 0)
    if curr_epoch > record_epoch:
        return True
    if curr_epoch < record_epoch or "server_version" not in current:
        return False
    curr_version = int(current.get("server_version") or 0)
    if curr_version > server_version:
        return True
    if curr_version == server_version and bool(current.get("deleted")):
        return True
    return False


def _build_reset_tombstone_snapshot(
    *,
    event_id: str,
    media_type: str,
    media_source: str,
    record_epoch: int,
    server_version: int,
    reset_at: datetime,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "media_type": media_type,
        "media_source": media_source,
        "record_epoch": record_epoch,
        "server_version": server_version,
        "reset_at": reset_at.isoformat(),
    }


async def _clear_pending_reset_tombstone(
    progress_col: Any,
    identity: dict[str, Any],
    snap_event_id: str | None,
) -> bool:
    result = await progress_col.update_one(
        {
            **identity,
            "reset_tombstone_snapshot.event_id": snap_event_id,
        },
        {
            "$set": {"pending_reset_tombstone": False},
            "$unset": {"reset_tombstone_snapshot": ""},
        },
    )
    return bool(getattr(result, "modified_count", 0) == 1)


async def _flush_pending_reset_tombstone(
    progress_col: Any,
    history_col: Any,
    existing: dict[str, Any],
) -> str:
    """Idempotently flush a pending reset tombstone snapshot to `watch_history`.

    Clears `pending_reset_tombstone` only when:
      - The matching tombstone write is confirmed applied; OR
      - `watch_history` demonstrably already contains the matching tombstone
        or a strictly newer epoch/version record; OR
      - The progress document itself has already moved to a newer `record_epoch`.

    Never clears a newer reset's marker (`reset_tombstone_snapshot.event_id` guard).
    Retains the marker on any transient failure or unproven state.
    Returns one of: "none", "applied", "superseded", "retry_needed".
    """
    if not existing.get("pending_reset_tombstone"):
        return "none"
    snapshot = existing.get("reset_tombstone_snapshot")
    if not isinstance(snapshot, dict):
        return "none"

    identity = {
        "user_id": existing.get("user_id"),
        "media_id": existing.get("media_id"),
        "media_source": existing.get("media_source"),
    }
    snap_event_id = snapshot.get("event_id")
    snap_epoch = int(snapshot.get("record_epoch") or 0)
    snap_version = int(snapshot.get("server_version") or 0)
    current_epoch = int(existing.get("record_epoch") or 0)
    reset_at = _as_utc(snapshot.get("reset_at")) or _as_utc(existing.get("last_reset_at")) or utc_now()

    # Fast-path: never write an older reset epoch over a newer progress epoch.
    if snap_epoch < current_epoch:
        await _clear_pending_reset_tombstone(progress_col, identity, snap_event_id)
        return "superseded"

    try:
        status = await write_history_tombstone(
            history_col,
            identity,
            record_epoch=snap_epoch,
            server_version=snap_version,
            reset_at=reset_at,
            media_type=snapshot.get("media_type"),
            upsert=True,
        )
    except Exception as exc:  # noqa: BLE001 — retain durable marker for recovery
        logger.warning(
            "Reset tombstone write failed; retaining pending marker (identity=%s, event_id=%s, error=%s)",
            identity,
            snap_event_id,
            type(exc).__name__,
        )
        return "retry_needed"

    if status in ("applied", "superseded"):
        await _clear_pending_reset_tombstone(progress_col, identity, snap_event_id)
        return status

    logger.warning(
        "Reset tombstone recovery unproven; retaining pending marker (identity=%s, event_id=%s, status=%s)",
        identity,
        snap_event_id,
        status,
    )
    return "retry_needed"


async def write_history_tombstone(
    history_col: Any,
    identity: dict[str, Any],
    *,
    record_epoch: int,
    server_version: int,
    reset_at: datetime,
    media_type: str | None = None,
    upsert: bool = True,
) -> str:
    """Write a durable monotonic tombstone to `watch_history`.

    Returns one of: "applied", "superseded", "missing", "retry_needed".
    """
    set_fields: dict[str, Any] = {
        "user_id": identity["user_id"],
        "media_id": identity["media_id"],
        "deleted": True,
        "record_epoch": record_epoch,
        "server_version": server_version,
        "reset_at": reset_at,
    }
    if "media_source" in identity and not isinstance(identity["media_source"], dict):
        set_fields["media_source"] = identity["media_source"]
    if media_type is not None:
        set_fields["media_type"] = media_type

    unset_fields: dict[str, str] = {
        "completed_at": "",
        "last_applied_event_id": "",
        "title": "",
        "poster": "",
        "episode": "",
        "season": "",
    }

    flt = _monotonic_history_filter(
        identity,
        record_epoch=record_epoch,
        server_version=server_version,
        for_tombstone=True,
    )
    try:
        result = await history_col.update_one(
            flt,
            {"$set": set_fields, "$unset": unset_fields},
            upsert=upsert,
        )
    except DuplicateKeyError:
        current = await history_col.find_one(identity)
        if _is_tombstone_superseded(current, record_epoch=record_epoch, server_version=server_version):
            return "superseded"
        logger.warning(
            "History tombstone upsert hit DuplicateKeyError without proving supersession for %s",
            identity,
        )
        return "retry_needed"

    if not upsert and getattr(result, "matched_count", 0) == 0:
        current = await history_col.find_one(identity)
        if current is None:
            return "missing"
        if _is_tombstone_superseded(current, record_epoch=record_epoch, server_version=server_version):
            return "superseded"
        return "retry_needed"

    if (
        upsert
        and getattr(result, "matched_count", 0) == 0
        and getattr(result, "upserted_id", None) is None
    ):
        current = await history_col.find_one(identity)
        if _is_tombstone_superseded(current, record_epoch=record_epoch, server_version=server_version):
            return "applied"
        return "retry_needed"

    return "applied"


async def tombstone_history_item(
    *,
    progress_col: Any,
    history_col: Any,
    user_id: Any,
    media_id: str,
    server_now: datetime | None = None,
) -> bool:
    """Replace a visible `watch_history` entry with a durable monotonic tombstone.

    Ensures an outstanding older completion snapshot on `watch_progress` cannot
    resurrect a manually deleted history entry.
    """
    now = server_now or utc_now()
    for _ in range(5):
        hist_doc = await history_col.find_one(
            {
                "user_id": user_id,
                "media_id": media_id,
                "deleted": {"$ne": True},
            }
        )
        if hist_doc is None:
            return False

        if "media_source" in hist_doc and hist_doc.get("media_source") is not None:
            identity: dict[str, Any] = {
                "user_id": user_id,
                "media_id": media_id,
                "media_source": hist_doc["media_source"],
            }
            prog_identity = identity
        elif "media_source" in hist_doc:
            identity = {
                "user_id": user_id,
                "media_id": media_id,
                "media_source": None,
            }
            prog_identity = {
                "user_id": user_id,
                "media_id": media_id,
                "media_source": "cinema",
            }
        else:
            identity = {
                "user_id": user_id,
                "media_id": media_id,
                "media_source": {"$exists": False},
            }
            prog_identity = {
                "user_id": user_id,
                "media_id": media_id,
                "media_source": "cinema",
            }

        hist_epoch = int(hist_doc.get("record_epoch") or 0)
        hist_version = int(hist_doc.get("server_version") or 0)

        prog_doc = await progress_col.find_one(prog_identity)
        same_epoch_versions = [hist_version]
        if isinstance(prog_doc, dict):
            prog_epoch = int(prog_doc.get("record_epoch") or 0)
            if prog_epoch == hist_epoch:
                same_epoch_versions.append(int(prog_doc.get("server_version") or 0))
            snapshot = prog_doc.get("history_mirror_snapshot")
            if isinstance(snapshot, dict):
                snap_epoch = int(snapshot.get("record_epoch") or 0)
                if snap_epoch == hist_epoch:
                    same_epoch_versions.append(int(snapshot.get("server_version") or 0))

        tomb_version = max(same_epoch_versions) + 1

        status = await write_history_tombstone(
            history_col,
            identity,
            record_epoch=hist_epoch,
            server_version=tomb_version,
            reset_at=now,
            media_type=hist_doc.get("media_type"),
            upsert=False,
        )
        if status == "applied":
            return True
        if status == "missing":
            return False
        continue

    raise HTTPException(
        status_code=409,
        detail="Concurrent history update conflict. Please retry.",
    )


async def _clear_pending_history_mirror(
    progress_col: Any,
    identity: dict[str, Any],
    snap_event_id: str | None,
) -> bool:
    result = await progress_col.update_one(
        {
            **identity,
            "history_mirror_snapshot.event_id": snap_event_id,
        },
        {
            "$set": {"pending_history_mirror": False},
            "$unset": {"history_mirror_snapshot": ""},
        },
    )
    return bool(getattr(result, "modified_count", 0) == 1)


async def _flush_pending_history_mirror(
    progress_col: Any,
    history_col: Any,
    existing: dict[str, Any],
) -> str:
    """Idempotently flush a pending history mirror snapshot with monotonic protection.

    Returns one of: "none", "applied", "already_applied", "superseded", "retry_needed".
    """
    if not existing.get("pending_history_mirror"):
        return "none"
    snapshot = existing.get("history_mirror_snapshot")
    if not isinstance(snapshot, dict):
        return "none"

    identity = {
        "user_id": existing.get("user_id"),
        "media_id": existing.get("media_id"),
        "media_source": existing.get("media_source"),
    }
    snap_epoch = int(snapshot.get("record_epoch") or 0)
    snap_version = int(snapshot.get("server_version") or 0)
    current_epoch = int(existing.get("record_epoch") or 0)
    snap_event_id = snapshot.get("event_id")

    # Fast-path: never attempt to mirror a completion from an older reset epoch.
    if snap_epoch < current_epoch:
        await _clear_pending_history_mirror(progress_col, identity, snap_event_id)
        return "superseded"

    completed_at = _as_utc(snapshot.get("completed_at")) or _as_utc(existing.get("updated_at")) or utc_now()
    flt = _monotonic_history_filter(
        identity,
        record_epoch=snap_epoch,
        server_version=snap_version,
        for_tombstone=False,
    )

    try:
        await history_col.update_one(
            flt,
            {
                "$set": {
                    "user_id": identity["user_id"],
                    "media_id": identity["media_id"],
                    "media_source": identity["media_source"],
                    "media_type": snapshot.get("media_type"),
                    "title": snapshot.get("title"),
                    "poster": snapshot.get("poster"),
                    "episode": snapshot.get("episode"),
                    "season": snapshot.get("season"),
                    "completed_at": completed_at,
                    "record_epoch": snap_epoch,
                    "server_version": snap_version,
                    "last_applied_event_id": snap_event_id,
                    "deleted": False,
                },
                "$unset": {
                    "reset_at": "",
                },
            },
            upsert=True,
        )
    except DuplicateKeyError:
        current = await history_col.find_one(identity)
        classification = _classify_history_doc(
            current,
            snap_epoch=snap_epoch,
            snap_version=snap_version,
            snap_event_id=snap_event_id,
        )
        if classification in ("superseded", "already_applied"):
            await _clear_pending_history_mirror(progress_col, identity, snap_event_id)
            return classification
        logger.warning(
            "History mirror DuplicateKeyError retained for recovery (identity=%s, event_id=%s)",
            identity,
            snap_event_id,
        )
        return "retry_needed"

    await _clear_pending_history_mirror(progress_col, identity, snap_event_id)
    return "applied"


async def repair_pending_history_mirrors(
    progress_col: Any,
    history_col: Any,
    user_id: Any,
) -> int:
    """Best-effort repair of pending reset tombstones and completion mirrors for a user.

    Pending reset tombstones are always flushed before completion mirrors so a
    pending reset is never masked or resurrected by an older completion snapshot.
    """
    finder = getattr(progress_col, "find", None)
    if finder is None:
        return 0
    cursor = finder(
        {
            "user_id": user_id,
            "$or": [
                {"pending_reset_tombstone": True},
                {"pending_history_mirror": True},
            ],
        }
    )
    docs = await cursor.to_list(length=50)
    repaired = 0
    for doc in docs:
        reset_status = "none"
        if doc.get("pending_reset_tombstone"):
            reset_status = await _flush_pending_reset_tombstone(progress_col, history_col, doc)
            if reset_status in ("applied", "superseded"):
                repaired += 1
        if doc.get("pending_history_mirror") and reset_status != "retry_needed":
            mirror_status = await _flush_pending_history_mirror(progress_col, history_col, doc)
            if mirror_status in ("applied", "already_applied", "superseded"):
                repaired += 1
    return repaired


async def filter_history_for_pending_resets(
    progress_col: Any,
    user_id: Any,
    history_docs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Hide stale pre-reset history entries if a pending reset tombstone is still retrying."""
    if not history_docs:
        return history_docs
    finder = getattr(progress_col, "find", None)
    if finder is None:
        return history_docs
    cursor = finder({"user_id": user_id, "pending_reset_tombstone": True})
    pending_docs = await cursor.to_list(length=50)
    if not pending_docs:
        return history_docs

    barriers: dict[tuple[Any, Any], tuple[int, int]] = {}
    for pdoc in pending_docs:
        snap = pdoc.get("reset_tombstone_snapshot")
        if not isinstance(snap, dict):
            continue
        key = (pdoc.get("media_id"), pdoc.get("media_source"))
        epoch = int(snap.get("record_epoch") or 0)
        version = int(snap.get("server_version") or 0)
        prev = barriers.get(key)
        if prev is None or (epoch, version) > prev:
            barriers[key] = (epoch, version)

    if not barriers:
        return history_docs

    filtered: list[dict[str, Any]] = []
    for hdoc in history_docs:
        key = (hdoc.get("media_id"), hdoc.get("media_source", "cinema"))
        barrier = barriers.get(key) or barriers.get((hdoc.get("media_id"), hdoc.get("media_source")))
        if barrier is None:
            filtered.append(hdoc)
            continue
        barrier_epoch, barrier_version = barrier
        if "record_epoch" not in hdoc:
            # Legacy entry without epoch is strictly older than an explicit reset barrier.
            continue
        h_epoch = int(hdoc.get("record_epoch") or 0)
        h_version = int(hdoc.get("server_version") or 0)
        if (h_epoch, h_version) < (barrier_epoch, barrier_version):
            continue
        filtered.append(hdoc)
    return filtered


async def apply_legacy_history_completion(
    *,
    progress_col: Any,
    history_col: Any,
    identity: dict[str, Any],
    history_fields: dict[str, Any],
) -> bool:
    """Apply a legacy (no event_id/record_epoch) completion without overwriting tombstones.

    Ambiguity note: legacy requests carry neither `event_id` nor `record_epoch`,
    so the server cannot distinguish a delayed pre-reset replay from a brand-new
    post-reset watch on an older client. To preserve reset/delete durability,
    tombstones and pending reset markers always win over legacy completions.

    Returns True if history was written, False if preserved due to a tombstone/pending reset.
    """
    existing_progress = await progress_col.find_one(identity)
    if isinstance(existing_progress, dict) and existing_progress.get("pending_reset_tombstone"):
        await _flush_pending_reset_tombstone(progress_col, history_col, existing_progress)
        return False

    existing_history = await history_col.find_one(identity)
    if isinstance(existing_history, dict) and bool(existing_history.get("deleted")):
        return False

    try:
        await history_col.update_one(
            {
                **identity,
                "deleted": {"$ne": True},
            },
            {
                "$set": {
                    **identity,
                    **history_fields,
                }
            },
            upsert=True,
        )
    except DuplicateKeyError:
        current = await history_col.find_one(identity)
        if isinstance(current, dict) and bool(current.get("deleted")):
            return False
        raise

    await progress_col.delete_one(
        {
            **identity,
            "pending_reset_tombstone": {"$ne": True},
        }
    )
    return True


def _build_ack(
    *,
    event_id: str,
    outcome: str,
    doc: dict[str, Any] | None,
    server_now: datetime,
    message: str,
    first_accepted_at: datetime | None = None,
    effective_ordering_ts: datetime | None = None,
    next_episode: int | None = None,
) -> dict[str, Any]:
    ack: dict[str, Any] = {
        "message": message,
        "event_id": event_id,
        "outcome": outcome,
        "server_version": int((doc or {}).get("server_version") or 0),
        "record_epoch": int((doc or {}).get("record_epoch") or 0),
        "server_now_utc": server_now.isoformat(),
        "first_accepted_at": (first_accepted_at or server_now).isoformat(),
        "effective_ordering_ts": (effective_ordering_ts or _as_utc((doc or {}).get("updated_at")) or server_now).isoformat(),
        "authoritative_record": _serialize_record(doc),
    }
    if next_episode is not None:
        ack["next_episode"] = next_episode
    return ack


async def ensure_progress_indexes(progress_col: Any, history_col: Any) -> None:
    """Ensure unique identity and lookup indexes for atomic CAS updates."""
    await progress_col.create_index(
        [("user_id", 1), ("media_id", 1), ("media_source", 1)],
        unique=True,
        name="uniq_user_media_source",
    )
    await progress_col.create_index(
        [("user_id", 1), ("media_source", 1), ("completed", 1), ("updated_at", -1)],
        name="idx_progress_lookup",
    )
    await progress_col.create_index(
        [("user_id", 1), ("pending_history_mirror", 1)],
        name="idx_pending_history_mirror",
    )
    await progress_col.create_index(
        [("user_id", 1), ("pending_reset_tombstone", 1)],
        name="idx_pending_reset_tombstone",
    )
    await history_col.create_index(
        [("user_id", 1), ("media_id", 1), ("media_source", 1)],
        unique=True,
        name="uniq_history_user_media_source",
    )


async def apply_progress_event(
    *,
    progress_col: Any,
    history_col: Any,
    user_id: Any,
    progress: ProgressRequest,
    server_now: datetime | None = None,
) -> dict[str, Any]:
    """Process an evented `POST /progress` request using atomic single-document CAS."""
    now = server_now or utc_now()
    event_id = validate_event_id(progress.event_id or "")
    client_created = parse_utc_iso(progress.client_created_at, field_name="client_created_at")
    client_sent = parse_utc_iso(progress.client_sent_at, field_name="client_sent_at")
    effective_ts = compute_effective_timestamp(
        server_now=now,
        client_created_at=client_created,
        client_sent_at=client_sent,
    )

    identity = {
        "user_id": user_id,
        "media_id": progress.media_id,
        "media_source": progress.media_source,
    }

    progress_percent = (
        progress.current_time / progress.duration
        if progress.duration > 0
        else 0.0
    )

    is_anime_series = progress.media_source == "anime" and progress.media_type == "tv"
    is_final_anime_episode = (
        is_anime_series
        and progress.episode is not None
        and progress.total_episodes is not None
        and progress.episode >= progress.total_episodes
    )
    is_explicit_reset = bool(progress.explicit_reset)
    is_completed = (not is_explicit_reset) and (
        progress.completed or progress_percent >= 0.95
    )

    for _ in range(5):
        existing = await progress_col.find_one(identity)

        if existing is not None:
            # Always heal pending reset tombstones BEFORE pending history mirrors.
            if existing.get("pending_reset_tombstone"):
                await _flush_pending_reset_tombstone(progress_col, history_col, existing)
                existing = await progress_col.find_one(identity) or existing

            # Always heal any durable pending history mirror regardless of event_id!
            if existing.get("pending_history_mirror"):
                await _flush_pending_history_mirror(progress_col, history_col, existing)
                existing = await progress_col.find_one(identity) or existing

            recent_ids = list(existing.get("recent_event_ids") or [])
            recent_meta = _find_recent_event(existing, event_id)
            if recent_meta is not None or event_id in recent_ids or existing.get("last_applied_event_id") == event_id:
                orig_accepted = _as_utc((recent_meta or {}).get("first_accepted_at")) or _as_utc(existing.get("first_accepted_at")) or now
                orig_effective = _as_utc((recent_meta or {}).get("effective_ts")) or _as_utc(existing.get("updated_at")) or effective_ts
                return _build_ack(
                    event_id=event_id,
                    outcome="duplicate_ignored",
                    doc=existing,
                    server_now=now,
                    first_accepted_at=orig_accepted,
                    effective_ordering_ts=orig_effective,
                    message="Duplicate event ignored.",
                )

            existing_epoch = int(existing.get("record_epoch") or 0)
            req_epoch = int(progress.record_epoch) if progress.record_epoch is not None else existing_epoch

            if req_epoch < existing_epoch:
                return _build_ack(
                    event_id=event_id,
                    outcome="stale_epoch",
                    doc=existing,
                    server_now=now,
                    message="Event belongs to an older record epoch.",
                )

            if is_explicit_reset:
                new_epoch = max(existing_epoch, req_epoch) + 1
                expected_version = int(existing.get("server_version") or 0)
                new_ids, new_events, new_hw = _append_recent_event(
                    existing,
                    event_id=event_id,
                    effective_ts=now,
                    first_accepted_at=now,
                )
                reset_version = expected_version + 1
                reset_snapshot = _build_reset_tombstone_snapshot(
                    event_id=event_id,
                    media_type=progress.media_type,
                    media_source=progress.media_source,
                    record_epoch=new_epoch,
                    server_version=reset_version,
                    reset_at=now,
                )
                set_fields: dict[str, Any] = {
                    "media_type": progress.media_type,
                    "media_source": progress.media_source,
                    "title": progress.title,
                    "poster": progress.poster,
                    "current_time": 0,
                    "duration": progress.duration,
                    "completed": False,
                    "episode": progress.episode,
                    "season": progress.season,
                    "total_episodes": progress.total_episodes,
                    "record_epoch": new_epoch,
                    "last_reset_at": now,
                    "updated_at": now,
                    "first_accepted_at": now,
                    "event_created_at": client_created,
                    "last_applied_event_id": event_id,
                    "recent_event_ids": new_ids,
                    "recent_events": new_events,
                    "pending_history_mirror": False,
                    "pending_reset_tombstone": True,
                    "reset_tombstone_snapshot": reset_snapshot,
                }
                if new_hw is not None:
                    set_fields["evicted_high_water_ts"] = new_hw

                version_filter: Any = (
                    {"$exists": False}
                    if expected_version == 0 and "server_version" not in existing
                    else expected_version
                )
                result = await progress_col.update_one(
                    {
                        **identity,
                        "server_version": version_filter,
                        "recent_event_ids": {"$ne": event_id},
                    },
                    {
                        "$set": set_fields,
                        "$unset": {"history_mirror_snapshot": ""},
                        "$inc": {"server_version": 1},
                    },
                )
                if result.modified_count == 1:
                    updated_doc = {**existing, **set_fields, "server_version": reset_version}
                    updated_doc.pop("history_mirror_snapshot", None)
                    tombstone_status = await _flush_pending_reset_tombstone(
                        progress_col,
                        history_col,
                        updated_doc,
                    )
                    if tombstone_status in ("applied", "superseded"):
                        updated_doc["pending_reset_tombstone"] = False
                        updated_doc.pop("reset_tombstone_snapshot", None)
                    return _build_ack(
                        event_id=event_id,
                        outcome="applied",
                        doc=updated_doc,
                        server_now=now,
                        first_accepted_at=now,
                        effective_ordering_ts=now,
                        message="Progress explicitly reset.",
                    )
                continue

            if bool(existing.get("completed")) and req_epoch == existing_epoch:
                return _build_ack(
                    event_id=event_id,
                    outcome="stale_ignored",
                    doc=existing,
                    server_now=now,
                    message="Record already completed in this epoch.",
                )

            if not is_completed and progress_percent < 0.05:
                return _build_ack(
                    event_id=event_id,
                    outcome="stale_ignored",
                    doc=existing,
                    server_now=now,
                    message="Progress too small to save.",
                )

            if req_epoch == existing_epoch and not is_completed:
                if not _is_incoming_newer(
                    existing,
                    effective_ts=effective_ts,
                    current_time=progress.current_time,
                    episode=progress.episode,
                    season=progress.season,
                ):
                    return _build_ack(
                        event_id=event_id,
                        outcome="stale_ignored",
                        doc=existing,
                        server_now=now,
                        message="Older progress event ignored.",
                    )

            # Even a completion from before the evicted watermark cannot apply in same epoch.
            if req_epoch == existing_epoch and is_completed:
                high_water = _as_utc(existing.get("evicted_high_water_ts"))
                if high_water is not None and effective_ts <= high_water:
                    return _build_ack(
                        event_id=event_id,
                        outcome="stale_ignored",
                        doc=existing,
                        server_now=now,
                        message="Event precedes evicted ordering watermark.",
                    )

            expected_version = int(existing.get("server_version") or 0)
            target_epoch = max(existing_epoch, req_epoch)
            new_ids, new_events, new_hw = _append_recent_event(
                existing,
                event_id=event_id,
                effective_ts=effective_ts,
                first_accepted_at=now,
            )
            next_episode: int | None = None
            should_flush_mirror = False

            base_set: dict[str, Any] = {
                "media_type": progress.media_type,
                "media_source": progress.media_source,
                "title": progress.title,
                "poster": progress.poster,
                "record_epoch": target_epoch,
                "updated_at": effective_ts,
                "first_accepted_at": now,
                "event_created_at": client_created,
                "last_applied_event_id": event_id,
                "recent_event_ids": new_ids,
                "recent_events": new_events,
            }
            if new_hw is not None:
                base_set["evicted_high_water_ts"] = new_hw

            update_doc: dict[str, Any] = {
                "$set": base_set,
                "$inc": {"server_version": 1},
            }

            if is_completed and is_anime_series and not is_final_anime_episode:
                next_episode = progress.episode + 1 if progress.episode is not None else 1
                base_set.update(
                    {
                        "episode": next_episode,
                        "season": progress.season,
                        "total_episodes": progress.total_episodes,
                        "current_time": 0,
                        "duration": 0,
                        "completed": False,
                    }
                )
                msg = "Anime episode completed. Next episode saved."
            elif is_completed:
                base_set.update(
                    {
                        "episode": progress.episode,
                        "season": progress.season,
                        "total_episodes": progress.total_episodes,
                        "current_time": progress.current_time,
                        "duration": progress.duration,
                        "completed": True,
                        "pending_history_mirror": True,
                        "history_mirror_snapshot": _build_history_snapshot(
                            {
                                **existing,
                                **base_set,
                                "episode": progress.episode,
                                "season": progress.season,
                                "server_version": expected_version + 1,
                            },
                            event_id=event_id,
                            completed_at=effective_ts,
                        ),
                    }
                )
                msg = "Content added to Watch History."
                should_flush_mirror = True
            else:
                base_set.update(
                    {
                        "current_time": progress.current_time,
                        "duration": progress.duration,
                        "completed": False,
                        "episode": progress.episode,
                        "season": progress.season,
                        "total_episodes": progress.total_episodes,
                    }
                )
                msg = "Progress saved."

            version_filter = (
                {"$exists": False}
                if expected_version == 0 and "server_version" not in existing
                else expected_version
            )
            result = await progress_col.update_one(
                {
                    **identity,
                    "server_version": version_filter,
                    "recent_event_ids": {"$ne": event_id},
                },
                update_doc,
            )
            if result.modified_count == 1:
                updated_doc = {**existing, **base_set, "server_version": expected_version + 1}
                if should_flush_mirror:
                    mirror_status = await _flush_pending_history_mirror(
                        progress_col,
                        history_col,
                        updated_doc,
                    )
                    if mirror_status in ("applied", "already_applied", "superseded"):
                        updated_doc["pending_history_mirror"] = False
                        updated_doc.pop("history_mirror_snapshot", None)
                return _build_ack(
                    event_id=event_id,
                    outcome="applied",
                    doc=updated_doc,
                    server_now=now,
                    first_accepted_at=now,
                    effective_ordering_ts=effective_ts,
                    message=msg,
                    next_episode=next_episode,
                )
            continue

        # No existing record yet.
        if not is_explicit_reset and not is_completed and progress_percent < 0.05:
            return _build_ack(
                event_id=event_id,
                outcome="stale_ignored",
                doc=None,
                server_now=now,
                first_accepted_at=now,
                effective_ordering_ts=effective_ts,
                message="Progress too small to save.",
            )

        target_epoch = int(progress.record_epoch or 0)
        if is_explicit_reset:
            target_epoch += 1

        new_ids, new_events, _ = _append_recent_event(
            None,
            event_id=event_id,
            effective_ts=now if is_explicit_reset else effective_ts,
            first_accepted_at=now,
        )
        next_episode = None
        should_flush_mirror = False

        if is_explicit_reset:
            new_doc: dict[str, Any] = {
                **identity,
                "media_type": progress.media_type,
                "title": progress.title,
                "poster": progress.poster,
                "current_time": 0,
                "duration": progress.duration,
                "completed": False,
                "episode": progress.episode,
                "season": progress.season,
                "total_episodes": progress.total_episodes,
                "record_epoch": target_epoch,
                "server_version": 1,
                "last_reset_at": now,
                "updated_at": now,
                "first_accepted_at": now,
                "event_created_at": client_created,
                "last_applied_event_id": event_id,
                "recent_event_ids": new_ids,
                "recent_events": new_events,
                "pending_history_mirror": False,
                "pending_reset_tombstone": True,
                "reset_tombstone_snapshot": _build_reset_tombstone_snapshot(
                    event_id=event_id,
                    media_type=progress.media_type,
                    media_source=progress.media_source,
                    record_epoch=target_epoch,
                    server_version=1,
                    reset_at=now,
                ),
            }
            msg = "Progress explicitly reset."
        elif is_completed and is_anime_series and not is_final_anime_episode:
            next_episode = progress.episode + 1 if progress.episode is not None else 1
            new_doc = {
                **identity,
                "media_type": progress.media_type,
                "title": progress.title,
                "poster": progress.poster,
                "current_time": 0,
                "duration": 0,
                "completed": False,
                "episode": next_episode,
                "season": progress.season,
                "total_episodes": progress.total_episodes,
                "record_epoch": target_epoch,
                "server_version": 1,
                "updated_at": effective_ts,
                "first_accepted_at": now,
                "event_created_at": client_created,
                "last_applied_event_id": event_id,
                "recent_event_ids": new_ids,
                "recent_events": new_events,
                "pending_history_mirror": False,
            }
            msg = "Anime episode completed. Next episode saved."
        elif is_completed:
            new_doc = {
                **identity,
                "media_type": progress.media_type,
                "title": progress.title,
                "poster": progress.poster,
                "current_time": progress.current_time,
                "duration": progress.duration,
                "completed": True,
                "episode": progress.episode,
                "season": progress.season,
                "total_episodes": progress.total_episodes,
                "record_epoch": target_epoch,
                "server_version": 1,
                "updated_at": effective_ts,
                "first_accepted_at": now,
                "event_created_at": client_created,
                "last_applied_event_id": event_id,
                "recent_event_ids": new_ids,
                "recent_events": new_events,
                "pending_history_mirror": True,
                "history_mirror_snapshot": _build_history_snapshot(
                    {
                        **identity,
                        "media_type": progress.media_type,
                        "title": progress.title,
                        "poster": progress.poster,
                        "episode": progress.episode,
                        "season": progress.season,
                        "record_epoch": target_epoch,
                        "server_version": 1,
                    },
                    event_id=event_id,
                    completed_at=effective_ts,
                ),
            }
            msg = "Content added to Watch History."
            should_flush_mirror = True
        else:
            new_doc = {
                **identity,
                "media_type": progress.media_type,
                "title": progress.title,
                "poster": progress.poster,
                "current_time": progress.current_time,
                "duration": progress.duration,
                "completed": False,
                "episode": progress.episode,
                "season": progress.season,
                "total_episodes": progress.total_episodes,
                "record_epoch": target_epoch,
                "server_version": 1,
                "updated_at": effective_ts,
                "first_accepted_at": now,
                "event_created_at": client_created,
                "last_applied_event_id": event_id,
                "recent_event_ids": new_ids,
                "recent_events": new_events,
                "pending_history_mirror": False,
            }
            msg = "Progress saved."

        try:
            await progress_col.insert_one(new_doc)
        except DuplicateKeyError:
            continue

        if is_explicit_reset:
            tombstone_status = await _flush_pending_reset_tombstone(
                progress_col,
                history_col,
                new_doc,
            )
            if tombstone_status in ("applied", "superseded"):
                new_doc["pending_reset_tombstone"] = False
                new_doc.pop("reset_tombstone_snapshot", None)
        if should_flush_mirror:
            mirror_status = await _flush_pending_history_mirror(progress_col, history_col, new_doc)
            if mirror_status in ("applied", "already_applied", "superseded"):
                new_doc["pending_history_mirror"] = False
                new_doc.pop("history_mirror_snapshot", None)
        return _build_ack(
            event_id=event_id,
            outcome="applied",
            doc=new_doc,
            server_now=now,
            first_accepted_at=now,
            effective_ordering_ts=now if is_explicit_reset else effective_ts,
            message=msg,
            next_episode=next_episode,
        )

    raise HTTPException(
        status_code=409,
        detail="Concurrent progress update conflict. Please retry with the same event_id.",
    )
