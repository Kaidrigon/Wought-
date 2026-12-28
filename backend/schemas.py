from pydantic import BaseModel, EmailStr, Field
from typing import Literal

class RegisterRequest(BaseModel):
    username: str
    email: EmailStr
    password: str

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class FavoriteRequest(BaseModel):
    media_id: str
    media_type: str
    title: str
    poster: str | None = None

class ProgressRequest(BaseModel):
    media_id: str = Field(..., min_length=1, max_length=160)
    media_type: str = Field(..., min_length=1, max_length=20)
    title: str = Field(..., max_length=300)
    poster: str | None = None

    current_time: int = Field(..., ge=0)
    duration: int = Field(..., ge=0)
    completed: bool = False

    # Missing value means cinema, preserving existing WatchPage requests.
    media_source: Literal["cinema", "anime"] = "cinema"

    # Anime-specific information.
    episode: int | None = Field(default=None, ge=0)
    season: int | None = Field(default=None, ge=0)
    total_episodes: int | None = Field(default=None, ge=0)

    # Optional Step 1.2A synchronization fields (omitted by legacy clients).
    event_id: str | None = Field(default=None, min_length=4, max_length=128)
    record_epoch: int | None = Field(default=None, ge=0)
    base_server_version: int | None = Field(default=None, ge=0)
    client_created_at: str | None = Field(default=None, max_length=64)
    client_sent_at: str | None = Field(default=None, max_length=64)
    explicit_reset: bool = False

class OpeningSeenRequest(BaseModel):
    media_id: str
    media_type: str
    title: str
    
class RoastRequest(BaseModel):

    description: str = Field(..., min_length=1, max_length=4000)

    title: str | None = Field(default=None, max_length=300)

    media_type: str | None = Field(default=None, max_length=40)
