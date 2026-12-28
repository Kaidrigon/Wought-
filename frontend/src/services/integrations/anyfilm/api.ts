import { apiFetch } from "../../api/api";
import { getAuthToken } from "../../../platform";
import {
    ANYFILM_NAMESPACE,
    getAnyFilmApiBaseUrl,
    hasAnyFilmBaseUrlOverride,
} from "./config";
import type {
    AnyFilmEpisodesResponse,
    AnyFilmErrorPayload,
    AnyFilmMediaDetails,
    AnyFilmProviderHealthStatus,
    AnyFilmSearchResponse,
    AnyFilmStatusResponse,
    AnyFilmStreamsResponse,
} from "./types";

export class AnyFilmApiError extends Error {
    readonly status: number;
    readonly code: string;

    constructor(message: string, status: number, code = "anyfilm_error") {
        super(message);
        this.name = "AnyFilmApiError";
        this.status = status;
        this.code = code;
    }
}

async function anyfilmFetch(
    endpoint: string,
    options: RequestInit = {}
): Promise<Response> {
    if (!hasAnyFilmBaseUrlOverride()) {
        return apiFetch(endpoint, options);
    }

    const token = getAuthToken();
    const baseUrl = getAnyFilmApiBaseUrl();

    return fetch(`${baseUrl}${endpoint}`, {
        ...options,
        headers: {
            ...(options.headers ?? {}),
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
    });
}

async function parseJsonOrThrow<T>(response: Response): Promise<T> {
    if (response.ok) {
        return (await response.json()) as T;
    }

    const payload = (await response.json().catch(() => null)) as
        | AnyFilmErrorPayload
        | { detail?: AnyFilmErrorPayload | string }
        | null;

    let message = `Signal dropped (${response.status}).`;
    let code = "anyfilm_error";

    if (payload && typeof payload === "object") {
        if ("message" in payload && typeof payload.message === "string") {
            message = payload.message;
        }
        if ("error" in payload && typeof payload.error === "string") {
            code = payload.error;
        }
        if ("detail" in payload && payload.detail) {
            if (typeof payload.detail === "string") {
                message = payload.detail;
            } else if (typeof payload.detail === "object") {
                if (typeof payload.detail.message === "string") {
                    message = payload.detail.message;
                }
                if (typeof payload.detail.error === "string") {
                    code = payload.detail.error;
                }
            }
        }
    }

    throw new AnyFilmApiError(message, response.status, code);
}

export async function getAnyFilmStatus(
    signal?: AbortSignal
): Promise<AnyFilmStatusResponse> {
    const response = await anyfilmFetch(`${ANYFILM_NAMESPACE}/status`, { signal });
    return parseJsonOrThrow<AnyFilmStatusResponse>(response);
}

export async function getProviderHealth(
    providerId: string,
    signal?: AbortSignal
): Promise<AnyFilmProviderHealthStatus> {
    const response = await anyfilmFetch(
        `${ANYFILM_NAMESPACE}/providers/${encodeURIComponent(providerId)}/health`,
        { signal }
    );
    return parseJsonOrThrow<AnyFilmProviderHealthStatus>(response);
}

export async function searchProviderMedia(
    providerId: string,
    query: string,
    page = 1,
    signal?: AbortSignal
): Promise<AnyFilmSearchResponse> {
    const params = new URLSearchParams({
        q: query,
        page: String(page),
    });
    const response = await anyfilmFetch(
        `${ANYFILM_NAMESPACE}/providers/${encodeURIComponent(providerId)}/search?${params.toString()}`,
        { signal }
    );
    return parseJsonOrThrow<AnyFilmSearchResponse>(response);
}

export async function getProviderDetails(
    providerId: string,
    mediaId: string,
    signal?: AbortSignal
): Promise<AnyFilmMediaDetails> {
    const response = await anyfilmFetch(
        `${ANYFILM_NAMESPACE}/providers/${encodeURIComponent(providerId)}/details/${encodeURIComponent(mediaId)}`,
        { signal }
    );
    return parseJsonOrThrow<AnyFilmMediaDetails>(response);
}

export async function getProviderEpisodes(
    providerId: string,
    mediaId: string,
    season?: number,
    signal?: AbortSignal
): Promise<AnyFilmEpisodesResponse> {
    const params = new URLSearchParams();
    if (typeof season === "number") {
        params.set("season", String(season));
    }
    const qs = params.toString();
    const response = await anyfilmFetch(
        `${ANYFILM_NAMESPACE}/providers/${encodeURIComponent(providerId)}/episodes/${encodeURIComponent(mediaId)}${qs ? `?${qs}` : ""}`,
        { signal }
    );
    return parseJsonOrThrow<AnyFilmEpisodesResponse>(response);
}

export async function getProviderStreams(
    providerId: string,
    options: {
        id: string;
        episode: number;
        season?: number;
        language?: "sub" | "dub";
        serverId?: string;
        signal?: AbortSignal;
    }
): Promise<AnyFilmStreamsResponse> {
    const params = new URLSearchParams({
        id: options.id,
        episode: String(options.episode),
    });
    if (typeof options.season === "number") {
        params.set("season", String(options.season));
    }
    if (options.language) {
        params.set("language", options.language);
    }
    if (options.serverId) {
        params.set("server_id", options.serverId);
    }

    const response = await anyfilmFetch(
        `${ANYFILM_NAMESPACE}/providers/${encodeURIComponent(providerId)}/streams?${params.toString()}`,
        { signal: options.signal }
    );
    return parseJsonOrThrow<AnyFilmStreamsResponse>(response);
}
