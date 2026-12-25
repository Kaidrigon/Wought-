# Wought+ — Isolated AnyFilm Provider Integration Architecture (Phase 1 Baseline)

> **Current Status (End of Phase 5 — 2026-12-25):** Phases 2 (infrastructure), 3 (AniFam backend), 4 (SSRF-hardened opaque HLS/segment/subtitle/key proxy), 4.5 (live primary-server proxy verification), and 5 (isolated frontend adapter + `AnyFilmHlsPlayer.tsx` + feature-flagged `AnimeWatchPage.tsx` branch) are **COMPLETE**. All backend (`ANYFILM_*`) and frontend (`VITE_ENABLE_ANIFAM`) feature flags default to `false`. **Phase 6 (live browser E2E playback & mobile check) has NOT started** — awaiting review & approval.
>
> **Frontend Layer (Phase 5):**
> - `frontend/src/services/integrations/anyfilm/` (`types.ts`, `config.ts`, `api.ts`, `providerAdapter.ts`, `anifam.ts`, `index.ts`)
> - `frontend/src/components/player/AnyFilmHlsPlayer.tsx` & `AnyFilmHlsPlayer.css` (`hls.js@1.7.5` + native HLS fallback, subtitles, multi-audio, quality selector, skip intro/outro, fullscreen + mobile/CSS fallback, reduced motion)
> - Minimal opt-in branch in `frontend/src/pages/AnimeWatchPage.tsx` (`VITE_ENABLE_ANIFAM=true`, optional local-dev `VITE_ANYFILM_API_BASE_URL`). Exposes only the live-verified primary AniFam HLS server (`anifam_anifam`). Existing 5 anime iframe providers, `animePlayerManager.ts`, `animeTypes.ts`, `AnimeVideoPlayer.tsx`, and cinema playback remain untouched.
>
> **Proxy Endpoint Contracts (Opaque Refs — NO `?url=` param):**
> - `GET /integrations/anyfilm/proxy/hls/{ref}` → `application/vnd.apple.mpegurl` (`Cache-Control: no-store`)
> - `GET /integrations/anyfilm/proxy/segment/{ref}` → streamed bytes preserving `200`/`206`/`416`, `Content-Length`, `Content-Range`, `Accept-Ranges`; normalizes MIME to `video/mp2t` ONLY when zero-offset bytes verify `0x47` at 188-byte MPEG-TS packet boundaries.
> - `GET /integrations/anyfilm/proxy/subtitle/{ref}` → `text/vtt; charset=utf-8` (rejects binary / non-`WEBVTT`).
> - `GET /integrations/anyfilm/proxy/key/{ref}` → `application/octet-stream` (`<= 64 KiB`).
> - When `GET /integrations/anyfilm/providers/{id}/streams` resolves proxy-required sources, it replaces `stream_url` & subtitle URLs with opaque 192-bit random tokens (`ttl=7200s`, LRU max `4096`) and clears public `required_headers`.
>
> **Security Update (Phase 3):** `sanitize_public_headers()` in `backend/integrations/anyfilm/schemas.py` now uses a strict **allowlist** (`referer`, `origin`, `user-agent`). Full upstream playback headers (including any cookies/tokens) are preserved strictly server-side inside `InternalStreamSource` (cached per `source_id` in `AniFamAdapter`) for Phase 4's server-side proxy.

---

## 1. Critical Discoveries From Real Repository Inspection

Inspecting `/Users/apple/Desktop/wought+` uncovered **4 critical facts** that differ from generic assumptions:

1. **`backend/integrations/` and `backend/routers/integrations.py` already exist (untracked WIP):**
   - `git status --short` shows existing uncommitted changes:
     - `M backend/server.py`
     - `M frontend/src/services/player/playerManager.ts`
     - `M frontend/src/services/player/types.ts`
     - `?? backend/integrations/` (`__init__.py`, `meowtv.py`)
     - `?? backend/routers/integrations.py`
     - `?? frontend/src/services/integrations/` (`catalogRegistry.ts`, `catalogMatcher.ts`, `catalogService.ts`, `types.ts`, `sources/tmdbSource.ts`, `sources/anilistSource.ts`, etc.)
     - `?? frontend/src/services/player/providerHealth.ts`
     - `?? frontend/src/services/player/providerResolver.ts`
   - `backend/integrations/meowtv.py` is **already Castle's catalog API** (`api.hlowb.com`, `CASTLE_SUFFIX`, `com.external.castle`, AES-128-CBC via `cryptography`). It implements `health`, `home`, `search`, `details` (no `getVideo2` yet).
   - **Action:** Keep `meowtv.py` and `/integrations/meowtv/*` **100% untouched** during AniFam Phases 2–6. Evaluate deduplication/reuse with Castle only in Phase 7.

