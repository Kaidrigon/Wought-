import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
    buildApiUrl,
    clearAuthToken,
    createBrowserNavigationAdapter,
    createUnsupportedPlaybackAdapter,
    createWebStorageAdapter,
    DEFAULT_API_BASE_URL,
    detectPlatform,
    getApiBaseUrl,
    getAuthToken,
    getDeviceCapabilities,
    getPlatformConfig,
    isImplementedPlatform,
    isNativePlatform,
    isSafeExternalUrl,
    resolveApiBaseUrl,
    setAuthToken,
    STORAGE_KEYS,
    UNSUPPORTED_CAPABILITIES,
    type BrowserWindowLike,
    type PlatformId,
    type RawKeyValueStorage,
} from "../src/platform/index.ts";

function createMemoryRawStorage(): RawKeyValueStorage {
    const map = new Map<string, string>();
    return {
        get length() {
            return map.size;
        },
        key(index: number): string | null {
            return Array.from(map.keys())[index] ?? null;
        },
        getItem(key: string): string | null {
            return map.has(key) ? (map.get(key) ?? null) : null;
        },
        setItem(key: string, value: string): void {
            map.set(key, value);
        },
        removeItem(key: string): void {
            map.delete(key);
        },
        clear(): void {
            map.clear();
        },
    };
}

function createThrowingRawStorage(): RawKeyValueStorage {
    return {
        get length(): number {
            throw new Error("storage blocked");
        },
        key(): string | null {
            throw new Error("storage blocked");
        },
        getItem(): string | null {
            throw new Error("storage blocked");
        },
        setItem(): void {
            throw new Error("storage blocked");
        },
        removeItem(): void {
            throw new Error("storage blocked");
        },
        clear(): void {
            throw new Error("storage blocked");
        },
    };
}

describe("platform detection", () => {
    it("defaults to web in a browser-like environment", () => {
        const platform = detectPlatform({ hasWindow: true, hasDocument: true });
        assert.equal(platform, "web");
        assert.equal(isImplementedPlatform(platform), true);
        assert.equal(isNativePlatform(platform), false);
    });

    it("returns unknown when no runtime markers exist", () => {
        const platform = detectPlatform({ hasWindow: false, hasDocument: false });
        assert.equal(platform, "unknown");
        assert.equal(isImplementedPlatform(platform), false);
    });

    it("handles invalid override platforms safely as unknown", () => {
        const platform = detectPlatform({
            overridePlatform: "smart-fridge" as PlatformId,
        });
        assert.equal(platform, "unknown");
    });

    it("recognizes explicit native/TV runtime markers without claiming they are implemented", () => {
        assert.equal(detectPlatform({ capacitorPlatform: "android" }), "android");
        assert.equal(detectPlatform({ capacitorPlatform: "ios" }), "ios");
        assert.equal(detectPlatform({ isTauri: true }), "desktop");
        assert.equal(detectPlatform({ isTizen: true }), "tizen");
        assert.equal(isNativePlatform("android"), true);
        assert.equal(isImplementedPlatform("android"), false);
        assert.equal(isImplementedPlatform("desktop"), false);
        assert.equal(isImplementedPlatform("tizen"), false);
    });
});

describe("device capabilities", () => {
    it("reports web capabilities accurately from environment probe and keeps native capabilities false", () => {
        const caps = getDeviceCapabilities("web", {
            canPlayHls: true,
            canPlayMp4: true,
            supportsWebVtt: true,
            supportsFullscreen: true,
            supportsPictureInPicture: false,
        });

        assert.equal(caps.hlsPlayback, true);
        assert.equal(caps.mp4Playback, true);
        assert.equal(caps.webVttSubtitles, true);
        assert.equal(caps.fullscreen, true);
        assert.equal(caps.pictureInPicture, false);

        assert.equal(caps.nativePlayback, false);
        assert.equal(caps.hardwareBackNavigation, false);
        assert.equal(caps.nativeSecureStorage, false);
        assert.equal(caps.localNetworkDiscovery, false);
        assert.equal(caps.localHttpServer, false);
        assert.equal(caps.remoteControl, false);
        assert.equal(caps.nativeNotifications, false);
    });

    it("reports only implemented hardware back capability on android and false on other unimplemented platforms", () => {
        assert.deepEqual(getDeviceCapabilities("android"), {
            ...UNSUPPORTED_CAPABILITIES,
            hardwareBackNavigation: true,
        });

        for (const platform of ["ios", "desktop", "tizen", "unknown"] as const) {
            assert.deepEqual(getDeviceCapabilities(platform), { ...UNSUPPORTED_CAPABILITIES });
        }
    });
});

