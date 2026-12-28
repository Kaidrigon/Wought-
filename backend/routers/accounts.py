import re
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException

from auth import create_token_for_user, get_current_user
from db import (
    favorites_collection,
    history_collection,
    opening_seen_collection,
    progress_collection,
    users_collection,
)
from progress_sync import (
    apply_legacy_history_completion,
    apply_progress_event,
    filter_history_for_pending_resets,
    repair_pending_history_mirrors,
    tombstone_history_item,
)
from schemas import FavoriteRequest, LoginRequest, OpeningSeenRequest, ProgressRequest, RegisterRequest
from utils import hash_password, normalize_mongo_docs, utc_now, verify_password

router = APIRouter()


@router.post("/register")
async def register(user: RegisterRequest):
    email = user.email.lower().strip()
    if not email.endswith("@gmail.com"):
        raise HTTPException(status_code=400, detail="Only Gmail accounts are allowed")

    if len(user.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if len(user.password) > 128:
        raise HTTPException(status_code=400, detail="Password too long")
    if not re.search(r"[A-Z]", user.password):
        raise HTTPException(status_code=400, detail="Password must contain an uppercase letter")
    if not re.search(r"[a-z]", user.password):
        raise HTTPException(status_code=400, detail="Password must contain a lowercase letter")
    if not re.search(r"\d", user.password):
        raise HTTPException(status_code=400, detail="Password must contain a number")

    existing_user = await users_collection.find_one(
        {"$or": [{"email": email}, {"username": user.username}]}
    )
    if existing_user:
        raise HTTPException(status_code=400, detail="User already exists")

    await users_collection.insert_one(
        {
            "username": user.username,
            "email": email,
            "password_hash": hash_password(user.password),
        }
    )

    return {"message": "Account created successfully"}


@router.post("/login")
async def login(user: LoginRequest):
    email = user.email.lower().strip()
    db_user = await users_collection.find_one({"email": email})
    if not db_user or not verify_password(user.password, db_user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    return {"access_token": create_token_for_user(db_user["email"]), "token_type": "bearer"}


@router.post("/favorites")
async def add_favorite(favorite: FavoriteRequest, current_user=Depends(get_current_user)):
    existing = await favorites_collection.find_one(
        {"user_id": current_user["_id"], "media_id": favorite.media_id}
    )
    if existing:
        raise HTTPException(status_code=400, detail="Already in favorites")

    await favorites_collection.insert_one(
        {
            "user_id": current_user["_id"],
            "media_id": favorite.media_id,
            "media_type": favorite.media_type,
            "title": favorite.title,
            "poster": favorite.poster,
            "created_at": utc_now(),
        }
    )
    return {"message": "Added to favorites"}


@router.get("/favorites")
async def get_favorites(current_user=Depends(get_current_user)):
    favorites = await favorites_collection.find({"user_id": current_user["_id"]}).to_list(None)
    return normalize_mongo_docs(favorites)


@router.delete("/favorites/{media_id}")
async def delete_favorite(media_id: str, current_user=Depends(get_current_user)):
    result = await favorites_collection.delete_one(
        {"user_id": current_user["_id"], "media_id": media_id}
    )
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return {"message": "Favorite removed"}


@router.delete("/favorites")
async def clear_favorites(current_user=Depends(get_current_user)):
    result = await favorites_collection.delete_many({"user_id": current_user["_id"]})
    return {"message": "Favorites cleared", "deleted": result.deleted_count}

@router.post("/progress")
async def save_progress(
    progress: ProgressRequest,
    current_user=Depends(get_current_user),
):
    # Step 1.2A evented sync path (opt-in via event_id; fully backward-compatible).
    if progress.event_id is not None:
        return await apply_progress_event(
            progress_col=progress_collection,
            history_col=history_collection,
            user_id=current_user["_id"],
            progress=progress,
        )

    progress_percent = (
        progress.current_time / progress.duration
        if progress.duration > 0
        else 0
    )

    if progress_percent < 0.05:
        return {"message": "Progress too small to save."}

    # Separate anime and cinema records.
    identity = {
        "user_id": current_user["_id"],
        "media_id": progress.media_id,
        "media_source": progress.media_source,
    }

    # Determine whether this completion finishes the entire anime.
    is_anime_series = (
        progress.media_source == "anime"
        and progress.media_type == "tv"
    )

    is_final_anime_episode = (
        is_anime_series
        and progress.episode is not None
        and progress.total_episodes is not None
        and progress.episode >= progress.total_episodes
    )

    is_completed = progress.completed or progress_percent >= 0.95

    if is_completed:
        # An anime series episode can finish without the entire series
        # being completed. Advance its saved position to the next episode.
        if is_anime_series and not is_final_anime_episode:
            next_episode = (
                progress.episode + 1
                if progress.episode is not None
                else 1
            )

            await progress_collection.update_one(
                identity,
                {
                    "$set": {
                        "media_type": progress.media_type,
                        "media_source": progress.media_source,
                        "title": progress.title,
                        "poster": progress.poster,
                        "episode": next_episode,
                        "season": progress.season,
                        "total_episodes": progress.total_episodes,
                        "current_time": 0,
                        "duration": 0,
                        "updated_at": utc_now(),
                    }
                },
                upsert=True,
            )

            return {
                "message": "Anime episode completed. Next episode saved.",
                "next_episode": next_episode,
            }

        # Movies, cinema episodes, and final anime episodes go to history.
        # Protect any newer reset/deletion tombstone from being overwritten.
        history_written = await apply_legacy_history_completion(
            progress_col=progress_collection,
            history_col=history_collection,
            identity=identity,
            history_fields={
                "media_type": progress.media_type,
                "media_source": progress.media_source,
                "title": progress.title,
                "poster": progress.poster,
                "episode": progress.episode,
                "season": progress.season,
                "completed_at": utc_now(),
            },
        )
        if not history_written:
            return {
                "message": "Completion skipped; newer reset tombstone preserved."
            }

        return {
            "message": "Content added to Watch History."
        }

    # Normal playback progress.
    await progress_collection.update_one(
        identity,
        {
            "$set": {
                "media_type": progress.media_type,
                "media_source": progress.media_source,
                "title": progress.title,
                "poster": progress.poster,
                "current_time": progress.current_time,
                "duration": progress.duration,
                "episode": progress.episode,
                "season": progress.season,
                "total_episodes": progress.total_episodes,
                "updated_at": utc_now(),
            }
        },
        upsert=True,
    )

    return {"message": "Progress saved."}


@router.get("/progress")
async def get_progress(
    media_source: Literal["anime", "cinema"] | None = None,
    current_user=Depends(get_current_user),
):
    query = {
        "user_id": current_user["_id"],
        "completed": {"$ne": True},
    }

    if media_source == "anime":
        query["media_source"] = "anime"

    elif media_source == "cinema":
        # Older cinema records may not have media_source.
        query["$or"] = [
            {"media_source": "cinema"},
            {"media_source": {"$exists": False}},
        ]

    progress = await progress_collection.find(
        query
    ).sort("updated_at", -1).to_list(length=100)

    return normalize_mongo_docs(progress)

_INTERNAL_HISTORY_FIELDS = (
    "deleted",
    "reset_at",
    "record_epoch",
    "server_version",
    "last_applied_event_id",
)


@router.get("/history")
async def get_history(
    media_source: Literal["anime", "cinema"] | None = None,
    current_user=Depends(get_current_user),
):
    await repair_pending_history_mirrors(
        progress_collection,
        history_collection,
        current_user["_id"],
    )

    query = {
        "user_id": current_user["_id"],
        "deleted": {"$ne": True},
    }

    if media_source == "anime":
        query["media_source"] = "anime"

    elif media_source == "cinema":
        query["$or"] = [
            {"media_source": "cinema"},
            {"media_source": {"$exists": False}},
        ]

    history = await history_collection.find(
        query
    ).sort("completed_at", -1).to_list(length=100)

    history = await filter_history_for_pending_resets(
        progress_collection,
        current_user["_id"],
        history,
    )

    docs = normalize_mongo_docs(history)
    for doc in docs:
        for field in _INTERNAL_HISTORY_FIELDS:
            doc.pop(field, None)
    return docs

@router.get("/opening/seen/{media_type}/{media_id}")
async def has_opening_seen(media_type: str, media_id: str, current_user=Depends(get_current_user)):
    found = await opening_seen_collection.find_one(
        {"user_id": current_user["_id"], "media_type": media_type, "media_id": media_id}
    )
    return {"seen": found is not None}


@router.post("/opening/seen")
async def mark_opening_seen(payload: OpeningSeenRequest, current_user=Depends(get_current_user)):
    await opening_seen_collection.update_one(
        {"user_id": current_user["_id"], "media_id": payload.media_id, "media_type": payload.media_type},
        {"$set": {"title": payload.title, "seen_at": utc_now()}},
        upsert=True,
    )
    return {"message": "Opening marked as seen"}


@router.delete("/history/{media_id}")
async def delete_history(media_id: str, current_user=Depends(get_current_user)):
    removed = await tombstone_history_item(
        progress_col=progress_collection,
        history_col=history_collection,
        user_id=current_user["_id"],
        media_id=media_id,
    )
    if not removed:
        raise HTTPException(status_code=404, detail="History item not found")
    return {"message": "History item removed"}