2. **NO HLS or generic video proxy exists anywhere in Wought+ backend:**
   - Only image proxies exist in [catalog.py](file:///Users/apple/Desktop/wought+/backend/routers/catalog.py#L35-L163): `/proxy-image` (TMDB/weserv) and `/proxy-anime-image` (AniList HTTPS-strict).
   - **Action:** Do NOT overload `/proxy-image` or `/proxy-anime-image`. Build a dedicated, SSRF-hardened HLS/media proxy module inside `backend/integrations/proxy.py` mounted under `/integrations/anyfilm/proxy/*` (only activated when `integrations_enabled` is true).

3. **Both existing frontend players are `<iframe>` embed players — NOT `<video>` / `hls.js` players:**
   - [VideoPlayer.tsx](file:///Users/apple/Desktop/wought+/frontend/src/components/player/VideoPlayer.tsx) (Movies/TV) and [AnimeVideoPlayer.tsx](file:///Users/apple/Desktop/wought+/frontend/src/components/player/AnimeVideoPlayer.tsx) (Anime) render `<iframe src={url} />` and listen to `window.postMessage`.
   - `hls.js` is **not** currently in [frontend/package.json](file:///Users/apple/Desktop/wought+/frontend/package.json).
   - Wought+ has **two separate player registries**:
     - Movies/TV: `playerManager.ts` (`cinemaos`, `framextv`, `vidsrc`, `vidfast`, `vidnest`, `vidly`) + `providerHealth.ts` + `providerResolver.ts`.
     - Anime: `animePlayerManager.ts` (`megaplay`, `framextv` [`aframextv.ts`], `vidnest-anime`, `vidnest-animepahe`, `vidly-anime`) — notice `megaplay.ts` already exists!
   - **Action:** Do **NOT** modify `VideoPlayer.tsx`, `AnimeVideoPlayer.tsx`, `playerManager.ts`, or `animePlayerManager.ts` event/iframe behavior. In Phase 5, add an isolated `AnyFilmHlsPlayer.tsx` (`hls.js` + native `<video>` + `<track>` WebVTT + skip-outro button + fullscreen matching `VideoPlayer.css`) rendered **only** when the user explicitly selects an AnyFilm HLS source on `AnimeWatchPage.tsx`.

4. **All required Python dependencies are already installed:**
   - [backend/requirements.txt](file:///Users/apple/Desktop/wought+/backend/requirements.txt) already has `fastapi==0.136.1`, `httpx==0.28.1`, `pydantic==2.13.4`, `pydantic-settings==2.14.1`, `cryptography==48.0.1`, `motor==3.7.1`, `python-dotenv==1.2.2`.
   - **Zero new Python dependencies needed** (not even for Castle AES in Phase 7!).
   - Frontend will need **one** small dependency in Phase 5 (`hls.js`) — wait for explicit approval before installing!

---

## 2. Baseline Inventory — Files That MUST Remain Untouched

### Backend (Untouched)
- `backend/db.py` *(also note: avoid touching existing MongoDB config; do not log credentials)*
- `backend/auth.py`
- `backend/schemas.py`
- `backend/utils.py`
- `backend/roast_service.py`
- `backend/routers/accounts.py`
- `backend/routers/catalog.py` *(incl. `/proxy-image`, `/proxy-anime-image`, `/search`, `/search/anime`, `/discover/*`, `/trending`)*
- `backend/routers/common.py`
- `backend/routers/details.py`
- `backend/routers/people.py`
- `backend/routers/recommendations.py`
- `backend/routers/roasts.py`
- `backend/integrations/meowtv.py` *(existing WIP Castle catalog integration)*
- `backend/requirements.txt` *(no new deps)*

### Frontend (Untouched)
- `frontend/src/components/player/VideoPlayer.tsx` & `VideoPlayer.css`
- `frontend/src/components/player/AnimeVideoPlayer.tsx`
- `frontend/src/services/player/playerManager.ts`
- `frontend/src/services/player/animePlayerManager.ts`
- `frontend/src/services/player/types.ts`
- `frontend/src/services/player/animeTypes.ts`
- `frontend/src/services/player/providerHealth.ts`
- `frontend/src/services/player/providerResolver.ts`
- `frontend/src/services/player/providers/*` *(all 10 existing providers: `cinemaos`, `framextv`, `vidsrc`, `vidfast`, `vidnest`, `vidly`, `megaplay`, `aframextv`, `vidnestAnime`, `vidlyAnime`)*
- `frontend/src/services/api/api.ts`, `detailsApi.ts`, `hero.ts`
- `frontend/src/services/integrations/*` *(existing catalog matcher/registry/TMDB/AniList sources)*
- `frontend/src/pages/WatchPage.tsx`, `DetailPage.tsx`, `SearchPage.tsx`, `MoviesPage.tsx`, `TVShowsPage.tsx`, `AnimePage.tsx`, etc.

---

## 3. Proposed Isolated Architecture (Adapted to Real Wought+ Layout)

Note: `backend/server.py` already mounts `integrations.router` with prefix `/integrations` (serving `/integrations/meowtv/*`). To keep `meowtv.py` untouched AND cleanly isolate the AnyFilm provider ecosystem, mount our new router at **`/integrations/anyfilm/*`** via a **new** router file `backend/routers/anyfilm_integrations.py` (with **try/except** registration in `server.py` so a failure here can never crash Wought+ startup!).

### New Backend Files (Phases 2–4)
```text
backend/
  integrations/
    anyfilm/
      __init__.py                  # Package exports only (zero network calls on import)
      config.py                    # Pydantic BaseSettings feature flags + timeouts + domain allowlists
      exceptions.py                # Typed errors (ProviderDisabledError, UnsupportedOperationError, UpstreamError, ProxyBlockedError)
      schemas.py                   # Normalized Pydantic models (ProviderInfo, MediaItem, StreamSource, SubtitleTrack, SkipTimestamps, SourceSelectionResult)
      health.py                    # Lightweight TTL health tracker + cooldown (mirrors Wought+ providerHealth.ts concept)
      registry.py                  # Explicit provider registry (lazy init, disabled providers skipped)
      selector.py                  # Smart source selector (language, quality, type, health, header validity, bounded fallback)
      proxy.py                     # SSRF-hardened HLS/segment/subtitle proxy (allowlist, redirect check, MPEG-TS magic-byte MIME normalization, query inheritance)
      adapters/
        __init__.py
        base.py                    # Abstract BaseProviderAdapter with Capability flags + default UnsupportedOperationError
      anifam/
        __init__.py
        config.py                  # AniFam base URL, headers, CDN host allowlist, timeouts
        models.py                  # AniFam-specific upstream Pydantic/dataclass shapes
        client.py                  # Async httpx client (lazy shared client, strict timeouts, no startup calls)
        parser.py                  # Normalizes AniFam JSON -> integration schemas (multi-server, multi-track subs, skip intro/outro)
        resolver.py                # Resolves direct HLS + /resolve server_id sources; preserves every server independently
        service.py                 # AniFamAdapter implementing BaseProviderAdapter
      castle/
        __init__.py                # Empty placeholder (Phase 7 only — do NOT implement)
      moviebox/
        __init__.py                # Empty placeholder (hold per Phase 0 FAIL)
  routers/
    anyfilm_integrations.py        # FastAPI APIRouter(prefix="/integrations/anyfilm", tags=["AnyFilm Integrations"])
  tests/
    anyfilm/
      __init__.py
      test_registry.py             # Registration, enable/disable, lazy init, failure isolation
      test_selector.py             # Smart selection, language preservation, bounded fallback
      test_anifam.py               # Mocked httpx tests for search, detail, episodes, play, resolve, subs, skip
      test_proxy.py                # SSRF blocking, redirect validation, MIME magic-byte normalization, playlist rewrite, Range forwarding
```

### New Frontend Files (Phase 5 — Disabled by Default via Flag)
```text
frontend/
  src/
    services/
      integrations/
        anyfilm/
          types.ts                 # TypeScript mirrors of backend schemas.py
          api.ts                   # Typed wrapper over apiFetch("/integrations/anyfilm/...")
          anifam.ts                # AniFam helper (title match -> episode -> sources)
          providerAdapter.ts       # Translates normalized backend response -> playback descriptor + subtitle/skip metadata
    components/
      player/
        AnyFilmHlsPlayer.tsx       # Isolated <video> + hls.js player (native VTT tracks, audio selector, skip-outro, same fullscreen UX, emits AnimePlayerEvent)
```

---

## 4. Exact Existing Files Needing Minimal Changes (Strictly Necessary Only)

| File | Phase | Exact Change | Why Unavoidable |
|---|---|---|---|
| `backend/server.py` | Phase 2/3 | ~6 lines: `try: from routers import anyfilm_integrations; app.include_router(anyfilm_integrations.router) except Exception: logger.exception(...)` | Mounts `/integrations/anyfilm/*` with failure isolation so errors cannot crash Wought+ startup |
| `frontend/package.json` *(+ lockfile)* | Phase 5 | Add `hls.js` | Wought+ currently has zero HLS playback library; browsers (Chrome/Firefox) cannot play `.m3u8` in `<video>` natively |
| `frontend/src/pages/AnimeWatchPage.tsx` | Phase 5 | Minimal feature-flagged branch (`VITE_ANYFILM_ANIFAM_ENABLED === "true"`) adding optional `"anifam"` source toggle rendering `<AnyFilmHlsPlayer />` alongside untouched `<AnimeVideoPlayer />` | Connects AniFam to the existing anime watch page without changing default providers, progress saving, or existing iframe player |

> **Zero edits** to `backend/routers/integrations.py`, `backend/integrations/meowtv.py`, `catalog.py`, `playerManager.ts`, `animePlayerManager.ts`, `VideoPlayer.tsx`, `AnimeVideoPlayer.tsx`, or any of the 10 existing provider files!

---

## 5. Proxy & Security Design (`/integrations/anyfilm/proxy/*`)

Because Wought+ has **no existing HLS proxy**, `backend/integrations/anyfilm/proxy.py` will expose **strictly bounded** endpoints:

- `GET /integrations/anyfilm/proxy/hls?url=...&source=<provider_id>`
- `GET /integrations/anyfilm/proxy/segment?url=...&source=<provider_id>`
- `GET /integrations/anyfilm/proxy/subtitle?url=...&source=<provider_id>`

### Security Controls
1. **Domain Allowlist per Provider** (configured in `config.py`, NOT arbitrary URLs!):
   - `anifam`: `hls.dramahot.top`, `hls1.drama1.cfd`, `ncdn.imgnex.top`, `hc6kp.mysubsplay.com` (and configurable `ANIFAM_ALLOWED_HOSTS` env override for CDN host rotation).
2. **Scheme & Host Validation:** HTTPS only (optionally HTTP if explicitly allowlisted), reject credentials in URL (`user:pass@host`), resolve DNS & reject loopback/private/link-local/reserved/multicast IPs (`ipaddress` stdlib check).
3. **Manual Redirect Handling:** `follow_redirects=False`; handle up to 3 redirects manually, re-running scheme + allowlist + IP validation on **every** hop!
4. **Header Injection (Server-Side Only):** Resolve headers from server-side provider rules / signed short-lived source tokens — **never** accept arbitrary client-supplied `Cookie`/`Authorization` headers to reflect upstream.
5. **No Secret Leakage:** Strip sensitive query params (`token`, `sig`, `key`, `auth`) in logs; never expose internal cookies/tokens in public JSON responses.
6. **Timeouts & Size Caps:** Connect 8s, read 15s; manifest max 2 MB, subtitle max 5 MB, streaming chunked passthrough for segments with `Range` / `206` support.
7. **Precision MIME Normalization (ONLY on MPEG-TS segments):**
   - On `/proxy/segment`: inspect the first 188-byte / sync chunk. **ONLY** rewrite `Content-Type` to `video/MP2T` when upstream returns a wrong MIME (`image/*`, `text/*`, `application/octet-stream`, or blank) **AND** the payload begins with MPEG-TS sync byte `0x47` (verified in Phase 0 for both `hls1.drama1.cfd` `image/jpeg` and `ncdn.imgnex.top` `text/vnd.trolltech.linguist`).
   - Never rewrite actual images, VTT subtitles, or `.m3u8` playlists!
8. **Playlist Rewriting:**
   - Handles master playlists (`#EXT-X-STREAM-INF`), media/variant playlists, `#EXT-X-MEDIA` audio/subtitle `URI="..."` attributes, `#EXT-X-KEY` / `#EXT-X-MAP` `URI="..."`, relative & absolute URLs, and **parent query-string inheritance** when relative URIs omit `?`.

---

## 6. Feature Flags (All Default `false` Until Phase 6 Verification)

Backend env vars (via `pydantic-settings` in `backend/integrations/anyfilm/config.py`):
- `ANYFILM_INTEGRATIONS_ENABLED=false` (master switch)
- `ANYFILM_ANIFAM_ENABLED=false`
- `ANYFILM_CASTLE_ENABLED=false`
- `ANYFILM_MOVIEBOX_ENABLED=false`
- `ANYFILM_AUTO_FALLBACK=true`
- `ANYFILM_ANIFAM_ALLOWED_HOSTS` (optional comma-separated extension)

Frontend env vars:
- `VITE_ANYFILM_INTEGRATIONS_ENABLED=false`
- `VITE_ANYFILM_ANIFAM_ENABLED=false`

Disabled providers perform **zero upstream calls**, are excluded from `/integrations/anyfilm/providers`, and return HTTP `503` (`provider_disabled`) if called directly.

---

## 7. Regression & Automated Testing Strategy

1. **Backend Isolated Unit/Integration Tests (`pytest` + mocked `httpx.MockTransport`):**
   - Registry: registration, lazy init, master/provider flags, disabled provider zero-traffic guarantee, router failure isolation.
   - AniFam: `search`, `details`, `episodes`, `play` (sub & dub), `resolve` (all servers preserved independently), multi-track subtitle merge, audio metadata, skip-outro timestamps, timeout/5xx/malformed-JSON handling.
   - Smart Selector: prefers healthy/preferred track without silently changing audio/subtitle language; bounded single-pass fallback; rejects expired/invalid URLs; stops immediately on 401/403 access-control errors.
   - Proxy Security: blocks `127.0.0.1`, `10.0.0.0/8`, `169.254.169.254`, `localhost`, `file://`, non-allowlisted domains, and malicious `302` redirect to internal/disallowed host; verifies `0x47` MIME rewrite (and non-rewrite for real JPEG/VTT/M3U8); verifies master/variant/audio-URI rewriting and `Range`/`206` forwarding.
2. **Backend Existing Routes Smoke Regression:**
   - Verify `/`, `/integrations/meowtv/health`, `/proxy-image`, `/proxy-anime-image`, `/search`, `/search/anime` remain registered and unchanged (FastAPI `TestClient` route table snapshot + smoke checks).
3. **Frontend Tests & Build:**
   - `npm run build` (`tsc -b && vite build`) and `npm run lint`.
   - Unit checks for `providerAdapter.ts` normalization, source selection, subtitle/audio mapping, and fallback.
   - Manual regression checklist: `CinemaOS`, `FrameXTV`, `VidSrc`, `VidFast` (Movie/TV `WatchPage`), `MegaPlay`/`FrameXTV`/`VidNest`/`Vidly` (`AnimeWatchPage`), player `postMessage` events, custom fullscreen (native + iOS fallback + hide timer).
4. **Live Smoke Tests (Separate from CI/regression):**
   - Opt-in script validating AniFam + Render egress (`https://wought.onrender.com`) before flipping `ANYFILM_ANIFAM_ENABLED=true`.
