"""Unit tests for the isolated /integrations/anyfilm FastAPI router."""

from __future__ import annotations

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from integrations.anyfilm.adapters.base import BaseProviderAdapter
from integrations.anyfilm.config import AnyFilmSettings
from integrations.anyfilm.registry import ProviderRegistry
from integrations.anyfilm.schemas import ProviderCapabilities, ProviderHealthStatus
from routers.anyfilm_integrations import create_anyfilm_router


class _StubAdapter(BaseProviderAdapter):
    provider_id = "anifam"
    provider_name = "Stub AniFam"
    capabilities = ProviderCapabilities(anime=True)

    async def health_check(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(provider_id="anifam", status="healthy")


class AnyFilmRouterTests(unittest.TestCase):
    def _build_client(self, *, master: bool, anifam: bool, register: bool = True) -> TestClient:
        settings = AnyFilmSettings(
            _env_file=None,
            integrations_enabled=master,
            anifam_enabled=anifam,
        )
        registry = ProviderRegistry(settings=settings)
        if register:
            registry.register(
                provider_id="anifam",
                provider_name="Stub AniFam",
                capabilities=ProviderCapabilities(anime=True),
                factory=_StubAdapter,
            )
        app = FastAPI()
        app.include_router(create_anyfilm_router(settings=settings, registry=registry))
        return TestClient(app)

    def test_status_and_providers_when_disabled(self) -> None:
        client = self._build_client(master=False, anifam=False)
        st = client.get("/integrations/anyfilm/status")
        self.assertEqual(st.status_code, 200)
        self.assertEqual(
            st.json(),
            {
                "enabled": False,
                "namespace": "/integrations/anyfilm",
                "registered_count": 1,
                "enabled_count": 0,
            },
        )
        pv = client.get("/integrations/anyfilm/providers")
        self.assertEqual(pv.status_code, 200)
        self.assertEqual(pv.json(), {"enabled": False, "providers": []})

        direct = client.get("/integrations/anyfilm/providers/anifam/search?q=naruto")
        self.assertEqual(direct.status_code, 503)
        self.assertEqual(direct.json()["error"], "integrations_disabled")

    def test_provider_disabled_and_not_found_errors(self) -> None:
        client = self._build_client(master=True, anifam=False)
        r_dis = client.get("/integrations/anyfilm/providers/anifam/health")
        self.assertEqual(r_dis.status_code, 503)
        self.assertEqual(r_dis.json()["error"], "provider_disabled")

        r_404 = client.get("/integrations/anyfilm/providers/unknown/search?q=test")
        self.assertEqual(r_404.status_code, 404)
        self.assertEqual(r_404.json()["error"], "provider_not_found")

    def test_unsupported_operation_returns_501(self) -> None:
        client = self._build_client(master=True, anifam=True)
        r_health = client.get("/integrations/anyfilm/providers/anifam/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.json()["status"], "healthy")

        r_search = client.get("/integrations/anyfilm/providers/anifam/search?q=test")
        self.assertEqual(r_search.status_code, 501)
        self.assertEqual(r_search.json()["error"], "unsupported_operation")


if __name__ == "__main__":
    unittest.main()
