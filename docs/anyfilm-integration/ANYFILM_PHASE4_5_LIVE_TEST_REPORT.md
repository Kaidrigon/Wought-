# AnyFilm Phase 4.5 — Live End-to-End Integration Verification Report

**Date:** `2026-12-25T09:43:40Z`  
**Scope:** Live verification of a real AniFam anime episode traveling through Wought+'s real `AniFamAdapter` + `AnyFilmProxyService` + FastAPI router (`/integrations/anyfilm/*`).  
**Constraints respected:** Zero Wought+ or AnyFilm source modifications; zero frontend changes; zero feature flags enabled persistently (ephemeral in-memory `AnyFilmSettings(_env_file=None, integrations_enabled=True, anifam_enabled=True)` only); SSRF protections and hostname allowlist strictly intact; zero sensitive headers, cookies, tokens, or upstream URL paths/queries recorded.

---

## 1. Test Target

- **Anime:** *Solo Leveling* (AniFam `external_id`: `2824`, 12 episodes)
- **Episode:** Episode 1 — `"I'm used to it"` (`external_id`: `36147`, available languages: `["sub", "dub"]`)
- **Requested language:** `sub`
- **Configured media host allowlist (unchanged):**
  - `hc6kp.mysubsplay.com`
  - `hls.dramahot.top`
  - `hls1.drama1.cfd`
  - `ncdn.imgnex.top`
- **Execution harness:** `httpx.AsyncClient(transport=httpx.ASGITransport(app=app))` inside a single `asyncio` event loop (mirrors uvicorn production execution).

---

## 2. API Discovery & Stream Resolution Results

| Step | Route | HTTP | Latency (ms) | Result |
|---|---|---:|---:|---|
| Status | `GET /integrations/anyfilm/status` | `200` | `2.1` | `enabled: true`, `registered_count: 1`, `enabled_count: 1` |
| Health | `GET /integrations/anyfilm/providers/anifam/health` | `200` | `829.7` | `status: "healthy"`, `AniFam reachable (66 genres).` |
| Search | `GET /integrations/anyfilm/providers/anifam/search?q=Solo+Leveling&page=1` | `200` | `408.4` | `4` results; matched `id=2824` (`"Solo Leveling"`) |
| Details | `GET /integrations/anyfilm/providers/anifam/details/2824` | `200` | `1119.6` | Title `"Solo Leveling"`, `total_episodes: 12` |
| Episodes | `GET /integrations/anyfilm/providers/anifam/episodes/2824` | `200` | `409.0` | `12` episodes; Ep 1 `id=36147`, `["sub", "dub"]` |
| Streams | `GET /integrations/anyfilm/providers/anifam/streams?id=2824&episode=1&language=sub` | `200` | `5183.9` | Selected `anifam_anifam`; `4` HLS sources, `10` subtitle tracks, skip outro `1325..1414s` (`intro: null`) |

### Returned Sources (Public Schema Verification)

| `source_id` | `server_name` | `stream_type` | `quality` | `language` | `requires_proxy` | Public `required_headers` | Uses Opaque Proxy Route | Subtitles |
|---|---|---|---|---|---|---|---|---:|
| `anifam_anifam` | `AniFam` | `hls` | `1080p` | `sub` | `true` | `{}` | Yes (`/integrations/anyfilm/proxy/hls/...`) | `5` |
| `anifam_srv_2` | `HD-1` | `hls` | `null` | `sub` | `true` | `{}` | Yes (`/integrations/anyfilm/proxy/hls/...`) | `5` |
| `anifam_srv_3` | `Vidstream-2` | `hls` | `null` | `sub` | `true` | `{}` | Yes (`/integrations/anyfilm/proxy/hls/...`) | `5` |
| `anifam_srv_4` | `Vidstream-1` | `hls` | `null` | `sub` | `true` | `{}` | Yes (`/integrations/anyfilm/proxy/hls/...`) | `5` |

All four sources kept internal playback headers server-side (`required_headers: {}` publicly) and exposed only opaque proxy playback references.

---

## 3. Proxy HLS Playlist & Rewrite Verification

### Hostname Mapping (Read-Only Diagnostic)

| `source_id` | `master_host` | `audio_host` | `variant_host` | `segment_host` |
|---|---|---|---|---|
| `anifam_anifam` (`AniFam`) | `hls.dramahot.top` | `hls.dramahot.top` | `hls.dramahot.top` | `hls1.drama1.cfd` |
| `anifam_srv_2` (`HD-1`) | `ncdn.imgnex.top` | `ncdn.imgnex.top` | `ncdn.imgnex.top` | Blocked inside playlist (unapproved host) |
| `anifam_srv_3` (`Vidstream-2`) | `ncdn.imgnex.top` | `ncdn.imgnex.top` | `ncdn.imgnex.top` | Blocked inside playlist (unapproved host) |
| `anifam_srv_4` (`Vidstream-1`) | `ncdn.imgnex.top` | `ncdn.imgnex.top` | `ncdn.imgnex.top` | Blocked inside playlist (unapproved host) |

