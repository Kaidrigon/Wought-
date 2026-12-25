# AnyFilm Integration Changelog

## Phase 1 — Architecture & Baseline Inspection (2026-12-25)
- **Files created in Wought+:** None (Phase 1 is inspection/design only).
- **Files modified in Wought+:** None.
- **Files modified in AnyFilm:** None.
- **Documentation created (in isolated scratch workspace):**
  - `ANYFILM_INTEGRATION_ARCHITECTURE.md`
  - `ANYFILM_INTEGRATION_CHANGELOG.md`
  - `ANYFILM_INTEGRATION_TEST_REPORT.md`
  - `ANYFILM_INTEGRATION_ROLLBACK.md`
- **Key baseline discoveries recorded:**
  - `backend/integrations/meowtv.py` and `backend/routers/integrations.py` already exist (untracked WIP; `meowtv.py` is Castle's catalog API).
  - No HLS or generic video proxy exists in Wought+ backend (only `/proxy-image` and `/proxy-anime-image`).
  - Existing `VideoPlayer.tsx` and `AnimeVideoPlayer.tsx` are `<iframe>` embed players; `hls.js` is not yet installed.
  - All required backend Python deps (`httpx`, `cryptography`, `pydantic-settings`, `fastapi`, `motor`) are already in `backend/requirements.txt`.
- **Next step:** Awaiting explicit approval to begin Phase 2 (isolated backend infrastructure).

## Phase 2 — Isolated Backend Infrastructure (2026-12-25)
- **Files created:**
  - `backend/integrations/anyfilm/__init__.py`
  - `backend/integrations/anyfilm/config.py`
  - `backend/integrations/anyfilm/exceptions.py`
  - `backend/integrations/anyfilm/schemas.py`
  - `backend/integrations/anyfilm/health.py`
  - `backend/integrations/anyfilm/registry.py`
  - `backend/integrations/anyfilm/selector.py`
  - `backend/integrations/anyfilm/adapters/__init__.py`
  - `backend/integrations/anyfilm/adapters/base.py`
  - `backend/integrations/anyfilm/anifam/__init__.py` (placeholder only)
  - `backend/integrations/anyfilm/castle/__init__.py` (placeholder only; separate from `meowtv.py`)
  - `backend/integrations/anyfilm/moviebox/__init__.py` (placeholder only; on hold)
  - `backend/routers/anyfilm_integrations.py` (`/integrations/anyfilm/*` router skeleton)
  - `backend/tests/anyfilm/__init__.py`
  - `backend/tests/anyfilm/test_registry.py`
  - `backend/tests/anyfilm/test_selector.py`
  - `backend/tests/anyfilm/test_router.py`
  - `backend/tests/anyfilm/test_regression.py`
  - `docs/anyfilm-integration/*.md` (copied from Phase 1 scratch reports; originals preserved)
- **Existing files modified:**
  - `backend/server.py` — added `logging` logger + `try/except`-guarded `app.include_router(anyfilm_integrations.router)` so an integration failure cannot crash Wought+ startup.
- **Unchanged WIP preserved:** `backend/integrations/meowtv.py`, `backend/routers/integrations.py`, `frontend/src/services/player/*`, `frontend/src/services/integrations/*`, all existing routers/players.
- **Not implemented in Phase 2 (by design):** AniFam upstream API calls, HLS proxy, Castle, MovieBox, frontend changes, package installs.
- **Next step:** Stop and await explicit approval before Phase 3 (AniFam backend).

## Phase 3 — AniFam Backend Implementation (2026-12-25)
- **Files created:**
  - `backend/integrations/anyfilm/anifam/config.py`
  - `backend/integrations/anyfilm/anifam/models.py`
  - `backend/integrations/anyfilm/anifam/client.py`
  - `backend/integrations/anyfilm/anifam/parser.py`
  - `backend/integrations/anyfilm/anifam/resolver.py`
  - `backend/integrations/anyfilm/anifam/service.py`
  - `backend/tests/anyfilm/test_anifam.py`
- **Files modified:**
  - `backend/integrations/anyfilm/anifam/__init__.py` — exports `ANIFAM_CAPABILITIES`, `AniFamAdapter`, `AniFamConfig`, `build_anifam_factory` (zero network calls on import).
  - `backend/integrations/anyfilm/schemas.py` — tightened `sanitize_public_headers()` from a denylist to a strict allowlist (`referer`, `origin`, `user-agent`) so arbitrary upstream headers can never leak through public API responses.
  - `backend/routers/anyfilm_integrations.py` — lazily registers `anifam` when `register_defaults=True` and `registry is None` (zero init/traffic while disabled).
- **Unchanged existing Wought+ files:** `backend/server.py`, `backend/integrations/meowtv.py`, `backend/routers/integrations.py`, `backend/routers/catalog.py`, all existing providers/players/frontend files.
- **Not implemented in Phase 3 (by design):** HLS proxy, `hls.js`, frontend adapter/player, Castle, MovieBox.
- **Next step:** Stop and await explicit approval before Phase 4 (SSRF-hardened HLS proxy).

## Phase 4 — AniFam HLS / Segment / Subtitle Proxy (2026-12-25)
- **Files created:**
  - `backend/integrations/anyfilm/proxy.py` — SSRF-hardened `AnyFilmProxyService`, `PlaybackRefStore`, `validate_upstream_url()`, `is_verified_mpeg_ts()`, `normalize_segment_content_type()`, `validate_webvtt_payload()`, `sanitize_client_range()`.
  - `backend/tests/anyfilm/test_proxy.py` — 11 mocked security & HLS/segment/subtitle tests.
- **Files modified:**
  - `backend/integrations/anyfilm/config.py` — added `anifam_allowed_media_hosts` (`hls.dramahot.top,hls1.drama1.cfd,ncdn.imgnex.top,hc6kp.mysubsplay.com`), TTL, max-entries, size caps, max redirects (`3`), max concurrency (`16`), and `proxy_allow_cross_host_redirects=False`.
  - `backend/integrations/anyfilm/__init__.py` — exports `AnyFilmProxyService` and `PlaybackRefStore`.
  - `backend/routers/anyfilm_integrations.py` — injects `AnyFilmProxyService`, rewrites proxy-required `/streams` URLs to opaque `/integrations/anyfilm/proxy/...` tokens (stripping public `required_headers`), and adds `/proxy/hls/{ref}`, `/proxy/segment/{ref}`, `/proxy/subtitle/{ref}`, `/proxy/key/{ref}`.
- **Unchanged existing Wought+ files:** `backend/server.py`, `backend/integrations/meowtv.py`, `backend/routers/integrations.py`, `backend/routers/catalog.py` (`/proxy-image`, `/proxy-anime-image`), all existing providers/players/frontend files.
- **Not implemented in Phase 4 (by design):** `hls.js`, frontend adapter, `AnyFilmHlsPlayer.tsx`, Castle, MovieBox, enabling feature flags.
- **Next step:** Stop and await explicit approval before Phase 5 (frontend adapter + isolated `AnyFilmHlsPlayer.tsx`).

## Phase 4.5 — Live Integration Verification (2026-12-25)
- Created `docs/anyfilm-integration/ANYFILM_PHASE4_5_LIVE_TEST_REPORT.md` (zero code changes).
- Verified *Solo Leveling* Ep 1 (`id=2824`, `ep=36147`, `sub`) live through `AniFamAdapter` + `AnyFilmProxyService`: primary `anifam_anifam` passed end-to-end (master/audio/variant `200`, zero leaked URLs, `206` `0x47` `video/mp2t`, 3/3 `WEBVTT` subtitles `200`, invalid/expired ref `403`). Backup servers `HD-1` / `Vidstream-2` / `Vidstream-1` failed closed with `403 proxy_blocked` (inner playlist host outside default allowlist).
- Re-ran 43-test regression suite: `OK` (`0.407s`).

## Phase 5 — AniFam Frontend Adapter + Isolated HLS Player (2026-12-25)
- **Dependency added:** `hls.js@1.7.5` in `frontend/package.json` / `frontend/package-lock.json` (no unrelated upgrades).
- **Files created:**
  - `frontend/src/services/integrations/anyfilm/types.ts`
  - `frontend/src/services/integrations/anyfilm/config.ts` (`VITE_ENABLE_ANIFAM` defaults `false`; optional local-dev `VITE_ANYFILM_API_BASE_URL`; strict proxy-prefix validator)
  - `frontend/src/services/integrations/anyfilm/api.ts` (reuses `apiFetch`, optional local-dev base override, typed error handling, `AbortSignal` support)
  - `frontend/src/services/integrations/anyfilm/providerAdapter.ts` (deterministic title matching, subtitle dedupe, skip-interval validation, proxy-only source normalization)
  - `frontend/src/services/integrations/anyfilm/anifam.ts` (AniList → AniFam lookup via existing `getDetails("anime", id)` with bounded in-memory cache; strictly filters to verified primary `anifam_anifam` HLS source only)
  - `frontend/src/services/integrations/anyfilm/index.ts`
  - `frontend/src/components/player/AnyFilmHlsPlayer.tsx`
  - `frontend/src/components/player/AnyFilmHlsPlayer.css`
- **Existing files modified (minimal):**
  - `frontend/src/pages/AnimeWatchPage.tsx` — added strictly feature-flagged `anifam` branch (`VITE_ENABLE_ANIFAM === "true"`), isolated `AbortController` resolution, `handleAnyFilmEvent` progress saving, and conditional 6th `AniFam` provider button. Existing 5 iframe providers remain unchanged.
  - `frontend/src/pages/AnimeWatchPage.css` — added `flex-wrap: wrap` to `.anime-watch-page__provider-switch` plus styles for `.anime-watch-page__anifam-state` and `.anime-watch-page__anifam-actions`.
  - `frontend/package.json` & `frontend/package-lock.json` — added `hls.js@1.7.5`.
- **Untouched existing files:** `animePlayerManager.ts`, `animeTypes.ts`, `AnimeVideoPlayer.tsx`, `VideoPlayer.tsx`, `VideoPlayer.css`, `playerManager.ts`, all 10 existing providers, `api.ts`, `detailsApi.ts`, `backend/*` (incl. `meowtv.py`, `server.py`, `catalog.py`, `db.py`).
- **Not implemented in Phase 5 (by design):** Backup AniFam servers (`HD-1` / `Vidstream-*`), Castle, MovieBox, production flag enablement, Anime section redesign.
- **Next step:** Stop and await review/approval before Phase 6 live browser E2E playback verification.
