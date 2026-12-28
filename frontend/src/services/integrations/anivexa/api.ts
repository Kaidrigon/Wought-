import { ANIVEXA_NAMESPACE, getAnivexaApiBaseUrl } from "./config";
import type {
    AnivexaAudioMode,
    AnivexaEpisodesResponse,
    AnivexaMapping,
    AnivexaProvidersResponse,
    AnivexaSingleProviderEpisodesResponse,
    AnivexaWatchResponse,
} from "./types";

export class AnivexaApiError extends Error {
    public readonly status: number;
    public readonly code: string;

    constructor(message: string, status: number, code = "anivexa_error") {
        super(message);
        this.name = "AnivexaApiError";
        this.status = status;
        this.code = code;
    }
}

async function fetchAnivexaJson<T>(
    path: string,
    signal?: AbortSignal
): Promise<T> {
    const url = `${getAnivexaApiBaseUrl()}${ANIVEXA_NAMESPACE}${path}`;
    const response = await fetch(url, {
        method: "GET",
        headers: {
            Accept: "application/json",
        },
        signal,
    });

    if (!response.ok) {
        let message = `Anivexa request failed (${response.status}).`;
        let code = "anivexa_error";
        try {
            const payload = (await response.json()) as {
                message?: string;
                error?: string;
            };
            if (typeof payload.message === "string" && payload.message.trim()) {
                message = payload.message.trim();
            }
            if (typeof payload.error === "string" && payload.error.trim()) {
                code = payload.error.trim();
            }
        } catch {
            // Keep default message on non-JSON error responses.
        }
        throw new AnivexaApiError(message, response.status, code);
    }

    return (await response.json()) as T;
}

export function fetchAnivexaProviders(
    signal?: AbortSignal
): Promise<AnivexaProvidersResponse> {
    return fetchAnivexaJson<AnivexaProvidersResponse>("/providers", signal);
}

export function fetchAnivexaMapping(
    anilistId: number,
    signal?: AbortSignal
): Promise<AnivexaMapping> {
    return fetchAnivexaJson<AnivexaMapping>(`/map/${anilistId}`, signal);
}

export function fetchAnivexaEpisodes(
    anilistId: number,
    options?: {
        providers?: string[];
        signal?: AbortSignal;
    }
): Promise<AnivexaEpisodesResponse> {
    const query =
        options?.providers && options.providers.length > 0
            ? `?providers=${encodeURIComponent(options.providers.join(","))}`
            : "";
    return fetchAnivexaJson<AnivexaEpisodesResponse>(
        `/episodes/${anilistId}${query}`,
        options?.signal
    );
}

export function fetchAnivexaProviderEpisodes(
    provider: string,
    anilistId: number,
    signal?: AbortSignal
): Promise<AnivexaSingleProviderEpisodesResponse> {
    return fetchAnivexaJson<AnivexaSingleProviderEpisodesResponse>(
        `/episodes/${encodeURIComponent(provider)}/${anilistId}`,
        signal
    );
}

export function fetchAnivexaWatch(options: {
    provider: string;
    anilistId: number;
    episodeId: string;
    audio: AnivexaAudioMode;
    signal?: AbortSignal;
}): Promise<AnivexaWatchResponse> {
    const path = `/watch/${encodeURIComponent(options.provider)}/${options.anilistId}/${encodeURIComponent(options.episodeId)}?audio=${encodeURIComponent(options.audio)}`;
    return fetchAnivexaJson<AnivexaWatchResponse>(path, options.signal);
}
