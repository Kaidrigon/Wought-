import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
    createAndroidNativeEngineClient,
    ENGINE_CONTRACT_VERSION,
    type NativeEnginePluginBridge,
} from "../src/platform/index.ts";
import {
    deriveNativeLauncherPhase,
    formatPlaybackTimestamp,
} from "../src/components/player/nativeLauncherUtils.ts";

describe("AndroidNativeEngineClient", () => {
    it("reports unavailable safely outside Android (desktop browser)", async () => {
        const client = createAndroidNativeEngineClient(null);
        const avail = await client.getAvailability();
        assert.equal(avail.available, false);
        assert.equal(avail.engineKind, "iframe-only");
        assert.equal(avail.supportsHeaderInjection, false);

        const res = await client.listProviders("list-1");
        assert.equal(res.ok, false);
        if (!res.ok) {
            assert.equal(res.error.code, "unsupported");
            assert.equal(res.error.affectsProviderHealth, false);
        }
    });

    it("rejects incompatible native contract versions", async () => {
        const incompatibleBridge: NativeEnginePluginBridge = {
            getStatus: async () => ({
                available: true,
                contractVersion: 99,
                minSupportedVersion: 99,
                maxSupportedVersion: 99,
                platform: "android",
            }),
            listProviders: async () => ({ ok: true, contractVersion: 1, requestId: "r", data: [] }),
            search: async () => { throw new Error("unused"); },
            getDetails: async () => { throw new Error("unused"); },
            getEpisodes: async () => { throw new Error("unused"); },
            resolveStreams: async () => { throw new Error("unused"); },
            cancel: async () => ({ cancelled: false }),
            startPlayback: async () => { throw new Error("unused"); },
            addListener: async () => ({ remove: async () => undefined }),
        };

        const client = createAndroidNativeEngineClient(incompatibleBridge);
        const avail = await client.getAvailability();
        assert.equal(avail.available, false);
    });

    it("bridges availability, resolveStreams, strict audio, and idempotent cancel", async () => {
        const cancelled: string[] = [];
        const bridge: NativeEnginePluginBridge = {
            getStatus: async () => ({
                available: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                minSupportedVersion: 1,
                maxSupportedVersion: 1,
                platform: "android",
            }),
            listProviders: async (opts) => ({
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: opts?.requestId ?? "list",
                data: [
                    {
                        providerId: "anifam",
                        displayName: "AniFam",
                        enabled: true,
                        executionTier: "native",
                        requiresTlsImpersonation: false,
                        capabilities: {
                            movies: false,
                            tv: false,
                            anime: true,
                            search: true,
                            details: true,
                            episodes: true,
                            streams: true,
                            subtitles: true,
                            audioModes: ["sub", "dub"],
                            formats: ["hls", "iframe"],
                        },
                        health: {
                            status: "healthy",
                            consecutiveFailures: 0,
                            coolingDown: false,
                            lastCheckedAt: null,
                        },
                    },
                ],
            }),
            search: async () => { throw new Error("unused"); },
            getDetails: async () => { throw new Error("unused"); },
            getEpisodes: async () => { throw new Error("unused"); },
            resolveStreams: async (req) => ({
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: req.requestId,
                data: {
                    selected: {
                        sourceId: "anifam_anifam::1",
                        providerId: "anifam",
                        serverName: "AniFam",
                        format: "hls",
                        url: "native://anifam_anifam::1",
                        quality: "1080p",
                        audio: req.audio,
                        headerInfo: { hasEngineManagedHeaders: true },
                        requiresProxy: false,
                        refreshable: true,
                        subtitles: [],
                        skipWindows: [],
                        supportsSeek: true,
                        supportsExternalSubtitles: true,
                    },
                    candidates: [],
                    attempts: [{ providerId: "anifam" }],
                },
            }),
            cancel: async (opts) => {
                cancelled.push(opts.requestId);
                return { cancelled: true };
            },
            startPlayback: async (opts) => ({
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: opts.playbackSessionId,
                data: { playbackSessionId: opts.playbackSessionId },
            }),
            addListener: async () => ({ remove: async () => undefined }),
        };

        const client = createAndroidNativeEngineClient(bridge);
        const avail = await client.getAvailability();
        assert.equal(avail.available, true);
        assert.equal(avail.engineKind, "native-kotlin");
        assert.deepEqual(avail.implementedProviders, ["anifam"]);
        assert.equal(avail.supportsHeaderInjection, true);

        const resolved = await client.resolveStreams({
            requestId: "req-1",
            identity: {
                canonicalId: "anime:151807:e1",
                mediaSource: "anime",
                mediaType: "tv",
                anilistId: 151807,
                episode: 1,
                titles: ["Solo Leveling"],
            },
            audio: "sub",
        });
        assert.equal(resolved.ok, true);
        if (resolved.ok) {
            assert.equal(resolved.data.selected.headerInfo.hasEngineManagedHeaders, true);
            assert.equal(resolved.data.selected.url.startsWith("native://"), true);
            assert.equal("publicHeaders" in resolved.data.selected.headerInfo, false);
        }

        await client.cancel("req-2");
        assert.deepEqual(cancelled, ["req-2"]);
    });

    it("guards AnimeWatchPage and WatchPage against Render/Vercel streaming proxy calls", () => {
        const animeWatch = readFileSync(resolve("src/pages/AnimeWatchPage.tsx"), "utf8");
        const cinemaWatch = readFileSync(resolve("src/pages/WatchPage.tsx"), "utf8");
        const nativeClient = readFileSync(resolve("src/platform/engine/androidNativeEngineClient.ts"), "utf8");

        for (const content of [animeWatch, cinemaWatch, nativeClient]) {
            assert.equal(content.includes("/integrations/anyfilm"), false);
            assert.equal(content.includes("/integrations/anivexa"), false);
            assert.equal(content.includes("resolveAnyFilmProxyUrl"), false);
            assert.equal(content.includes("resolveMovieBoxProxyUrl"), false);
        }
        // Existing iframe fallbacks stay intact in AnimeWatchPage.
        assert.equal(animeWatch.includes('changeProvider("megaplay")'), true);
        assert.equal(animeWatch.includes('changeProvider("vidnest-anime")'), true);
        assert.equal(animeWatch.includes('changeProvider("framextv")'), true);
        assert.equal(animeWatch.includes("NativePlayerLauncher"), true);
        assert.equal(animeWatch.includes("androidNativeEngine.listProviders()"), true);
    });

    it("discovers multiple native providers (anifam, kaa, anizone) with accurate audio capabilities", async () => {
        const bridge: NativeEnginePluginBridge = {
            getStatus: async () => ({
                available: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                minSupportedVersion: 1,
                maxSupportedVersion: 1,
                platform: "android",
            }),
            listProviders: async (opts) => ({
                ok: true,
                contractVersion: ENGINE_CONTRACT_VERSION,
                requestId: opts?.requestId ?? "list",
                data: [
                    {
                        providerId: "anifam",
                        displayName: "AniFam",
                        enabled: true,
                        executionTier: "native",
                        requiresTlsImpersonation: false,
                        capabilities: {
                            movies: false, tv: false, anime: true,
                            search: true, details: true, episodes: true, streams: true, subtitles: true,
                            audioModes: ["sub", "dub"], formats: ["hls", "iframe"],
                        },
                        health: { status: "healthy", consecutiveFailures: 0, coolingDown: false, lastCheckedAt: null },
                    },
                    {
                        providerId: "kaa",
                        displayName: "KAA",
                        enabled: true,
                        executionTier: "native",
                        requiresTlsImpersonation: false,
                        capabilities: {
                            movies: false, tv: false, anime: true,
                            search: true, details: true, episodes: true, streams: true, subtitles: false,
                            audioModes: ["sub", "dub"], formats: ["hls"],
                        },
                        health: { status: "healthy", consecutiveFailures: 0, coolingDown: false, lastCheckedAt: null },
                    },
                    {
                        providerId: "anizone",
                        displayName: "AniZone",
                        enabled: true,
                        executionTier: "native",
                        requiresTlsImpersonation: false,
                        capabilities: {
                            movies: false, tv: false, anime: true,
                            search: true, details: true, episodes: true, streams: true, subtitles: true,
                            audioModes: ["sub"], formats: ["hls"],
                        },
                        health: { status: "healthy", consecutiveFailures: 0, coolingDown: false, lastCheckedAt: null },
                    },
                ],
            }),
            search: async () => { throw new Error("unused"); },
            getDetails: async () => { throw new Error("unused"); },
            getEpisodes: async () => { throw new Error("unused"); },
            resolveStreams: async () => { throw new Error("unused"); },
            cancel: async () => ({ cancelled: false }),
            startPlayback: async () => { throw new Error("unused"); },
            addListener: async () => ({ remove: async () => undefined }),
        };

        const client = createAndroidNativeEngineClient(bridge);
        const avail = await client.getAvailability();
        assert.deepEqual(avail.implementedProviders, ["anifam", "kaa", "anizone"]);

        const list = await client.listProviders();
        assert.equal(list.ok, true);
        if (list.ok) {
            const anizone = list.data.find((p) => p.providerId === "anizone");
            assert.deepEqual(anizone?.capabilities.audioModes, ["sub"]);
            const kaa = list.data.find((p) => p.providerId === "kaa");
            assert.deepEqual(kaa?.capabilities.audioModes, ["sub", "dub"]);
        }
    });

    it("implements NativePlayerLauncher 16:9 UX surface with explicit play/resume states and no fake video element", () => {
        const launcher = readFileSync(resolve("src/components/player/NativePlayerLauncher.tsx"), "utf8");
        const codeOnly = launcher.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
        const css = readFileSync(resolve("src/components/player/NativePlayerLauncher.css"), "utf8");
        assert.equal(codeOnly.includes("<video"), false);
        assert.equal(launcher.includes("Android Native · Media3"), true);
        assert.equal(launcher.includes("Play in Wought+ Player"), true);
        assert.equal(launcher.includes("Resume from"), true);
        assert.equal(launcher.includes("Switch to MegaPlay"), true);
        assert.equal(launcher.includes("Switch to SUB"), true);
        assert.equal(css.includes("aspect-ratio: 16 / 9"), true);

        // Behavioral tests for launcher state machine and timestamp formatting
        assert.equal(formatPlaybackTimestamp(0), "00:00");
        assert.equal(formatPlaybackTimestamp(-5), "00:00");
        assert.equal(formatPlaybackTimestamp(252.9), "04:12");
        assert.equal(formatPlaybackTimestamp(3725), "1:02:05");

        assert.equal(
            deriveNativeLauncherPhase({ loading: true, launching: false, activeSession: false, hasSource: false, hasError: false }),
            "resolving"
        );
        assert.equal(
            deriveNativeLauncherPhase({ loading: false, launching: false, activeSession: false, hasSource: true, hasError: false }),
            "ready"
        );
        assert.equal(
            deriveNativeLauncherPhase({ loading: false, launching: true, activeSession: false, hasSource: true, hasError: false }),
            "launching"
        );
        assert.equal(
            deriveNativeLauncherPhase({ loading: false, launching: false, activeSession: true, hasSource: true, hasError: false }),
            "active"
        );
        assert.equal(
            deriveNativeLauncherPhase({ loading: false, launching: false, activeSession: true, hasSource: true, hasError: true }),
            "error"
        );
        assert.equal(
            deriveNativeLauncherPhase({ loading: false, launching: false, activeSession: false, hasSource: false, hasError: false }),
            "idle"
        );
    });

    it("implements instant local AnivexaProviderHub with zero network calls on open", () => {
        const hub = readFileSync(resolve("src/components/player/AnivexaProviderHub.tsx"), "utf8");
        const hubCodeOnly = hub.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
        const animeWatch = readFileSync(resolve("src/pages/AnimeWatchPage.tsx"), "utf8");
        const launcher = readFileSync(resolve("src/components/player/NativePlayerLauncher.tsx"), "utf8");

        assert.equal(hubCodeOnly.includes("fetch("), false);
        assert.equal(hubCodeOnly.includes("apiFetch("), false);
        assert.equal(hubCodeOnly.includes("resolveStreams("), false);
        assert.equal(hubCodeOnly.includes("getDetails("), false);
        assert.equal(hub.includes("SUB · DUB"), true);
        assert.equal(hub.includes("SUB ONLY"), true);
        assert.equal(hub.includes("Switch to MegaPlay"), true);

        assert.equal(animeWatch.includes("AnivexaProviderHub"), true);
        assert.equal(animeWatch.includes('changeProvider("anivexa-hub")'), true);
        assert.equal(animeWatch.includes('changeProvider("native:anifam")'), true);
        assert.equal(launcher.includes("Back to Anivexa Hub"), true);
    });
});
