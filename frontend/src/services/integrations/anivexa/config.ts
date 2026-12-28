import { API_BASE_URL } from "../../api/api";

export const ANIVEXA_NAMESPACE = "/integrations/anivexa";
export const ANIVEXA_PROVIDER_STORAGE_KEY = "wought_anivexa_provider";

/**
 * Strictly opt-in feature flag for the Anivexa anime source integration.
 * Defaults to false everywhere — enable via VITE_ENABLE_ANIVEXA=true.
 */
export function isAnivexaEnabled(): boolean {
    return import.meta.env.VITE_ENABLE_ANIVEXA === "true";
}

function normalizeHttpBaseUrl(raw: string | undefined): string | null {
    if (!raw) return null;
    const trimmed = raw.trim().replace(/\/+$/, "");
    if (!trimmed) return null;

    try {
        const parsed = new URL(trimmed);
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
            return null;
        }
        return trimmed;
    } catch {
        return null;
    }
}

export function getAnivexaApiBaseUrl(): string {
    return (
        normalizeHttpBaseUrl(import.meta.env.VITE_ANIVEXA_API_BASE_URL) ??
        API_BASE_URL.replace(/\/+$/, "")
    );
}

export function getRememberedAnivexaProvider(): string | null {
    try {
        const value = localStorage.getItem(ANIVEXA_PROVIDER_STORAGE_KEY);
        return value && /^[a-z0-9-]+$/i.test(value) ? value.toLowerCase() : null;
    } catch {
        return null;
    }
}

export function rememberAnivexaProvider(provider: string): void {
    try {
        if (/^[a-z0-9-]+$/i.test(provider)) {
            localStorage.setItem(ANIVEXA_PROVIDER_STORAGE_KEY, provider.toLowerCase());
        }
    } catch {
        // Ignore storage errors (private browsing, quota).
    }
}
