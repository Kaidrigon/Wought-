"""Isolated AnyFilm provider integration ecosystem for Wought+.

Importing this package performs zero network calls and does not initialize
any provider adapters.
"""

from .config import AnyFilmSettings, load_settings
from .exceptions import (
    AnyFilmIntegrationError,
    DuplicateProviderError,
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProviderNotFoundError,
    ProxyBlockedError,
    UnsupportedOperationError,
    UpstreamAccessError,
    UpstreamError,
    UpstreamTimeoutError,
)
from .health import ProviderHealthTracker
from .proxy import AnyFilmProxyService, PlaybackRefStore
from .registry import ProviderRegistry
from .selector import SelectionContext, SourceSelector

__all__ = [
    "AnyFilmIntegrationError",
    "AnyFilmProxyService",
    "AnyFilmSettings",
    "DuplicateProviderError",
    "IntegrationsDisabledError",
    "PlaybackRefStore",
    "ProviderDisabledError",
    "ProviderHealthTracker",
    "ProviderNotFoundError",
    "ProviderRegistry",
    "ProxyBlockedError",
    "SelectionContext",
    "SourceSelector",
    "UnsupportedOperationError",
    "UpstreamAccessError",
    "UpstreamError",
    "UpstreamTimeoutError",
    "load_settings",
]
