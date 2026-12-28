# Wought+ Watch Party WebSocket Protocol (v1 — Specification Only)

> **Status:** Design contract finalized in Step 1.1. Implementation is scheduled for **Phase 3** (after Phase 1 architecture overhaul and Phase 2 visual redesign).
> **TypeScript Contract:** [watchPartyTypes.ts](file:///Users/apple/desktop/wought+/frontend/src/platform/watchParty/watchPartyTypes.ts)

## Core Principles

1. **Zero Cloud Video Relay:** The cloud backend coordinates lightweight JSON control messages only. Every participant resolves and plays their own stream independently (via Local Engine, cloud proxy fallback, or compatible player).
2. **Host-Only Playback Authority:** Only the room host may issue `HOST_PLAY`, `HOST_PAUSE`, `HOST_SEEK`, `HOST_SET_MEDIA`, and `HOST_END_ROOM`. Server rejects unauthorized control commands with `ERROR(code: "forbidden_not_host")`.
3. **Zero-Budget Infrastructure:** Uses FastAPI's built-in WebSocket support (`websockets` already installed in `backend/requirements.txt`) — no Redis, paid relay, or commercial real-time SDK required for single-instance hosting.
4. **Honest Sync Limits:** Unrelated upstream providers can have different intros, encodes, or buffering delays; frame-perfect synchronization is never promised.

## Lifecycle & Messages

All frames are JSON objects containing `{ "v": 1, "msgId": "<unique-id>", "type": "<MESSAGE_TYPE>", ... }`.

### 1. Authentication & Joining
- Client obtains a **short-lived WebSocket ticket** via authenticated REST (`POST /watch-party/rooms` or `POST /watch-party/rooms/{id}/ticket` in Phase 3) — **never** pass raw account JWTs in WebSocket query strings.
- Client connects and sends `ROOM_JOIN` (`roomId`, `wsTicket`).
- Server replies with `ROOM_SNAPSHOT` (participants, host ID, authoritative `WatchPartyCheckpoint`) and broadcasts `PARTICIPANT_JOINED`.

### 2. Independent Stream Readiness
- On receiving `HOST_SET_MEDIA` or `ROOM_SNAPSHOT`, each participant resolves the `MediaIdentity` locally and reports `RESOLVE_STATUS` (`loading | ready | unsupported | failed`).
- Server broadcasts `PARTICIPANT_STATUS` so the host knows which participants are ready before pressing play.

### 3. Host Control & Checkpoints
- `HOST_PLAY`, `HOST_PAUSE`, `HOST_SEEK`, and `HOST_SET_MEDIA` increment a monotonic `seq` on the room's `WatchPartyCheckpoint` containing `mediaTimeSec`, `playbackRate`, and `serverAnchorMs`.
- Server broadcasts `CHECKPOINT` immediately on every state change and periodically during playback (e.g., every 10s).
- On reconnect, client sends `REQUEST_SYNC` (or re-joins) to receive the latest `ROOM_SNAPSHOT`.

### 4. Heartbeats & Clock Offset Estimation
- Client sends `HEARTBEAT { t0 }` periodically; server responds `HEARTBEAT_ACK { t0, serverNowMs }`.
- Offset estimate: `offset = serverNowMs - (t0 + (t1 - t0) / 2)`. Clients take a rolling median of recent samples to reject network spikes.

### 5. Drift Correction
- When `checkpoint.state === "playing"`, target position is `mediaTimeSec + ((estimatedServerNowMs - serverAnchorMs) / 1000) * playbackRate`.
- `|drift| < 0.5s`: no action.
- `0.5s <= |drift| <= 2.0s`: nudge `playbackRate` (`1.05` if behind, `0.95` if ahead).
- `|drift| > 2.0s`: hard seek to `targetSec`.

### 6. Social Interactions & Requests
- `CHAT` (1–500 chars, server rate-limited) and `REACTION` (emoji broadcast).
- `ACTION_REQUEST` lets participants politely request `pause`, `play`, `seek`, or `change_episode`. Host responds with `HOST_REQUEST_DECISION { requestId, approved }`.

### 7. Structured Errors
`invalid_message`, `incompatible_version`, `unauthorized`, `forbidden_not_host`, `room_not_found`, `room_ended`, `rate_limited`, `internal`.
