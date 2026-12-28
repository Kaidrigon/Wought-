# Wought+ — Local-First, Multi-Device Streaming Vision

**Document purpose:** Preserve the complete vision, architectural decisions, technical direction, and long-term goals of Wought+. Anyone working on the project—including future AI coding agents—should read this document before making major architectural changes.

**Status:** Product vision and proposed architecture. The existing repository must be audited before implementation decisions are finalized.

---

# 1. The Core Idea

Wought+ should evolve from a conventional hosted streaming website into a **local-first, multi-device streaming platform**.

Currently, important parts of streaming depend on requests being made from hosted infrastructure. This can create problems when providers treat datacenter IP addresses differently, hosting platforms impose network restrictions, or hosted proxies become expensive bottlenecks.

Our proposed solution is to move provider-facing work as close as practical to the user's own device.

The idea:

- The user's phone, computer, or TV-side receiver should perform supported provider discovery and stream-resolution requests locally.
- The user's device should play the resulting media directly whenever the provider and playback format allow it.
- Wought+'s cloud backend should remain responsible for features that genuinely need shared online state.
- A user's home network should optionally become a private sharing environment for devices they own or authorize.

**The goal is not to eliminate the cloud. It is to stop making the cloud do work that the user's device can safely and reliably do itself.**

This architecture is a direction, not a guarantee that every provider will work. Anti-bot systems, geographic restrictions, DRM, provider terms, network conditions, and device compatibility can still prevent a stream from resolving or playing.

---

# 2. Product Philosophy

These principles should guide every major development decision.

1. **Local-first streaming:** Provider-facing work should run on the user's device where technically and legally appropriate.
2. **Cloud for shared features:** Keep accounts, profiles, community, AI, synchronization, and coordination in the cloud.
3. **Simplicity:** Users should not need to understand servers, ports, command lines, APIs, or networking.
4. **Multi-device support:** Android, Mac, and Samsung Tizen TV are important targets.
5. **Reuse before rewriting:** Preserve the existing Wought+ frontend, backend, integrations, players, and visual identity wherever practical.
6. **Incremental migration:** Never break the working application just to introduce the new architecture.
7. **Affordable infrastructure:** Avoid unnecessary hosting, bandwidth, and video-relay expenses.
8. **Security by default:** Never expose backend secrets or privileged credentials in frontend code or distributed applications.
9. **Honest compatibility:** Clearly communicate unsupported formats, provider failures, and device limitations.
10. **Preserve Wought+'s identity:** Wought+ should remain its own dark, experimental, mysterious, self-aware streaming experience—not become another Netflix clone.

---

# 3. The Proposed Architecture

The platform will have three major components.

## A. Wought+ Cloud

The cloud remains the shared online layer.

It handles:

- Registration and login.
- User accounts and profiles.
- User preferences and settings.
- Favorites and watchlists.
- Watch history and progress synchronization.
- Community features.
- Comments and reactions.
- Reports and moderation.
- Grok-powered AI features and roasting.
- Watch Party rooms and coordination.
- Device registration and authorization where necessary.
- Lightweight metadata and application configuration.

The cloud should **not** relay full video streams by default.

Grok API credentials must remain on the trusted backend. Never include them in the React bundle, Android APK, Mac application, or TV client.

## B. Wought+ Local Engine

This is the most important new component.

The Local Engine is a device-side service responsible for supported streaming operations.

Its responsibilities may include:

- Provider discovery.
- Provider availability checks.
- Provider API requests.
- Stream resolution.
- Handling supported MP4 streams.
- Handling HLS playlists.
- Subtitle retrieval and processing where supported.
- Passing resolved streams to the appropriate player.
- Managing local playback state.
- Sending progress updates to Wought+.
- Optional local caching where permitted.
- Communicating securely with other authorized devices.

The existing React frontend should communicate with the Local Engine through a stable interface.

The frontend should not need to understand the internal implementation of every provider.

### Conceptual playback flow

1. The user selects a movie, show, or anime.
2. Wought+ asks the Local Engine to resolve an available source.
3. The Local Engine contacts the supported provider from the user's device.
4. The provider returns a stream or playback resource.
5. The Local Engine normalizes the result.
6. Wought+ selects the appropriate player.
7. Playback begins.
8. Progress is saved locally and synchronized with the cloud when appropriate.

The normalized result should distinguish between:

- Direct MP4.
- HLS playlist.
- Supported embedded player.
- Subtitle tracks.
- Unsupported DASH or other formats.
- No source found.
- Provider unavailable.
- Access denied.
- Network timeout.
- Unsupported device capability.

