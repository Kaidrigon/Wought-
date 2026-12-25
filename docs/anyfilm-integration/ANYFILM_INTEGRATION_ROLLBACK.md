# AnyFilm Integration Rollback Plan

## Current State (End of Phase 5 — 2026-12-25)
- **Active impact:** None — backend `ANYFILM_*` flags and frontend `VITE_ENABLE_ANIFAM` all default to `false`. The `AniFam` button is hidden and zero AnyFilm requests occur unless `VITE_ENABLE_ANIFAM=true` is explicitly set in local env.
- **To disable immediately (no code change):**
  - Frontend: unset `VITE_ENABLE_ANIFAM` (or set `VITE_ENABLE_ANIFAM=false`) and restart/redeploy.
  - Backend: set `ANYFILM_ANIFAM_ENABLED=false` (or `ANYFILM_INTEGRATIONS_ENABLED=false`).
- **To revert Phase 5 only (keeping backend Phases 2–4):**
  1. Remove the `anifam` imports/state/branch/button from `frontend/src/pages/AnimeWatchPage.tsx` and the `.anime-watch-page__anifam-*` rules + `flex-wrap: wrap` from `frontend/src/pages/AnimeWatchPage.css`.
  2. Delete `frontend/src/services/integrations/anyfilm/`, `frontend/src/components/player/AnyFilmHlsPlayer.tsx`, and `frontend/src/components/player/AnyFilmHlsPlayer.css`.
  3. Run `npm uninstall hls.js` inside `frontend/`.

## Prior Phase 4 Baseline
- **Active impact:** None — all `ANYFILM_*` feature flags default to `false`. Disabled proxy routes return `503` with zero DNS lookups and zero upstream calls.
- **To disable immediately (no code change):** Set `ANYFILM_ANIFAM_ENABLED=false` (or `ANYFILM_INTEGRATIONS_ENABLED=false`).
- **To revert Phase 4 only (keeping Phases 2 + 3):**
  1. Remove `/proxy/*` routes, `proxy_service` param, and `rewrite_streams_response()` call from `backend/routers/anyfilm_integrations.py`.
  2. Delete `backend/integrations/anyfilm/proxy.py` and `backend/tests/anyfilm/test_proxy.py`.
  3. Remove `AnyFilmProxyService`/`PlaybackRefStore` exports from `backend/integrations/anyfilm/__init__.py` and proxy config fields from `backend/integrations/anyfilm/config.py`.
- **To revert Phases 2 + 3 + 4 completely (preserving pre-existing MeowTV/frontend WIP):**
  1. Remove only the `logger` line and `try/except` `anyfilm_integrations` block in `backend/server.py` (do **NOT** run `git checkout -- backend/server.py`!).
  2. Delete `backend/integrations/anyfilm/`, `backend/routers/anyfilm_integrations.py`, `backend/tests/anyfilm/`, and optionally `docs/anyfilm-integration/`.

## Prior Phase 3 Baseline
- **Active impact:** None — `ANYFILM_INTEGRATIONS_ENABLED` and `ANYFILM_ANIFAM_ENABLED` default to `false`. `anifam` is registered lazily only and performs zero upstream traffic.
- **To disable immediately (no code change):** Set `ANYFILM_ANIFAM_ENABLED=false` (or `ANYFILM_INTEGRATIONS_ENABLED=false`).
- **To revert Phase 3 only (keeping Phase 2 infrastructure):**
  1. Remove the `anifam` import and default registration block from `backend/routers/anyfilm_integrations.py`.
  2. Replace `backend/integrations/anyfilm/anifam/` contents with an empty `__init__.py`.
  3. Delete `backend/tests/anyfilm/test_anifam.py`.
- **To revert Phases 2 + 3 completely (preserving pre-existing MeowTV/frontend WIP):**
  1. Remove only the `logger` line and `try/except` `anyfilm_integrations` block in `backend/server.py` (do **NOT** run `git checkout -- backend/server.py`!).
  2. Delete `backend/integrations/anyfilm/`, `backend/routers/anyfilm_integrations.py`, `backend/tests/anyfilm/`, and optionally `docs/anyfilm-integration/`.

## Prior Phase 2 Baseline
- **Active impact:** None — all feature flags (`ANYFILM_INTEGRATIONS_ENABLED`, `ANYFILM_ANIFAM_ENABLED`, `ANYFILM_CASTLE_ENABLED`, `ANYFILM_MOVIEBOX_ENABLED`, `ANYFILM_AUTO_FALLBACK`) default to `false`, and no providers are registered yet.
- **To revert Phase 2 cleanly without touching existing WIP (`meowtv.py`, `routers/integrations.py`, frontend files):**
  1. Remove the `logger` line and the `try/except` `anyfilm_integrations` block added to `backend/server.py`.
  2. Delete:
     - `backend/integrations/anyfilm/`
     - `backend/routers/anyfilm_integrations.py`
     - `backend/tests/anyfilm/`
     - `docs/anyfilm-integration/` (optional)
  3. Do **NOT** run `git checkout -- backend/server.py` because `server.py` already had pre-existing uncommitted WIP (`integrations.router` for MeowTV) before Phase 2! Revert only the Phase 2 lines manually.

## Planned Rollback Mechanisms (For Phases 2–6)
1. **Instant Runtime Disable (No Redeploy Needed):**
   - Set `ANYFILM_INTEGRATIONS_ENABLED=false` (or `ANYFILM_ANIFAM_ENABLED=false`) on Render env vars.
   - Set `VITE_ANYFILM_INTEGRATIONS_ENABLED=false` (or `VITE_ANYFILM_ANIFAM_ENABLED=false`) on Vercel env vars.
   - Disabled providers perform zero upstream calls and disappear from `/integrations/anyfilm/providers`.
2. **Clean Code Removal (Full Revert):**
   - Remove the single `try/except` router include block in `backend/server.py`.
   - Delete `backend/integrations/anyfilm/`, `backend/routers/anyfilm_integrations.py`, and `backend/tests/anyfilm/`.
   - Remove the feature-flagged branch in `frontend/src/pages/AnimeWatchPage.tsx`.
   - Delete `frontend/src/services/integrations/anyfilm/` and `frontend/src/components/player/AnyFilmHlsPlayer.tsx`.
   - Optionally remove `hls.js` from `frontend/package.json`.
   - Note: `backend/integrations/meowtv.py`, `backend/routers/integrations.py`, all 10 existing providers, both existing players, and all existing backend routers remain untouched throughout and are unaffected by rollback.