Subtitle hosts observed: `hc6kp.mysubsplay.com`, `hls.dramahot.top` (both in allowlist).

### Playlist Retrieval Results

| Source | Playlist | Proxy HTTP | Latency (ms) | Content-Type | Size (B) | Leaked Upstream URLs | Notes |
|---|---|---:|---:|---|---:|---|---|
| `anifam_anifam` | Master | `200` | `744.8` | `application/vnd.apple.mpegurl` | `919` | `[]` | Contains `TYPE=AUDIO` and `#EXT-X-STREAM-INF` |
| `anifam_anifam` | Audio | `200` | `951.7` | `application/vnd.apple.mpegurl` | `31062` | `[]` | Rewritten to opaque proxy route |
| `anifam_anifam` | Variant | `200` | `852.1` | `application/vnd.apple.mpegurl` | `30081` | `[]` | Rewritten to opaque proxy route (`356` segments) |
| `anifam_srv_2` (`HD-1`) | Master | `200` | `854.7` | `application/vnd.apple.mpegurl` | `1069` | `[]` | Rewritten to opaque proxy route |
| `anifam_srv_2` (`HD-1`) | Audio | `403` | `374.2` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |
| `anifam_srv_2` (`HD-1`) | Variant | `403` | `614.1` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |
| `anifam_srv_3` (`Vidstream-2`) | Master | `200` | `421.1` | `application/vnd.apple.mpegurl` | `1069` | `[]` | Rewritten to opaque proxy route |
| `anifam_srv_3` (`Vidstream-2`) | Audio | `403` | `398.1` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |
| `anifam_srv_3` (`Vidstream-2`) | Variant | `403` | `409.3` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |
| `anifam_srv_4` (`Vidstream-1`) | Master | `200` | `420.1` | `application/vnd.apple.mpegurl` | `1069` | `[]` | Rewritten to opaque proxy route |
| `anifam_srv_4` (`Vidstream-1`) | Audio | `403` | `398.7` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |
| `anifam_srv_4` (`Vidstream-1`) | Variant | `403` | `408.8` | `application/json` | `85` | `[]` | `proxy_blocked`: `"Upstream host is not in the approved allowlist."` |

**Key finding on backup servers (`HD-1`, `Vidstream-2`, `Vidstream-1`):** All three master playlists resolve on `ncdn.imgnex.top` and point to audio/variant playlists also hosted on `ncdn.imgnex.top`, but the **inner segment/resource URIs inside those playlists reference host(s) not in the default allowlist**. The proxy correctly failed closed with HTTP `403` (`proxy_blocked`) rather than emitting unapproved upstream URLs or weakening SSRF protections. No hostname exception was added during Phase 4.5.

---

## 4. Segment Streaming, Range Requests & MIME Normalization (`anifam_anifam`)

| Probe | Proxy HTTP | Latency (ms) | Content-Type | Content-Range / Length | Bytes | MPEG-TS `0x47` Verified |
|---|---:|---:|---|---|---:|---|
| Segment 0 (`Range: bytes=0-1023`) | `206` | `661.3` | `video/mp2t` | `bytes 0-1023/43616` (`Accept-Ranges: bytes`) | `1024` | `true` (`0`, `188`, `376`) |
| Segment 0 (`Range: bytes=188-563`) | `206` | `409.2` | `image/jpeg` | `bytes 188-563/43616` | `376` | N/A (non-zero offset; first byte `0x47`) |
| Segment 0 (full `GET`) | `200` | `427.4` | `video/mp2t` | `Content-Length: 43616` | `43616` | `true` (`0`, `188`, `376`) |
| Segment 1 (`Range: bytes=0-563`) | `206` | `391.7` | `video/mp2t` | — | `564` | `true` (`0`, `188`, `376`) |

**MIME normalization behavior confirmed live:**
- Upstream disguises MPEG-TS segments as `image/jpeg`.
- For zero-offset requests (`full` and `Range: bytes=0-...`), `normalize_segment_content_type()` verified `0x47` sync bytes at 188-byte packet boundaries and normalized the header to `video/mp2t`.
- For non-zero offset requests (`Range: bytes=188-563`), the proxy intentionally preserved upstream `image/jpeg` instead of guessing MPEG-TS without a byte-0 packet boundary check. *(Note for Phase 5: verify `hls.js` handles mid-segment range responses if a seek ever issues non-zero byte ranges, or note that standard HLS segment fetches start at byte `0`.)*

---

## 5. Subtitle Delivery (`WEBVTT`)

| Language | Label | Proxy HTTP | Latency (ms) | Content-Type | Size (B) | Starts with `WEBVTT` |
|---|---|---:|---:|---|---:|---|
| `en` | `English (Signs & Songs / English / ASS / FLE)` | `200` | `1480.6` | `text/vtt; charset=utf-8` | `124061` | `true` |
| `en` | `English (Full Subtitles (Honorifics) / / ASS / FLE enm)` | `200` | `991.6` | `text/vtt; charset=utf-8` | `149311` | `true` |
| `de` | `German (German [Full])` | `200` | `931.4` | `text/vtt; charset=utf-8` | `151245` | `true` |

