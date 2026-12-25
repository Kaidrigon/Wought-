import { getDetails } from "../../api/detailsApi";
import {
    AnyFilmApiError,
    getProviderDetails,
    getProviderEpisodes,
    getProviderStreams,
    searchProviderMedia,
} from "./api";
import {
    normalizeStreamSource,
    pickBestMediaMatch,
} from "./providerAdapter";
import type {
    AnyFilmEpisodeItem,
    AnyFilmMediaDetails,
    AnyFilmMediaType,
    AnyFilmPlaybackSource,
    AnyFilmResolvedEpisode,
} from "./types";

const CASTLE_PROVIDER_ID = "castle";
const MAX_MATCH_CACHE_ENTRIES = 100;

type CachedMatch = {
    externalId: string;
    title: string;
    mediaType: AnyFilmMediaType;
};

const castleMatchCache = new Map<string, CachedMatch>();

function rememberMatch(key: string, match: CachedMatch): void {
    if (castleMatchCache.size >= MAX_MATCH_CACHE_ENTRIES) {
        const oldestKey = castleMatchCache.keys().next().value;
        if (oldestKey !== undefined) {
            castleMatchCache.delete(oldestKey);
        }
    }
    castleMatchCache.set(key, match);
}

function extractYearFromDate(value?: string | null): number | null {
    if (!value) return null;
    const match = value.match(/^(\d{4})/);
    if (!match) return null;
    const year = Number(match[1]);
    return Number.isInteger(year) && year > 1880 && year < 2100 ? year : null;
}

async function resolveCastleMatch(options: {
    cacheKey: string;
    titles: string[];
    year: number | null;
    expectedMediaType: AnyFilmMediaType;
    allowTypeFallback?: AnyFilmMediaType[];
    signal?: AbortSignal;
}): Promise<CachedMatch> {
    const cached = castleMatchCache.get(options.cacheKey);
    if (cached) {
        return cached;
    }

    const queries = Array.from(
        new Set(options.titles.map((t) => t.trim()).filter(Boolean))
    );
    if (queries.length === 0) {
        throw new AnyFilmApiError(
            "Upstream metadata gave no title to search.",
            404,
            "missing_title"
        );
    }

    for (const query of queries) {
        const search = await searchProviderMedia(
            CASTLE_PROVIDER_ID,
            query,
            1,
            options.signal
        );
        const match = pickBestMediaMatch(search.results, queries, options.year, {
            expectedMediaType: options.expectedMediaType,
            allowTypeFallback: options.allowTypeFallback,
            minScore: 60,
            rejectAmbiguous: true,
        });
        if (match) {
            const resolved: CachedMatch = {
                externalId: match.external_id,
                title: match.title,
                mediaType: match.media_type,
            };
            rememberMatch(options.cacheKey, resolved);
            return resolved;
        }
    }

    throw new AnyFilmApiError(
        "Castle didn't return a reliable match for this title.",
        404,
        "castle_match_not_found"
    );
}

async function fetchPrimaryCastleStream(options: {
    match: CachedMatch;
    season: number;
    episode: number;
    language?: string;
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    const response = await getProviderStreams(CASTLE_PROVIDER_ID, {
        id: options.match.externalId,
        season: options.season,
        episode: options.episode,
        language:
            options.language === "sub" || options.language === "dub"
                ? options.language
                : undefined,
        signal: options.signal,
    });

    const normalizedSources = response.sources
        .map((source) =>
            normalizeStreamSource(source, response.subtitles, response.skip)
        )
        .filter((source): source is AnyFilmPlaybackSource => source !== null)
        .filter((source) => source.streamType === "hls");

    if (normalizedSources.length === 0) {
        throw new AnyFilmApiError(
            "Castle returned no playable full stream for this entry.",
            404,
            "castle_stream_unavailable"
        );
    }

    return {
        providerId: CASTLE_PROVIDER_ID,
        externalId: options.match.externalId,
        matchedTitle: options.match.title,
        season: options.season,
        episode: options.episode,
        language:
            normalizedSources[0].language ??
            options.language ??
            "default",
        selectedSource: normalizedSources[0],
        sources: normalizedSources,
    };
}

export async function resolveCastleAnimeEpisode(options: {
    anilistId: number;
    season?: number;
    episode: number;
    language: "sub" | "dub";
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    const details = await getDetails("anime", options.anilistId);
    if (options.signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
    }

    const isAnimeMovie = details.format?.toUpperCase() === "MOVIE";
    const expectedType: AnyFilmMediaType = isAnimeMovie ? "movie" : "anime";
    const fallbackTypes: AnyFilmMediaType[] = isAnimeMovie ? ["anime"] : ["tv"];

    const match = await resolveCastleMatch({
        cacheKey: `anime:${options.anilistId}`,
        titles: [details.title, details.romaji_title ?? ""].filter(Boolean),
        year: details.year ?? extractYearFromDate(details.release_date),
        expectedMediaType: expectedType,
        allowTypeFallback: fallbackTypes,
        signal: options.signal,
    });

    return fetchPrimaryCastleStream({
        match,
        season: isAnimeMovie ? 1 : (options.season ?? 1),
        episode: isAnimeMovie ? 1 : options.episode,
        language: options.language,
        signal: options.signal,
    });
}

export async function resolveCastleCinemaTitle(options: {
    tmdbId: number;
    mediaType: "movie" | "tv";
    title?: string | null;
    year?: number | null;
    season?: number;
    episode?: number;
    language?: "sub" | "dub";
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    let title = options.title?.trim() || "";
    let year = options.year ?? null;

    if (!title) {
        const details = await getDetails(options.mediaType, options.tmdbId);
        if (options.signal?.aborted) {
            throw new DOMException("Aborted", "AbortError");
        }
        title = details.title?.trim() || "";
        year =
            year ??
            details.year ??
            extractYearFromDate(details.release_date || details.first_air_date);
    }

    const match = await resolveCastleMatch({
        cacheKey: `${options.mediaType}:${options.tmdbId}`,
        titles: [title].filter(Boolean),
        year,
        expectedMediaType: options.mediaType,
        signal: options.signal,
    });

    return fetchPrimaryCastleStream({
        match,
        season: options.mediaType === "tv" ? (options.season ?? 1) : 1,
        episode: options.mediaType === "tv" ? (options.episode ?? 1) : 1,
        language: options.language,
        signal: options.signal,
    });
}

export async function getCastleDetails(
    castleId: string,
    signal?: AbortSignal
): Promise<AnyFilmMediaDetails> {
    return getProviderDetails(CASTLE_PROVIDER_ID, castleId, signal);
}

export async function getCastleEpisodes(
    castleId: string,
    season = 1,
    signal?: AbortSignal
): Promise<AnyFilmEpisodeItem[]> {
    const resp = await getProviderEpisodes(CASTLE_PROVIDER_ID, castleId, season, signal);
    return resp.episodes;
}

export function clearCastleMatchCache(): void {
    castleMatchCache.clear();
}