describe("API configuration", () => {
    it("falls back to existing production API URL when unset, empty, or invalid", () => {
        assert.equal(DEFAULT_API_BASE_URL, "https://wought.onrender.com");
        assert.equal(resolveApiBaseUrl(undefined), DEFAULT_API_BASE_URL);
        assert.equal(resolveApiBaseUrl(""), DEFAULT_API_BASE_URL);
        assert.equal(resolveApiBaseUrl("   "), DEFAULT_API_BASE_URL);
        assert.equal(resolveApiBaseUrl("ftp://invalid.example"), DEFAULT_API_BASE_URL);
        assert.equal(resolveApiBaseUrl("not-a-url"), DEFAULT_API_BASE_URL);
    });

    it("reads override URL, trims trailing slashes, and builds API URLs cleanly", () => {
        assert.equal(getApiBaseUrl("https://staging.example.com///"), "https://staging.example.com");
        assert.equal(
            buildApiUrl("/progress", "https://staging.example.com/"),
            "https://staging.example.com/progress"
        );
        assert.equal(
            buildApiUrl("progress", "https://staging.example.com"),
            "https://staging.example.com/progress"
        );

        const cfg = getPlatformConfig({
            platform: "web",
            apiBaseUrl: "http://127.0.0.1:8000/",
        });
        assert.equal(cfg.apiBaseUrl, "http://127.0.0.1:8000");
        assert.equal(cfg.isProductionDefaultApi, false);

        const defaultCfg = getPlatformConfig({ platform: "web", apiBaseUrl: "" });
        assert.equal(defaultCfg.isProductionDefaultApi, true);
    });
});

describe("storage abstraction", () => {
    it("preserves exact existing storage key names", () => {
        assert.equal(STORAGE_KEYS.AUTH_TOKEN, "token");
        assert.equal(STORAGE_KEYS.CINEMA_PROGRESS_PREFIX, "wought:progress:");
        assert.equal(STORAGE_KEYS.ANIME_PROGRESS, "wought_anime_progress");
        assert.equal(STORAGE_KEYS.ANIVEXA_PROVIDER, "wought_anivexa_provider");
    });

    it("supports get/set/remove/clear/keys and reports isSecure=false on web", () => {
        const raw = createMemoryRawStorage();
        const store = createWebStorageAdapter(raw, "credentials");

        assert.equal(store.isSecure, false);
        assert.equal(store.scope, "credentials");

        assert.equal(setAuthToken("jwt-sample", store), true);
        assert.equal(raw.getItem("token"), "jwt-sample");
        assert.equal(getAuthToken(store), "jwt-sample");

        const cinemaKey = `${STORAGE_KEYS.CINEMA_PROGRESS_PREFIX}movie:42`;
        assert.equal(store.setJson(cinemaKey, { currentTime: 120, duration: 600, updatedAt: 1 }), true);
        assert.deepEqual(store.keys().sort(), ["token", cinemaKey].sort());

        assert.equal(clearAuthToken(store), true);
        assert.equal(getAuthToken(store), null);

        assert.equal(store.clear(), true);
        assert.deepEqual(store.keys(), []);
    });

    it("handles malformed JSON without crashing", () => {
        const raw = createMemoryRawStorage();
        raw.setItem(STORAGE_KEYS.ANIME_PROGRESS, "{not valid json");
        const store = createWebStorageAdapter(raw);

        assert.deepEqual(store.getJson(STORAGE_KEYS.ANIME_PROGRESS, []), []);
    });

    it("handles unavailable or throwing storage safely", () => {
        const nullStore = createWebStorageAdapter(null);
        assert.equal(nullStore.getItem("x"), null);
        assert.equal(nullStore.setItem("x", "1"), false);
        assert.equal(nullStore.removeItem("x"), false);
        assert.equal(nullStore.clear(), false);
        assert.deepEqual(nullStore.keys(), []);
        assert.deepEqual(nullStore.getJson("x", { ok: true }), { ok: true });

        const throwingStore = createWebStorageAdapter(createThrowingRawStorage());
        assert.equal(throwingStore.getItem("x"), null);
        assert.equal(throwingStore.setItem("x", "1"), false);
        assert.equal(throwingStore.removeItem("x"), false);
        assert.equal(throwingStore.clear(), false);
        assert.deepEqual(throwingStore.keys(), []);
    });
});