All three sampled subtitle tracks delivered valid UTF-8 WebVTT payloads through `/integrations/anyfilm/proxy/subtitle/{ref}` with zero upstream URLs leaked.

---

## 6. Playback-Reference Validation

| Test Case | Proxy HTTP | Latency (ms) | Error Payload |
|---|---:|---:|---|
| Invalid token (`/proxy/hls/totally-invalid-ref-000`) | `403` | `1.3` | `{"error": "proxy_blocked", "message": "Playback reference is invalid or expired."}` |
| Expired token (`ttl=60s`, clock advanced to `200s`) | `403` | `1.1` | `{"error": "proxy_blocked", "message": "Playback reference is invalid or expired."}` |

---

## 7. Issues, Environment Observations & Deployment Caveats

1. **Backup servers blocked by strict allowlist (`403 proxy_blocked`):**
   - `HD-1`, `Vidstream-2`, and `Vidstream-1` currently fail at audio/variant playlist rewriting because inner playlist URIs point to host(s) outside the default `ANYFILM_ANIFAM_ALLOWED_MEDIA_HOSTS`.
   - Before relying on these backup servers in production, the operator should separately verify the exact CDN hostnames, confirm they are legitimate media CDNs (not tracking/redirect/arbitrary hosts), and decide whether to add them via environment config (`ANYFILM_ANIFAM_ALLOWED_MEDIA_HOSTS`).
2. **Event-loop reuse nuance discovered during harness setup:**
   - Using Starlette's sync `TestClient(app)` without a context manager creates a new event loop per call, causing `RuntimeError: Event loop is closed` on `AniFamClient`'s lazy reused `httpx.AsyncClient`.
   - Running via `httpx.ASGITransport` inside a single `asyncio` loop (matching `uvicorn`) passed cleanly with full connection reuse. Tests using sync `TestClient` should enter `with TestClient(app) as client:` or use `httpx.ASGITransport`.
3. **CORS / frontend origin:**
   - Because Phase 4.5 ran in-process via `ASGITransport`, browser CORS headers for Wought+'s deployed frontend origin were not exercised end-to-end against `uvicorn` / `server.py`. In Phase 5, verify FastAPI's `CORSMiddleware` exposes required playback headers (e.g., `Content-Range`, `Accept-Ranges`, `Content-Length`) if needed by `hls.js` cross-origin.
4. **Render deployment / egress IP untested:**
   - Live requests were executed from the local macOS development network. AniFam or its CDNs (`hls.dramahot.top`, `hls1.drama1.cfd`, `hc6kp.mysubsplay.com`) may behave differently from Render's datacenter egress IPs (rate limits, geo-blocking, or Cloudflare challenges). Re-verify after deployment with flags enabled only for staging tests.
5. **In-memory `PlaybackRefStore`:**
   - Opaque playback references are stored in process memory (`LRU=4096`, `TTL=7200s`), which is suitable for a single-worker Render instance. Multi-worker deployments would require shared storage or sticky routing.
6. **Non-verified items:**
   - Audio playlist segment bytes (only the rewritten audio playlist itself was verified at HTTP `200`).
   - Full browser `hls.js` A/V demuxing, seeking, audio track switching, and subtitle rendering (pending Phase 5/6).
   - `dub` language stream resolution and alternate anime titles (only *Solo Leveling* Ep 1 `sub` was probed in this run).

---

## 8. Regression Test Suite Re-Run

- **Command:** `cd /Users/apple/Desktop/wought+/backend && /Users/apple/Desktop/wought+/.venv/bin/python -m unittest discover -s tests/anyfilm -v`
- **Result:** `Ran 43 tests in 0.407s — OK`
- **Git hygiene:** Only pre-existing Phase 2–4 changes and this new report exist; `meowtv.py`, `routers/integrations.py`, `catalog.py`, `db.py`, existing providers/players, and all frontend files remain untouched.

---

## 9. Conclusion — Is Complete Playback Technically Viable?

**YES for the primary `AniFam` (`anifam_anifam`) server — NOT YET for `HD-1` / `Vidstream-2` / `Vidstream-1` under the current default allowlist.**

The complete backend pipeline for `anifam_anifam` is proven live end-to-end:
- Search → Details → Episodes → Stream resolution → Opaque playback reference → Rewritten master/audio/variant HLS playlists (zero upstream URLs leaked) → Verified `0x47` MPEG-TS segment delivery with `200` and `206` `Range` support and `video/mp2t` MIME normalization → Valid `WEBVTT` subtitle delivery → Invalid/expired reference rejection (`403 proxy_blocked`).

Backup servers require an explicit operator decision on CDN host allowlisting before they can be used as automatic failover targets. No changes were made to weaken SSRF protection.

**Status:** Phase 4.5 complete. **Stopped before Phase 5** pending explicit user approval.
