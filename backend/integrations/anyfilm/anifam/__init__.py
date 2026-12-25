"""Isolated AniFam provider integration package.

Importing this module performs zero network calls and does not instantiate an
HTTP client until ``AniFamAdapter`` is lazily requested while enabled.
"""

from .config import AniFamConfig
from .service import ANIFAM_CAPABILITIES, AniFamAdapter, build_anifam_factory

__all__ = [
    "ANIFAM_CAPABILITIES",
    "AniFamAdapter",
    "AniFamConfig",
    "build_anifam_factory",
]
