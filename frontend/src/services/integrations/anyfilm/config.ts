import { API_BASE_URL } from "../../api/api";

export const ANYFILM_NAMESPACE = "/integrations/anyfilm";
export const ANYFILM_PROXY_PREFIX = `${ANYFILM_NAMESPACE}/proxy/`;
export const MOVIEBOX_PROXY_PREFIX = `${ANYFILM_PROXY_PREFIX}moviebox/`;

/**
 * Strictly opt-in feature flag for AniFam in the Anime watch page.
 * Defaults to false everywhere — enable only via local env (VITE_ENABLE_ANIFAM=true).
 */
export function isAnyFilmAniFamEnabled(): boolean {
    return import.meta.env.VITE_ENABLE_ANIFAM === "true";
}

/**
 * Strictly opt-in feature flag for Castle in Anime and Cinema watch pages.
 * Defaults to false everywhere — enable only via local env (VITE_ENABLE_CASTLE=true).
 */
export function isAnyFilmCastleEnabled(): boolean {
    return import.meta.env.VITE_ENABLE_CASTLE === "true";
}

/**
 * Strictly opt-in feature flag for MovieBox MP4 playback in Anime and Cinema watch pages.
 * Defaults to false everywhere — enable only via local env (VITE_ENABLE_MOVIEBOX=true).
 */
export function isAnyFilmMovieBoxEnabled(): boolean {
    return import.meta.env.VITE_ENABLE_MOVIEBOX === "true";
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

/**
 * Returns the explicit local-dev backend override if configured,
 * otherwise falls back to Wought+'s standard API_BASE_URL.
 */
export function getAnyFilmApiBaseUrl(): string {
    return (
        normalizeHttpBaseUrl(import.meta.env.VITE_ANYFILM_API_BASE_URL) ??
        API_BASE_URL.replace(/\/+$/, "")
    );
}

/**
 * True when requests should bypass apiFetch's hardcoded base URL
 * because VITE_ANYFILM_API_BASE_URL points to a separate local backend.
 */
export function hasAnyFilmBaseUrlOverride(): boolean {
    return normalizeHttpBaseUrl(import.meta.env.VITE_ANYFILM_API_BASE_URL) !== null;
}

/**
 * Validates and resolves an opaque backend proxy URL returned by AnyFilm.
 * Refuses any raw upstream CDN URL so the frontend never contacts providers directly.
 */
export function resolveAnyFilmProxyUrl(proxyPath: string | null | undefined): string | null {
    if (!proxyPath || typeof proxyPath !== "string") {
        return null;
    }

    const trimmed = proxyPath.trim();
    if (!trimmed.startsWith(ANYFILM_PROXY_PREFIX)) {
        return null;
    }

    if (trimmed.includes("..") || trimmed.includes("\\")) {
        return null;
    }

    return `${getAnyFilmApiBaseUrl()}${trimmed}`;
}

/**
 * Validates and resolves an opaque MovieBox MP4 proxy URL strictly under
 * `/integrations/anyfilm/proxy/moviebox/`. Refuses HLS proxy routes and raw URLs.
 */
export function resolveMovieBoxProxyUrl(proxyPath: string | null | undefined): string | null {
    if (!proxyPath || typeof proxyPath !== "string") {
        return null;
    }

    const trimmed = proxyPath.trim();
    if (!trimmed.startsWith(MOVIEBOX_PROXY_PREFIX)) {
        return null;
    }

    if (trimmed.includes("..") || trimmed.includes("\\")) {
        return null;
    }

    return `${getAnyFilmApiBaseUrl()}${trimmed}`;
}
