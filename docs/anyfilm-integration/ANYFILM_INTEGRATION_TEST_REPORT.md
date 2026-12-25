# AnyFilm Integration Test Report

## Phase 1 — Baseline State (2026-12-25)
- **Implementation tests executed:** None yet (Phase 1 prohibits writing implementation code).
- **Prior Phase 0 live validation results (carried forward for reference):**
  - **AniFam:** `PASS` (API `200`, multi-audio `#EXTM3U`, `403`→`206` segment w/ `Referer`, `0x47` MPEG-TS bytes disguised as `image/jpeg` on primary and `text/vnd.trolltech.linguist` on `HD-1`, `.vtt` subtitles `200`/`CORS: *`).
  - **Castle:** `PASS` (3/4 hosts `200`, AES-128-CBC works, full 148m movie & 43m TV, `206` segments w/ `CORS: *` disguised as `image/jpeg`, manifest & `.vtt` lack CORS).
  - **MovieBox:** `FAIL` (both web and mobile APIs return 23s placeholder clip on all 5 tested titles).

## Planned Test Suites (To Be Executed in Phases 2–6)
- [x] Phase 2: Registry, feature flags, lazy init, duplicate rejection, failure isolation, schema header stripping, selector determinism/bounded fallback, router error codes, existing-route regression (`22/22 PASS` in `0.180s`)
- [x] Phase 3: AniFam mocked client/parser/resolver/service + strict header isolation + smart source selector (`32/32 PASS` total incl. Phase 2 & regression)
- [x] Phase 4: Proxy SSRF blocking, redirect hop validation, DNS rebinding peer-IP check, precision `0x47` MIME normalization, HLS playlist rewrite, `Range`/`206`, WebVTT validation, feature-disabled zero-traffic (`43/43 PASS` total)
- [x] Phase 5: Frontend `anyfilm` adapter layer, `AnyFilmHlsPlayer.tsx`, `hls.js@1.7.5`, feature-flagged `AnimeWatchPage.tsx` branch (`tsc -b && vite build` PASS; ESLint clean on all new files)
- [ ] Phase 6: End-to-end live browser playback (desktop + mobile) + existing provider/player/fullscreen regression checks

## Phase 2 Execution Record (2026-12-25)
- **Command:** `cd /Users/apple/Desktop/wought+/backend && /Users/apple/Desktop/wought+/.venv/bin/python -m unittest discover -s tests/anyfilm -v`
- **Result:** `Ran 22 tests in 0.180s — OK`
- **Note:** Python built-in `unittest` + FastAPI `TestClient` used because `pytest` is not installed (avoiding unnecessary dependencies).
- **Suites covered:**
  - `test_registry.py` (7 tests): defaults all `False`, duplicate `provider_id` rejected, disabled providers never initialized, lazy init & `close_all`, health failure trapped without crashing, `UnsupportedOperationError`, sensitive headers stripped from `StreamSource.required_headers`.
  - `test_selector.py` (5 tests): deterministic tie-break without health data, invalid/expired URL filtering, no silent language swap, cooldown ranking penalty, bounded fallback + immediate stop on access errors (`401`/`403`).
  - `test_router.py` (3 tests): `/status` & `/providers` when disabled, `503` disabled / `404` unknown, `501` unsupported operation.
  - `test_regression.py` (7 tests): route registration snapshot & smoke checks for `/`, `/integrations/meowtv/health` (mocked), `/proxy-image` (mocked), `/proxy-anime-image` (non-AniList rejected `400`), `/search` (mocked), `/search/anime` (mocked), `/integrations/anyfilm/status` defaults disabled.
- **Not yet tested (out of Phase 2 scope):** Live upstream calls to AniFam/Castle/MovieBox/MeowTV, live TMDB/AniList HTTP calls, frontend build/player/fullscreen.

## Phase 3 Execution Record (2026-12-25)
- **Command:** `cd /Users/apple/Desktop/wought+/backend && /Users/apple/Desktop/wought+/.venv/bin/python -m unittest discover -s tests/anyfilm -v`
- **Result:** `Ran 32 tests in 0.259s — OK`
- **New AniFam mocked-transport tests (`test_anifam.py`, 10 test methods covering 20 scenarios):**
  - Lazy init & health check (`GET /api/v1/app/genres`)
  - Search, details (incl. 404 → `None`), episodes (sub/dub/filler mapping)
  - Multi-server stream extraction (primary HLS + resolved `HD-1` + preserved `Vidstream-2` iframe fallback)
  - Multi-audio track metadata & subtitle merge across alternate track (without silently changing requested stream language)
  - Skip intro/outro timestamps & rejection of invalid `end <= start`
  - Strict header isolation (`InternalStreamSource` preserves `Authorization`/`Cookie`/`X-Custom-Token` server-side; public `StreamSource` strips them to strict allowlist)
  - HTTP `403` (`UpstreamAccessError`, stops `/resolve` fan-out immediately), `404`, `500`, `ReadTimeout` (`UpstreamTimeoutError`), malformed JSON, unexpected JSON shape
  - Disallowed redirect blocking & oversized response-body cap
  - Missing optional fields & disabled-provider zero-traffic guarantee
  - Router default lazy registration while disabled (`enabled: false`, `registered_count: 1`, `enabled_count: 0`)
