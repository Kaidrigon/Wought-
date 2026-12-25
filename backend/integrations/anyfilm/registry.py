"""Controlled, dependency-injectable provider registry with lazy initialization.

Key guarantees:
- Rejects duplicate ``provider_id`` registrations with ``DuplicateProviderError``.
- Disabled providers are NEVER instantiated, initialized, or contacted.
- Health check failures are trapped and reported cleanly without crashing startup.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from threading import Lock
from typing import Callable

from .adapters.base import BaseProviderAdapter
from .config import AnyFilmSettings
from .exceptions import (
    DuplicateProviderError,
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProviderNotFoundError,
)
from .health import ProviderHealthTracker
from .schemas import ProviderCapabilities, ProviderHealthStatus, ProviderInfo

logger = logging.getLogger(__name__)

AdapterFactory = Callable[[], BaseProviderAdapter]


@dataclass(frozen=True)
class _ProviderEntry:
    provider_id: str
    provider_name: str
    capabilities: ProviderCapabilities
    factory: AdapterFactory


class ProviderRegistry:
    """Explicit registry mapping ``provider_id`` -> lazy adapter factory."""

    def __init__(
        self,
        settings: AnyFilmSettings,
        health_tracker: ProviderHealthTracker | None = None,
    ) -> None:
        self._settings = settings
        self._health = health_tracker or ProviderHealthTracker(
            failure_threshold=settings.health_failure_threshold,
            cooldown_seconds=settings.health_cooldown_seconds,
            cache_ttl_seconds=settings.health_cache_ttl_seconds,
        )
        self._lock = Lock()
        self._entries: dict[str, _ProviderEntry] = {}
        self._instances: dict[str, BaseProviderAdapter] = {}

    @property
    def settings(self) -> AnyFilmSettings:
        return self._settings

    @property
    def health(self) -> ProviderHealthTracker:
        return self._health

    def register(
        self,
        *,
        provider_id: str,
        provider_name: str,
        capabilities: ProviderCapabilities,
        factory: AdapterFactory,
    ) -> None:
        """Register a provider lazily. Raises ``DuplicateProviderError`` on collision."""
        normalized = provider_id.strip().lower()
        if not normalized:
            raise ValueError("provider_id cannot be empty.")

        with self._lock:
            if normalized in self._entries:
                raise DuplicateProviderError(
                    f"Provider '{normalized}' is already registered.",
                    provider_id=normalized,
                )
            self._entries[normalized] = _ProviderEntry(
                provider_id=normalized,
                provider_name=provider_name,
                capabilities=capabilities,
                factory=factory,
            )

    def registered_ids(self) -> list[str]:
        """Return registered provider IDs in deterministic sorted order."""
        with self._lock:
            return sorted(self._entries.keys())

    def enabled_ids(self) -> list[str]:
        """Return enabled provider IDs in deterministic sorted order."""
        return [
            pid
            for pid in self.registered_ids()
            if self._settings.is_provider_enabled(pid)
        ]

    def is_registered(self, provider_id: str) -> bool:
        normalized = provider_id.strip().lower()
        with self._lock:
            return normalized in self._entries

    def is_initialized(self, provider_id: str) -> bool:
        normalized = provider_id.strip().lower()
        with self._lock:
            return normalized in self._instances

    def get_adapter(self, provider_id: str) -> BaseProviderAdapter:
        """Resolve and lazily initialize an enabled provider adapter."""
        normalized = provider_id.strip().lower()

        if not self._settings.integrations_enabled:
            raise IntegrationsDisabledError(
                "AnyFilm integrations are currently disabled.",
                provider_id=normalized,
            )

        with self._lock:
            entry = self._entries.get(normalized)

        if entry is None:
            raise ProviderNotFoundError(
                f"Provider '{normalized}' is not registered.",
                provider_id=normalized,
            )

        if not self._settings.is_provider_enabled(normalized):
            raise ProviderDisabledError(
                f"Provider '{normalized}' is disabled by configuration.",
                provider_id=normalized,
            )

        with self._lock:
            instance = self._instances.get(normalized)
            if instance is None:
                instance = entry.factory()
                self._instances[normalized] = instance
            return instance

    def list_providers(self, *, include_disabled: bool = False) -> list[ProviderInfo]:
        """List provider metadata without initializing disabled (or lazy) adapters."""
        with self._lock:
            entries = [self._entries[k] for k in sorted(self._entries.keys())]
            initialized = set(self._instances.keys())

        results: list[ProviderInfo] = []
        for entry in entries:
            enabled = self._settings.is_provider_enabled(entry.provider_id)
            if not enabled and not include_disabled:
                continue
            results.append(
                ProviderInfo(
                    provider_id=entry.provider_id,
                    provider_name=entry.provider_name,
                    enabled=enabled,
                    initialized=entry.provider_id in initialized,
                    capabilities=entry.capabilities,
                    health_status=self._health.get_provider_status(
                        entry.provider_id,
                        enabled=enabled,
                    ),
                )
            )
        return results

    async def check_provider_health(self, provider_id: str) -> ProviderHealthStatus:
        """Run a provider health check safely without crashing the application."""
        adapter = self.get_adapter(provider_id)
        try:
            status = await adapter.health_check()
            if status.status == "healthy":
                self._health.record_success(
                    adapter.provider_id,
                    message=status.message,
                )
            else:
                self._health.record_failure(
                    adapter.provider_id,
                    message=status.message or f"Health check returned status '{status.status}'.",
                )
            return self._health.get_provider_status(adapter.provider_id, enabled=True)
        except Exception as exc:
            logger.warning(
                "Health check failed for provider '%s': %s",
                adapter.provider_id,
                type(exc).__name__,
            )
            self._health.record_failure(
                adapter.provider_id,
                message=str(exc) or type(exc).__name__,
            )
            return self._health.get_provider_status(adapter.provider_id, enabled=True)

    async def close_all(self) -> None:
        """Close all initialized adapters safely."""
        with self._lock:
            instances = list(self._instances.values())
            self._instances.clear()

        for adapter in instances:
            try:
                await adapter.close()
            except Exception as exc:
                logger.warning(
                    "Error closing provider '%s': %s",
                    adapter.provider_id,
                    type(exc).__name__,
                )
