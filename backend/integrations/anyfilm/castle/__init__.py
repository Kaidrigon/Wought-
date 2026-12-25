"""Isolated Castle provider package (separate from legacy ``meowtv.py``)."""

from .config import CastleConfig
from .service import CASTLE_CAPABILITIES, CastleAdapter, build_castle_factory

__all__ = [
    "CASTLE_CAPABILITIES",
    "CastleAdapter",
    "CastleConfig",
    "build_castle_factory",
]
