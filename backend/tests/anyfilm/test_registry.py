"""Unit tests for config, registry, lazy init, duplicate rejection, and health tracking."""

from __future__ import annotations

import unittest

from integrations.anyfilm.adapters.base import BaseProviderAdapter
from integrations.anyfilm.config import AnyFilmSettings
from integrations.anyfilm.exceptions import (
    DuplicateProviderError,
    IntegrationsDisabledError,
    ProviderDisabledError,
    ProviderNotFoundError,
    UnsupportedOperationError,
)
from integrations.anyfilm.health import ProviderHealthTracker
from integrations.anyfilm.registry import ProviderRegistry
from integrations.anyfilm.schemas import (
    ProviderCapabilities,
    ProviderHealthStatus,
    StreamSource,
)


class _DummyAdapter(BaseProviderAdapter):
    provider_id = "anifam"
    provider_name = "Dummy AniFam"
    capabilities = ProviderCapabilities(anime=True, search=True)

    def __init__(self, *, health_result: ProviderHealthStatus | None = None, raise_health: bool = False) -> None:
        self._health_result = health_result
        self._raise_health = raise_health
        self.closed = False

    async def health_check(self) -> ProviderHealthStatus:
        if self._raise_health:
            raise RuntimeError("boom")
        return self._health_result or ProviderHealthStatus(provider_id=self.provider_id, status="healthy")

    async def close(self) -> None:
        self.closed = True


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ConfigAndRegistryTests(unittest.IsolatedAsyncioTestCase):
    def test_all_feature_flags_default_false(self) -> None:
        settings = AnyFilmSettings(_env_file=None)
        self.assertFalse(settings.integrations_enabled)
        self.assertFalse(settings.anifam_enabled)
        self.assertFalse(settings.castle_enabled)
        self.assertFalse(settings.moviebox_enabled)
        self.assertFalse(settings.auto_fallback)
        self.assertFalse(settings.is_provider_enabled("anifam"))

    def test_duplicate_provider_id_rejected(self) -> None:
        registry = ProviderRegistry(AnyFilmSettings(_env_file=None))
        registry.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ProviderCapabilities(anime=True),
            factory=_DummyAdapter,
        )
        with self.assertRaises(DuplicateProviderError):
            registry.register(
                provider_id="ANIFAM",
                provider_name="AniFam Duplicate",
                capabilities=ProviderCapabilities(anime=True),
                factory=_DummyAdapter,
            )

    def test_disabled_providers_are_never_initialized(self) -> None:
        calls = 0

        def factory() -> BaseProviderAdapter:
            nonlocal calls
            calls += 1
            return _DummyAdapter()

        # Master switch off.
        reg_off = ProviderRegistry(AnyFilmSettings(_env_file=None, integrations_enabled=False, anifam_enabled=True))
        reg_off.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ProviderCapabilities(anime=True),
            factory=factory,
        )
        self.assertEqual(reg_off.list_providers(include_disabled=False), [])
        with self.assertRaises(IntegrationsDisabledError):
            reg_off.get_adapter("anifam")
        self.assertEqual(calls, 0)

        # Master switch on, provider flag off.
        reg_p_off = ProviderRegistry(AnyFilmSettings(_env_file=None, integrations_enabled=True, anifam_enabled=False))
        reg_p_off.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ProviderCapabilities(anime=True),
            factory=factory,
        )
        self.assertEqual(reg_p_off.list_providers(include_disabled=False), [])
        with self.assertRaises(ProviderDisabledError):
            reg_p_off.get_adapter("anifam")
        self.assertEqual(calls, 0)

        # Unknown provider.
        with self.assertRaises(ProviderNotFoundError):
            reg_p_off.get_adapter("nonexistent")

    async def test_enabled_provider_lazy_init_and_close(self) -> None:
        calls = 0
        created: list[_DummyAdapter] = []

        def factory() -> BaseProviderAdapter:
            nonlocal calls
            calls += 1
            adapter = _DummyAdapter()
            created.append(adapter)
            return adapter

        reg = ProviderRegistry(AnyFilmSettings(_env_file=None, integrations_enabled=True, anifam_enabled=True))
        reg.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ProviderCapabilities(anime=True),
            factory=factory,
        )
        self.assertEqual(calls, 0)
        self.assertFalse(reg.is_initialized("anifam"))
        # Listing must not instantiate lazy adapter.
        listed = reg.list_providers()
        self.assertEqual(len(listed), 1)
        self.assertFalse(listed[0].initialized)
        self.assertEqual(calls, 0)

        a1 = reg.get_adapter("anifam")
        a2 = reg.get_adapter("anifam")
        self.assertIs(a1, a2)
        self.assertEqual(calls, 1)
        self.assertTrue(reg.is_initialized("anifam"))

        await reg.close_all()
        self.assertTrue(created[0].closed)
        self.assertFalse(reg.is_initialized("anifam"))

    async def test_health_failure_does_not_crash(self) -> None:
        clock = _FakeClock()
        tracker = ProviderHealthTracker(failure_threshold=2, cooldown_seconds=60.0, clock=clock)
        reg = ProviderRegistry(
            AnyFilmSettings(_env_file=None, integrations_enabled=True, anifam_enabled=True),
            health_tracker=tracker,
        )
        reg.register(
            provider_id="anifam",
            provider_name="AniFam",
            capabilities=ProviderCapabilities(anime=True),
            factory=lambda: _DummyAdapter(raise_health=True),
        )
        s1 = await reg.check_provider_health("anifam")
        self.assertEqual(s1.status, "degraded")
        self.assertEqual(s1.consecutive_failures, 1)
        self.assertFalse(s1.cooling_down)

        s2 = await reg.check_provider_health("anifam")
        self.assertEqual(s2.status, "cooling_down")
        self.assertTrue(s2.cooling_down)

        clock.advance(61.0)
        s3 = tracker.get_provider_status("anifam", enabled=True)
        self.assertEqual(s3.status, "unhealthy")
        self.assertFalse(s3.cooling_down)

    async def test_unsupported_operation_raises_typed_error(self) -> None:
        adapter = _DummyAdapter()
        with self.assertRaises(UnsupportedOperationError):
            await adapter.search("test")
        with self.assertRaises(UnsupportedOperationError):
            await adapter.get_details("1")
        with self.assertRaises(UnsupportedOperationError):
            await adapter.get_episodes("1")
        with self.assertRaises(UnsupportedOperationError):
            await adapter.get_streams("1")

    def test_sensitive_headers_stripped_in_schema(self) -> None:
        src = StreamSource(
            source_id="s1",
            provider_id="anifam",
            server_name="Primary",
            stream_url="https://example.com/master.m3u8",
            stream_type="hls",
            required_headers={
                "Referer": "https://zokoanime.video/",
                "Origin": "https://zokoanime.video",
                "Authorization": "Bearer secret",
                "Cookie": "session=secret",
                "X-API-Key": "secret",
                "X-Tr-Signature": "secret",
                "X-Client-Token": "secret",
            },
        )
        self.assertEqual(
            src.required_headers,
            {
                "Referer": "https://zokoanime.video/",
                "Origin": "https://zokoanime.video",
            },
        )


if __name__ == "__main__":
    unittest.main()