describe("playback abstraction", () => {
    it("returns structured unsupported results for unimplemented adapters", async () => {
        const adapter = createUnsupportedPlaybackAdapter("native-media3");
        assert.equal(adapter.kind, "native-media3");
        assert.equal(adapter.capabilities.canSeek, false);
        assert.deepEqual(adapter.capabilities.supportedFormats, []);

        const loadRes = await adapter.load({ url: "https://example.com/a.m3u8", format: "hls" });
        assert.equal(loadRes.ok, false);
        if (!loadRes.ok) {
            assert.equal(loadRes.code, "unsupported");
        }

        const playRes = await adapter.play();
        const pauseRes = await adapter.pause();
        const seekRes = await adapter.seek(10);
        const volRes = await adapter.setVolume(0.5);
        const fsEnter = await adapter.enterFullscreen();
        const fsExit = await adapter.exitFullscreen();
        const stopRes = await adapter.stop();

        for (const res of [playRes, pauseRes, seekRes, volRes, fsEnter, fsExit, stopRes]) {
            assert.equal(res.ok, false);
            if (!res.ok) assert.equal(res.code, "unsupported");
        }

        const unsubscribe = adapter.subscribe(() => {});
        unsubscribe();
        assert.equal(adapter.getState().status, "idle");
    });
});

describe("external links", () => {
    it("allows only http and https external URLs", () => {
        assert.equal(isSafeExternalUrl("https://www.youtube.com/watch?v=abc"), true);
        assert.equal(isSafeExternalUrl("http://example.com"), true);
        assert.equal(isSafeExternalUrl("javascript:alert(1)"), false);
        assert.equal(isSafeExternalUrl("file:///etc/passwd"), false);
        assert.equal(isSafeExternalUrl(""), false);
    });
});

describe("navigation abstraction", () => {
    it("wraps browser history, respects fallback path, and allows back-handler interception", () => {
        const calls: string[] = [];
        let length = 2;

        const fakeWindow: BrowserWindowLike = {
            history: {
                get length() {
                    return length;
                },
                back() {
                    calls.push("back");
                },
                pushState(_data, _unused, url) {
                    calls.push(`push:${String(url)}`);
                },
                replaceState(_data, _unused, url) {
                    calls.push(`replace:${String(url)}`);
                },
            },
            location: { pathname: "/cinema", search: "", hash: "" },
        };

        const nav = createBrowserNavigationAdapter(fakeWindow);
        assert.equal(nav.platform, "web");
        assert.equal(nav.supportsHardwareBack, false);

        nav.push("/anime");
        nav.replace("/cinema/movies");
        nav.goBack("/cinema");
        assert.deepEqual(calls, ["push:/anime", "replace:/cinema/movies", "back"]);

        calls.length = 0;
        length = 1;
        nav.goBack("/cinema");
        assert.deepEqual(calls, ["replace:/cinema"]);

        calls.length = 0;
        const unregister = nav.registerBackHandler(() => {
            calls.push("intercepted");
            return true;
        });
        nav.goBack("/cinema");
        assert.deepEqual(calls, ["intercepted"]);

        unregister();
        calls.length = 0;
        nav.goBack("/cinema");
        assert.deepEqual(calls, ["replace:/cinema"]);
    });
});
