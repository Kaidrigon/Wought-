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
    media_id: str
    media_type: str
    title: str
    poster: str | None = None

    current_time: int
    duration: int
    completed: bool = False

    # Missing value means cinema, preserving existing WatchPage requests.
    media_source: Literal["cinema", "anime"] = "cinema"

    # Anime-specific information.
    episode: int | None = None
    season: int | None = None
    total_episodes: int | None = None

class OpeningSeenRequest(BaseModel):
    media_id: str
    media_type: str
    title: str
    
class RoastRequest(BaseModel):

    description: str = Field(..., min_length=1, max_length=4000)

    title: str | None = Field(default=None, max_length=300)

    media_type: str | None = Field(default=None, max_length=40)
