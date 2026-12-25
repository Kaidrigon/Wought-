"""Isolated MovieBox provider package (disabled by default)."""

from .config import MovieBoxConfig
from .proxy import MovieBoxMp4Proxy
from .service import MOVIEBOX_CAPABILITIES, MovieBoxAdapter, build_moviebox_factory

__all__ = [
    "MOVIEBOX_CAPABILITIES",
    "MovieBoxAdapter",
    "MovieBoxConfig",
    "MovieBoxMp4Proxy",
    "build_moviebox_factory",
]