The exact boundaries must be validated against the existing codebase before implementation.

## C. Home Network Layer

An optional home-network feature should allow authorized devices to communicate directly over the same Wi-Fi or LAN.

Possible uses:

- A phone controls playback on a television.
- A computer shares a permitted local media item with another device.
- A TV opens a short-lived local playback link.
- Devices pair using a QR code.
- A local device provides a stream to another authorized device when supported.

This feature should be optional. Wought+ must remain usable without a home server running.

---

# 4. Device Strategy

## Android — First Major Native Target

Android should be the first major native platform.

The proposed direction:

- Reuse the existing React application inside a Capacitor Android shell, if the repository audit confirms compatibility.
- Add Kotlin native plugins where browser capabilities are insufficient.
- Evaluate Android Media3/ExoPlayer for native playback.
- Use native networking where it materially improves compatibility.
- Consider a foreground service for explicitly enabled, user-visible local sharing.
- Keep permissions minimal and explain them to users.

The Android application should feel like the existing Wought+, not an entirely separate product.

## Mac — Desktop Application

Mac support should follow once the Local Engine interfaces are stable.

Potential direction:

- Reuse the existing React interface.
- Evaluate Tauri as a lightweight desktop shell.
- Run the Local Engine locally.
- Support desktop playback and optional home-network sharing.

Do not commit to Tauri until the architecture audit confirms that it is suitable.

## Samsung Tizen TV — Receiver First

Samsung Tizen is a special case because installing an Android-style application is not straightforward.

The practical first step is a **Wought+ TV receiver experience designed for the Tizen browser**.

Proposed experience:

1. Open Wought+ Receiver in the TV browser.
2. The TV displays a QR code or pairing code.
3. The user scans the QR code using their phone.
4. The phone becomes the TV remote.
5. The TV independently resolves and plays supported content.
6. The phone controls playback without requiring full-screen mirroring.

A native Tizen application can be considered later if the browser receiver is insufficient.

## TV Playback Philosophy

We want both independent TV playback and mirroring where supported.

However, the preferred default is:

**The TV plays independently, and the phone acts as its remote.**

Mirroring is a secondary option, not the foundation of the TV experience.

---

# 5. Home Sharing and Remote Sharing

## Phase One: Same Wi-Fi / LAN Sharing

Start with local-network sharing.

This avoids unnecessary internet video relay and is simpler to implement.

Potential experience:

1. The user opens Wought+ on a phone or computer.
2. They enable a temporary sharing session.
3. Wought+ generates a short-lived QR code or pairing code.
4. Another authorized device joins.
5. The receiving device opens the shared item or receiver session.
6. The owner can terminate the session at any time.

### Security requirements

- Pairing codes must expire.
- Sessions must be revocable.
- Sharing must be visible to the user.
- Do not expose an unauthenticated permanent local server.
- Use short-lived, unguessable session credentials.
- Do not automatically trust every device on the same Wi-Fi.
- The user must be able to stop sharing immediately.

## Phase Two: Remote Sharing Over the Internet

Remote sharing is a later feature.

Potential approaches include:

- Secure peer-to-peer connections.
- Encrypted connectivity services.
- Optional relays when direct connections fail.

This needs separate research into security, reliability, privacy, and operating costs.

**Wought+ should not become a default full-bandwidth video relay.**

If remote relaying is ever introduced, its limitations and costs must be understood first.

---

# 6. Watch Party

Watch Party is an important part of Wought+'s social identity.

It should remain a core feature.

## Agreed Control Model: Host-Only Playback Control

The host controls playback by default.

The host can:

- Start playback.
- Pause and resume.
- Seek.
- Change the current episode or media.
- End the party.

Other participants can:

- Watch their own playback session.
- Chat.
- React.
- Send playback requests to the host.

The host can approve or ignore requests.

Participants must not automatically receive playback control.

## How Watch Party Should Work

The important idea is:

**Wought+ coordinates playback; it does not stream the host's video to everybody.**

Each participant's device attempts to resolve and play its own supported source.

The cloud only needs to exchange small synchronization events:

- Party created.
- Participant joined or left.
- Host playback state.
- Play and pause commands.
- Seek position.
- Current title and episode.
- Periodic synchronization checkpoints.
- Chat messages.
- Reactions.

Each client compares its playback position with the party state and corrects drift when appropriate.

The system must account for:

- Different provider availability.
- Different loading times.
- Different internet speeds.
- Different playback formats.
- Participants whose sources cannot be resolved.

Two users may not receive identical streams. Therefore, Wought+ should not promise frame-perfect synchronization across unrelated sources.

---

# 7. Provider and Playback Compatibility

The Local Engine should support a clear provider-adapter architecture.

Every provider should return a normalized result instead of forcing the frontend to understand each provider's custom response.

The current Wought+ integrations and player components should be audited for reuse.

We should avoid rewriting working integrations without a verified reason.

### Technical realities

Moving provider requests from a datacenter to a user's device may help in some situations, but it does not guarantee access.

- Native networking can avoid some browser CORS restrictions.
- Residential or mobile networks may behave differently from datacenter IPs.
- Providers can still block requests.
- Anti-bot challenges may still prevent access.
- Referer and cookie requirements may still exist.
- Geo-restrictions may still apply.
- DRM-protected content may not be supported.
- A stream can resolve successfully but fail during playback because of codec or player limitations.
- Android, Mac browsers, and Tizen browsers have different media capabilities.

Wought+ must not attempt to bypass DRM, authentication, paywalls, or other access controls. Integrations must respect applicable laws and provider terms.

---

# 8. Accounts, Community, AI, and Synchronization

Moving streaming operations locally must not remove Wought+'s online identity.

The cloud continues to handle:

- User accounts.
- Profiles.
- Favorites.
- Watchlists.
- Watch history.
- Progress synchronization.
- Community.
- Comments.
- Reactions.
- Reports.
- Grok AI features.
- Watch Party coordination.
- Chat.

Where practical, the app should also remain useful when offline.

For example:

- Locally available information should remain accessible.
- Playback progress can be queued for later synchronization.
- The application should distinguish local unsynced changes from cloud-confirmed changes.
- Account-dependent actions should clearly explain when an internet connection is required.

Shared business logic and API contracts should remain consistent across platforms.

---

# 9. Cost Philosophy

Our objective is to avoid unnecessary recurring expenses.

We should not pretend that an online service can operate at unlimited scale for free.

### Cost-saving principles

- Devices contact supported providers directly.
- Wought+ servers do not relay video by default.
- The cloud handles lightweight account and coordination traffic.
- Home sharing uses LAN connections.
- Cloud payloads remain small.
- Caching is used only where permitted and safe.
- Remote relaying is optional and considered later.
- Infrastructure usage is monitored.

### Possible expenses

- Backend hosting.
- Database usage.
- Grok/API usage.
- Domain and operational services.
- Optional relay bandwidth.
- Platform developer registration and distribution costs.

Free hosting tiers may sleep, impose quotas, or be unsuitable for an always-on service.

The architecture should reduce costs without depending on unrealistic free-hosting assumptions.

---

# 10. Security and Privacy

These are non-negotiable requirements.

- Never place Grok API keys in frontend code or mobile binaries.
- Never expose database credentials or JWT signing secrets.
- Keep privileged secrets in trusted server-side configuration.
- Authenticate cloud API requests.
- Authorize access to individual users' data.
- Use short-lived, scoped credentials for pairing and sharing.
- Protect Local Engine endpoints from untrusted websites and LAN clients.
- Validate inputs, redirects, and network destinations where relevant.
- Avoid unrestricted proxy endpoints.
- Never log passwords, tokens, cookies, or sensitive provider responses.
- Make local sharing visible and easy to stop.
- Request only necessary Android permissions.
- Use secure transport for cloud communication.
- Design logout and device revocation to invalidate relevant sessions.
- Treat provider responses and metadata as untrusted input.

The security model must be reviewed before exposing any local service to a network.

---

# 11. Development Roadmap

Development must be incremental.

Every phase should have a defined scope, tests, and a checkpoint before moving forward.

## Phase 0 — Read-Only Architecture Audit

**Currently in progress.**

Inspect the existing repository without changing files.

The audit must identify:

- Frontend and backend structure.
- Authentication and profile systems.
- Favorites, progress, and history.
- Community, comments, reactions, and AI features.
- Existing provider integrations.
- MP4, HLS, iframe, and subtitle playback paths.
- Current environment variable names, without exposing values.
- Existing tests and build commands.
- Reusable components for Android, Mac, and Tizen.
- Security and migration risks.

Deliverable: an evidence-based architecture report and a proposed first implementation milestone.

**No code changes during this phase.**

## Phase 1 — Architecture Foundation

