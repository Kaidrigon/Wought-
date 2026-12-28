"""Regression checks ensuring existing Wought+ routes remain registered and intact."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import server


class ExistingRoutesRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(server.app)
        cls.paths = {route.path for route in server.app.routes}

    def test_required_existing_routes_still_registered(self) -> None:
        required = {
            "/",
            "/proxy-image",
            "/proxy-anime-image",
            "/search",
            "/search/anime",
        }
        missing = required - self.paths
        self.assertEqual(missing, set(), f"Missing routes: {sorted(missing)}")

    def test_decommissioned_cloud_streaming_routes_not_registered(self) -> None:
        decommissioned = {
            "/integrations/anyfilm/status",
            "/integrations/anyfilm/providers",
            "/integrations/anyfilm/providers/{provider_id}/health",
            "/integrations/anyfilm/providers/{provider_id}/search",
            "/integrations/anyfilm/providers/{provider_id}/details/{media_id}",
            "/integrations/anyfilm/providers/{provider_id}/episodes/{media_id}",
            "/integrations/anyfilm/providers/{provider_id}/streams",
            "/integrations/anyfilm/proxy/hls/{ref}",
            "/integrations/anyfilm/proxy/segment/{ref}",
            "/integrations/anyfilm/proxy/subtitle/{ref}",
            "/integrations/anyfilm/proxy/key/{ref}",
            "/integrations/anyfilm/proxy/moviebox/{ref}",
            "/integrations/anivexa/status",
            "/integrations/anivexa/providers",
            "/integrations/anivexa/map/{anilist_id}",
            "/integrations/anivexa/episodes/{anilist_id}",
            "/integrations/anivexa/episodes/{provider}/{anilist_id}",
            "/integrations/anivexa/watch/{provider}/{anilist_id}/{episode_id}",
            "/integrations/anivexa/subtitles/{provider}/{anilist_id}/{episode_id}",
            "/integrations/anivexa/proxy/hls/{ref}",
            "/integrations/anivexa/proxy/segment/{ref}",
            "/integrations/anivexa/proxy/key/{ref}",
            "/integrations/anivexa/proxy/subtitle/{ref}",
            "/integrations/anivexa/proxy/mp4/{ref}",
        }
        still_present = decommissioned & self.paths
        self.assertEqual(
            still_present,
            set(),
            f"Decommissioned cloud streaming routes still mounted: {sorted(still_present)}",
        )

    def test_retired_meowtv_routes_not_registered(self) -> None:
        retired = {
            "/integrations/meowtv/health",
            "/integrations/meowtv/home",
            "/integrations/meowtv/search",
            "/integrations/meowtv/details/{media_id}",
        }
        still_present = retired & self.paths
        self.assertEqual(still_present, set(), f"Retired routes still mounted: {sorted(still_present)}")

    def test_root_endpoint_unchanged(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"message": "Welcome to the Wought+ API"})

    def test_anyfilm_and_anivexa_routes_return_404(self) -> None:
        self.assertEqual(self.client.get("/integrations/anyfilm/status").status_code, 404)
        self.assertEqual(self.client.get("/integrations/anivexa/status").status_code, 404)

    def test_proxy_anime_image_rejects_non_anilist_url(self) -> None:
        resp = self.client.get("/proxy-anime-image", params={"url": "https://example.com/a.jpg"})
        self.assertEqual(resp.status_code, 400)

    def test_proxy_image_route_handles_mocked_upstream(self) -> None:
        fake_resp = AsyncMock()
        fake_resp.content = b"imgbytes"
        fake_resp.headers = {"content-type": "image/jpeg"}
        fake_resp.raise_for_status = lambda: None

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return None
            async def get(self, *args, **kwargs):
                return fake_resp

        with patch("routers.catalog.httpx.AsyncClient", _FakeClient):
            resp = self.client.get("/proxy-image", params={"path": "abc.jpg", "size": "w500"})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.content, b"imgbytes")

    def test_search_and_search_anime_routes_respond(self) -> None:
        fake_tmdb = {"results": [{"id": 1, "media_type": "movie", "title": "Test", "release_date": "2024-01-01", "overview": "d", "poster_path": "/p.jpg", "backdrop_path": "/b.jpg", "genre_ids": []}]}
        fake_anilist = {"data": {"Page": {"media": [{"id": 2, "format": "TV", "title": {"english": "Anime"}, "description": "d", "coverImage": {"large": "https://anilist.co/i.jpg"}, "genres": [], "startDate": {"year": 2024}}]}}}

        with patch("routers.catalog.ensure_tmdb_token", return_value="dummy"), \
             patch("routers.catalog.fetch_tmdb_json", new=AsyncMock(return_value=fake_tmdb)):
            r1 = self.client.get("/search", params={"title": "Test"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.json()[0]["tmdb_id"], 1)

        with patch("routers.catalog.fetch_anilist_json", new=AsyncMock(return_value=fake_anilist)):
            r2 = self.client.get("/search/anime", params={"title": "Anime"})
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()[0]["anilist_id"], 2)


if __name__ == "__main__":
    unittest.main()
