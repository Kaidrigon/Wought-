import type { PlatformId, PlatformRuntimeHint } from "./platformTypes.ts";

const VALID_PLATFORMS = new Set<PlatformId>([
    "web",
    "android",
    "ios",
    "desktop",
    "tizen",
    "unknown",
]);

function normalizeCapacitorPlatform(value: string | null | undefined): PlatformId | null {
    if (!value) return null;
    const normalized = value.trim().toLowerCase();
    if (normalized === "android") return "android";
    if (normalized === "ios") return "ios";
    if (normalized === "web") return "web";
    return null;
}

function readGlobalRuntimeHint(): PlatformRuntimeHint {
    const hasWindow = typeof window !== "undefined";
    const hasDocument = typeof document !== "undefined";

    if (!hasWindow) {
        return {
            hasWindow: false,
            hasDocument,
        };
    }

    const win = window as Window & {
        Capacitor?: { getPlatform?: () => string };
        __TAURI_INTERNALS__?: unknown;
        __TAURI__?: unknown;
        tizen?: unknown;
    };

    let capacitorPlatform: string | null = null;
    try {
        if (typeof win.Capacitor?.getPlatform === "function") {
            capacitorPlatform = win.Capacitor.getPlatform();
        }
    } catch {
        capacitorPlatform = null;
    }

    return {
        hasWindow: true,
        hasDocument,
        capacitorPlatform,
        isTauri: Boolean(win.__TAURI_INTERNALS__ || win.__TAURI__),
        isTizen: Boolean(win.tizen),
    };
}

/**
 * Detects the active runtime platform using explicit runtime markers instead
 * of relying solely on user-agent sniffing.
 *
 * Defaults to `"web"` in a standard browser environment and `"unknown"` when
 * no recognizable runtime environment is present.
 */
export function detectPlatform(hint?: PlatformRuntimeHint): PlatformId {
    const runtime = hint ?? readGlobalRuntimeHint();

    if (runtime.overridePlatform) {
        return VALID_PLATFORMS.has(runtime.overridePlatform)
            ? runtime.overridePlatform
            : "unknown";
    }

    if (runtime.isTizen) {
        return "tizen";
    }

    if (runtime.isTauri) {
        return "desktop";
    }

    const capacitor = normalizeCapacitorPlatform(runtime.capacitorPlatform);
    if (capacitor) {
        return capacitor;
    }

    if (runtime.hasWindow && runtime.hasDocument) {
        return "web";
    }

    return "unknown";
}

export function getCurrentPlatform(): PlatformId {
    return detectPlatform();
}

export function isNativePlatform(platform: PlatformId = getCurrentPlatform()): boolean {
    return platform === "android" || platform === "ios" || platform === "desktop";
}

export function isImplementedPlatform(platform: PlatformId = getCurrentPlatform()): boolean {
    return platform === "web";
}
