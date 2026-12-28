import { getDeviceCapabilities } from "./capabilities.ts";
import { getCurrentPlatform } from "./platform.ts";
import type { PlatformConfig, PlatformId } from "./platformTypes.ts";

/**
 * Existing production API URL preserved as the default fallback for the web app.
 * Override per environment via `VITE_API_BASE_URL` (public URL only; never secrets).
 */
export const DEFAULT_API_BASE_URL = "https://wought.onrender.com";

function readViteApiBaseUrl(): string | undefined {
    try {
        const meta = import.meta as ImportMeta & {
            env?: Record<string, string | undefined>;
        };
        return meta.env?.VITE_API_BASE_URL;
    } catch {
        return undefined;
    }
}

/**
 * Validates and normalizes an API base URL, falling back to `fallback` when
 * missing, empty, or not an http(s) URL.
 */
export function resolveApiBaseUrl(
    rawUrl?: string | null,
    fallback: string = DEFAULT_API_BASE_URL
): string {
    const cleanFallback = fallback.trim().replace(/\/+$/, "");
    if (!rawUrl || typeof rawUrl !== "string") {
        return cleanFallback;
    }

    const trimmed = rawUrl.trim().replace(/\/+$/, "");
    if (!trimmed) {
        return cleanFallback;
    }

    try {
        const parsed = new URL(trimmed);
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
            return cleanFallback;
        }
        return trimmed;
    } catch {
        return cleanFallback;
    }
}

export function getApiBaseUrl(overrideRawUrl?: string | null): string {
    const raw = overrideRawUrl !== undefined ? overrideRawUrl : readViteApiBaseUrl();
    return resolveApiBaseUrl(raw, DEFAULT_API_BASE_URL);
}

export function buildApiUrl(endpoint: string, baseUrl: string = getApiBaseUrl()): string {
    const normalizedBase = resolveApiBaseUrl(baseUrl, DEFAULT_API_BASE_URL);
    if (!endpoint) {
        return normalizedBase;
    }
    if (endpoint.startsWith("/")) {
        return `${normalizedBase}${endpoint}`;
    }
    return `${normalizedBase}/${endpoint}`;
}

export function getPlatformConfig(overrides?: {
    platform?: PlatformId;
    apiBaseUrl?: string | null;
}): PlatformConfig {
    const platform = overrides?.platform ?? getCurrentPlatform();
    const rawEnv = overrides?.apiBaseUrl !== undefined
        ? overrides.apiBaseUrl
        : readViteApiBaseUrl();
    const apiBaseUrl = resolveApiBaseUrl(rawEnv, DEFAULT_API_BASE_URL);

    return {
        platform,
        apiBaseUrl,
        isProductionDefaultApi: apiBaseUrl === DEFAULT_API_BASE_URL,
        capabilities: getDeviceCapabilities(platform),
    };
}