- Define Local Engine interfaces.
- Define normalized provider result types.
- Establish the boundary between cloud and device-side responsibilities.
- Introduce feature flags.
- Preserve existing functionality.
- Add tests for contracts and failure states.

## Phase 2 — Android Shell and Local Engine Prototype

- Build an Android shell around the existing UI if the audit supports Capacitor.
- Add only the necessary native bridge capabilities.
- Prove that one supported provider request can run from the device.
- Prove that one supported media format can play reliably.
- Verify playback progress reporting.
- Verify error handling.

Do not migrate every provider at once.

## Phase 3 — Expand Provider and Player Support

- Add provider adapters incrementally.
- Reuse existing integration logic where safe.
- Add supported MP4, HLS, and subtitle paths.
- Add honest unsupported-format handling.
- Test on real Android hardware.

## Phase 4 — Home Network and Tizen Receiver

- Implement secure LAN pairing.
- Build a TV-friendly receiver page.
- Add QR/code pairing.
- Implement phone-as-remote functionality.
- Test on an actual Samsung Tizen browser.
- Ensure the receiver does not require a permanent home server.

## Phase 5 — Watch Party

- Implement host-controlled playback.
- Add chat and reactions.
- Implement synchronization checkpoints.
- Add drift correction.
- Test different load times and provider failures.
- Keep video out of the cloud relay path by default.

## Phase 6 — Mac Desktop Application

- Evaluate and implement a desktop shell.
- Reuse the Local Engine contracts.
- Add desktop playback.
- Add optional local sharing.

## Phase 7 — Remote Sharing and Hardening

- Research secure remote connectivity.
- Add relays only if genuinely necessary.
- Review privacy and security.
- Review performance and reliability.
- Document operating costs and limitations.

---

# 12. Rules for AI Coding Agents and Contributors

Every AI coding agent or contributor working on Wought+ must follow these rules.

1. Read this document before making major architectural changes.
2. Inspect the actual repository before assuming a feature exists.
3. Do not rewrite the entire project.
4. Do not modify unrelated files.
5. Do not remove working integrations without a verified reason.
6. Do not invent API endpoints or provider behavior.
7. Never expose secret values in reports or source code.
8. Do not enable experimental features by default before testing.
9. Use feature flags for new Local Engine paths.
10. Preserve safe fallbacks.
11. Run relevant tests, type checks, lint checks, and production builds.
12. Report exactly what changed and what was tested.
13. Clearly identify unverified behavior.
14. Ask for approval before destructive changes, major migrations, production deployments, or authentication/security changes.
15. Keep user setup simple. Technical complexity belongs inside the implementation.
16. Never claim local networking guarantees provider access.
17. Never claim every media format works on every device.

All changes should be small, reviewable, and deliberate.

---

# 13. Definition of Success

Wought+ is moving toward its vision when:

- A user can install and open it without configuring servers or editing environment files.
- Supported provider resolution happens from the user's device where appropriate.
- Playback uses the best available player for that device.
- Existing accounts, profiles, community, AI, and synchronization continue working.
- Android becomes a polished first-class experience.
- Samsung TV users can join through a simple receiver-and-phone-remote experience.
- Home-network sharing works securely without routing video through Wought+ cloud infrastructure.
- Watch Party supports host-only playback control, chat, reactions, and useful synchronization.
- Mac support can be added without redesigning the entire system.
- Infrastructure costs remain understandable.
- Compatibility limitations and failures are communicated honestly.

---

# 14. Immediate Next Step

The immediate next step is **not implementation**.

Complete the Phase 0 read-only architecture audit in the existing Wought+ workspace.

Review the report, verify its claims against the actual repository, and then choose one small first milestone.

The existing project is our foundation.

Preserve it, understand it, and evolve it carefully.

---

# NORTH STAR

**Wought+ is a local-first, multi-device streaming platform.**

The user's device should handle supported provider discovery, stream resolution, and playback.

The cloud should handle accounts, community, Grok AI, cross-device data, and Watch Party coordination.

Home devices should be able to pair and share over the LAN.

Samsung Tizen should initially use a browser-based receiver with the phone acting as a remote.

Watch Party should use host-only playback control by default, with each participant playing their own supported source.

Android comes first, Mac follows, and remote sharing is a later optional phase.

Keep the experience simple, secure, affordable, honest about compatibility, and faithful to Wought+'s existing identity.

**The central principle: Move the work to the user's device where it makes sense. Keep the cloud for the things that need to be shared.**