- **Regression suite re-run:** All 22 Phase 2 tests (`test_registry.py`, `test_selector.py`, `test_router.py`, `test_regression.py`) passed unchanged.
- **Limitations:** No live AniFam requests executed in Phase 3; no HLS proxy or browser playback yet (Phase 4 & 5).

## Phase 4 Execution Record (2026-12-25)
- **Command:** `cd /Users/apple/Desktop/wought+/backend && /Users/apple/Desktop/wought+/.venv/bin/python -m unittest discover -s tests/anyfilm -v`
- **Result:** `Ran 43 tests in 0.397s — OK`
- **New proxy tests (`test_proxy.py`, 11 test methods):**
  - SSRF validation: rejects `http://`, `file://`, port `8443`, embedded credentials, unapproved hosts, IPv4/IPv6/decimal IP literals, `localhost`, CRLF, and DNS resolutions to loopback/private/link-local/metadata/CGNAT/IPv4-mapped IPv6/multicast/unspecified IPs.
  - MPEG-TS sync-byte MIME normalization: `0x47` verified at 188-byte packet boundaries rewrites `image/jpeg` and `text/vnd.trolltech.linguist` → `video/mp2t`; non-zero Range offsets, real JPEG bytes, and single stray `0x47` bytes are NOT rewritten.
  - WebVTT validation: accepts valid UTF-8 `WEBVTT`; rejects null-byte binary, HTML, and invalid UTF-8.
  - Master + media playlist rewriting via FastAPI routes: zero raw upstream URLs exposed; rewrites variants, `#EXT-X-MEDIA` audio/subtitle URIs, `#EXT-X-KEY`, `#EXT-X-MAP`, and segments to opaque tokens.
  - Segment streaming + `Range`/`206` + header isolation: preserves `206`, `Content-Range`, `Accept-Ranges`, `video/mp2t`; forwards server-side `InternalStreamSource` headers while dropping client-supplied `X-Evil-Header`/`Cookie`.
  - Rejects playlists referencing disallowed hosts, cross-host `302` redirects, DNS-rebinding peer-IP mismatches (`127.0.0.1`), and invalid/expired playback references.
  - Upstream `403`/`404`/`500`, `ReadTimeout`, and oversized playlists (`> 4096` bytes test cap).
  - Feature-disabled zero-upstream-traffic guarantee (both master switch and `anifam_enabled` flag).
  - `/streams` response rewrite hides raw URLs & clears public `required_headers`.
- **Regression suite re-run:** All 32 Phase 2 + Phase 3 tests passed unchanged.
- **Limitations:** No live proxy requests against AniFam CDNs or Render egress tested yet; browser `hls.js` playback pending Phase 5/6.

## Phase 4.5 Execution Record (2026-12-25)
- See [ANYFILM_PHASE4_5_LIVE_TEST_REPORT.md](./ANYFILM_PHASE4_5_LIVE_TEST_REPORT.md).
- Primary `anifam_anifam` passed live end-to-end through the real proxy pipeline; backup servers blocked fail-closed (`403 proxy_blocked`). Regression suite: `Ran 43 tests in 0.407s — OK`.

## Phase 5 Execution Record (2026-12-25)
- **Automated checks executed:**
  - `cd frontend && npm install --save hls.js@1.7.5` → added `hls.js@1.7.5` cleanly (no unrelated upgrades).
  - `cd frontend && npx eslint src/services/integrations/anyfilm src/components/player/AnyFilmHlsPlayer.tsx` → `0` errors, `0` warnings.
  - `cd frontend && npx eslint src/pages/AnimeWatchPage.tsx` → `0` new errors/warnings (1 pre-existing `set-state-in-effect` error at line 553 and 1 pre-existing `exhaustive-deps` warning at line 428, left untouched).
  - `cd frontend && npm run build` (`tsc -b && vite build`) → `✓ built in 1.75s` (exit code `0`).
- **Not yet verified in a real browser (Phase 6 pending):** Interactive `hls.js` A/V playback, subtitle rendering, audio/quality switching, seeking, switching between AniFam and iframe providers in a live browser session, and touch/mobile portrait & landscape playback against a locally running `uvicorn` backend with `ANYFILM_INTEGRATIONS_ENABLED=true ANYFILM_ANIFAM_ENABLED=true`.
