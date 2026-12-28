"""Focused CORS regression tests for Milestone D1.1."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

import server


class CorsConfigurationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(server.app)

    def test_allowed_origins_receive_cors_headers(self) -> None:
        allowed = (
            "https://localhost",
            "https://wought.vercel.app",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        )
        for origin in allowed:
            with self.subTest(origin=origin):
                resp = self.client.get("/", headers={"Origin": origin})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("access-control-allow-origin"), origin)
                self.assertEqual(resp.headers.get("access-control-allow-credentials"), "true")

    def test_untrusted_origin_is_rejected(self) -> None:
        resp = self.client.get("/", headers={"Origin": "https://evil.example"})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.headers.get("access-control-allow-origin"))

    def test_credentialed_preflight_for_capacitor_android_and_web(self) -> None:
        for origin in ("https://localhost", "https://wought.vercel.app"):
            with self.subTest(origin=origin):
                resp = self.client.options(
                    "/progress",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "authorization,content-type",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.headers.get("access-control-allow-origin"), origin)
                self.assertEqual(resp.headers.get("access-control-allow-credentials"), "true")

        blocked = self.client.options(
            "/progress",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertIsNone(blocked.headers.get("access-control-allow-origin"))


if __name__ == "__main__":
    unittest.main()
