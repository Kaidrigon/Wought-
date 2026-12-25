"""Instance-based health tracker for AnyFilm providers and individual sources.

Avoids global mutable state: inject a ``ProviderHealthTracker`` into each
``ProviderRegistry`` / ``SourceSelector`` instance (or FastAPI dependency).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Callable

from .schemas import ProviderHealthStatus


@dataclass
class _HealthRecord:
    consecutive_failures: int = 0
    successful_checks: int = 0
    last_checked_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_mono: float | None = None
    last_message: str | None = None


class ProviderHealthTracker:
    """Thread-safe, bounded TTL health tracker for providers and source IDs."""

    def __init__(
        self,
        *,
        failure_threshold: int = 2,
        cooldown_seconds: float = 60.0,
        cache_ttl_seconds: float = 300.0,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._cooldown_seconds = max(0.0, cooldown_seconds)
        self._cache_ttl_seconds = max(1.0, cache_ttl_seconds)
        self._max_entries = max(16, max_entries)
        self._clock = clock
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        self._lock = Lock()
        self._providers: dict[str, _HealthRecord] = {}
        self._sources: dict[tuple[str, str], _HealthRecord] = {}

    def _prune_sources_locked(self, now_mono: float) -> None:
        if len(self._sources) <= self._max_entries:
            return
        expired = [
            key
            for key, rec in self._sources.items()
            if rec.last_failure_mono is not None
            and (now_mono - rec.last_failure_mono) >= self._cache_ttl_seconds
        ]
        for key in expired:
            self._sources.pop(key, None)
        if len(self._sources) > self._max_entries:
            # Drop oldest entries by insertion order.
            overflow = len(self._sources) - self._max_entries
            for key in list(self._sources.keys())[:overflow]:
                self._sources.pop(key, None)

    def _is_cooling_down(self, rec: _HealthRecord, now_mono: float) -> bool:
        if rec.consecutive_failures < self._failure_threshold:
            return False
        if rec.last_failure_mono is None:
            return False
        return (now_mono - rec.last_failure_mono) < self._cooldown_seconds

    def record_success(
        self,
        provider_id: str,
        *,
        source_id: str | None = None,
        message: str | None = None,
    ) -> None:
        """Record a successful check or playback resolution."""
        now_wall = self._wall_clock()
        with self._lock:
            rec = self._providers.setdefault(provider_id, _HealthRecord())
            rec.consecutive_failures = 0
            rec.successful_checks += 1
            rec.last_checked_at = now_wall
            rec.last_success_at = now_wall
            rec.last_message = message

            if source_id:
                srec = self._sources.setdefault((provider_id, source_id), _HealthRecord())
                srec.consecutive_failures = 0
                srec.successful_checks += 1
                srec.last_checked_at = now_wall
                srec.last_success_at = now_wall
                srec.last_message = message
                self._prune_sources_locked(self._clock())

    def record_failure(
        self,
        provider_id: str,
        *,
        source_id: str | None = None,
        message: str | None = None,
    ) -> None:
        """Record a failure without ever raising an exception."""
        now_mono = self._clock()
        now_wall = self._wall_clock()
        with self._lock:
            rec = self._providers.setdefault(provider_id, _HealthRecord())
            rec.consecutive_failures += 1
            rec.last_checked_at = now_wall
            rec.last_failure_at = now_wall
            rec.last_failure_mono = now_mono
            rec.last_message = message

            if source_id:
                srec = self._sources.setdefault((provider_id, source_id), _HealthRecord())
                srec.consecutive_failures += 1
                srec.last_checked_at = now_wall
                srec.last_failure_at = now_wall
                srec.last_failure_mono = now_mono
                srec.last_message = message
                self._prune_sources_locked(now_mono)

    def get_provider_status(
        self,
        provider_id: str,
        *,
        enabled: bool = True,
    ) -> ProviderHealthStatus:
        """Return a safe public health snapshot for ``provider_id``."""
        if not enabled:
            return ProviderHealthStatus(
                provider_id=provider_id,
                status="disabled",
                cooling_down=False,
                message="Provider is disabled by configuration.",
            )

        now_mono = self._clock()
        with self._lock:
            rec = self._providers.get(provider_id)
            if rec is None:
                return ProviderHealthStatus(
                    provider_id=provider_id,
                    status="unknown",
                )

            cooling = self._is_cooling_down(rec, now_mono)
            if cooling:
                state = "cooling_down"
            elif rec.consecutive_failures >= self._failure_threshold:
                state = "unhealthy"
            elif rec.consecutive_failures > 0:
                state = "degraded"
            elif rec.successful_checks > 0:
                state = "healthy"
            else:
                state = "unknown"

            return ProviderHealthStatus(
                provider_id=provider_id,
                status=state,
                consecutive_failures=rec.consecutive_failures,
                successful_checks=rec.successful_checks,
                last_checked_at=rec.last_checked_at,
                last_failure_at=rec.last_failure_at,
                last_success_at=rec.last_success_at,
                cooling_down=cooling,
                message=rec.last_message,
            )

    def is_source_cooling_down(self, provider_id: str, source_id: str) -> bool:
        """Return True if a specific source is currently cooling down."""
        now_mono = self._clock()
        with self._lock:
            rec = self._sources.get((provider_id, source_id))
            if rec is None:
                return False
            return self._is_cooling_down(rec, now_mono)

    def get_source_failure_count(self, provider_id: str, source_id: str) -> int:
        with self._lock:
            rec = self._sources.get((provider_id, source_id))
            return rec.consecutive_failures if rec else 0

    def get_source_success_count(self, provider_id: str, source_id: str) -> int:
        with self._lock:
            rec = self._sources.get((provider_id, source_id))
            return rec.successful_checks if rec else 0

    def reset(self, provider_id: str | None = None) -> None:
        """Clear recorded health data (primarily for testing)."""
        with self._lock:
            if provider_id is None:
                self._providers.clear()
                self._sources.clear()
                return
            self._providers.pop(provider_id, None)
            for key in [k for k in self._sources if k[0] == provider_id]:
                self._sources.pop(key, None)
