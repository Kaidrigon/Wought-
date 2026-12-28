import { getCurrentPlatform, isNativePlatform } from "../platform.ts";

export function isSafeExternalUrl(rawUrl: string): boolean {
    if (!rawUrl || typeof rawUrl !== "string") {
        return false;
    }
    try {
        const parsed = new URL(rawUrl.trim());
        return parsed.protocol === "https:" || parsed.protocol === "http:";
    } catch {
        return false;
    }
}

/**
 * Opens an external http(s) URL using the native browser on Capacitor Android
 * (via `@capacitor/browser`) and `window.open` on web.
 *
 * Refuses non-http(s) schemes and never intercepts internal app routes.
 */
export async function openExternalUrl(rawUrl: string): Promise<boolean> {
    if (!isSafeExternalUrl(rawUrl)) {
        return false;
    }

    const url = rawUrl.trim();
    const platform = getCurrentPlatform();

    if (isNativePlatform(platform) && platform === "android") {
        try {
            const { Browser } = await import("@capacitor/browser");
            await Browser.open({ url });
            return true;
        } catch {
            // Fall through to window.open if native plugin is unavailable.
        }
    }

    if (typeof window !== "undefined" && typeof window.open === "function") {
        window.open(url, "_blank", "noopener,noreferrer");
        return true;
    }

    return false;
}
