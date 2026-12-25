import { getDetails } from "../../api/detailsApi";
import {
    AnyFilmApiError,
    getProviderDetails,
    getProviderEpisodes,
    getProviderStreams,
    searchProviderMedia,
} from "./api";
import { resolveMovieBoxProxyUrl } from "./config";
import { pickBestMediaMatch } from "./providerAdapter";
import type {
    AnyFilmEpisodeItem,
    AnyFilmMediaDetails,
    AnyFilmMediaType,
    AnyFilmPlaybackSource,
    AnyFilmResolvedEpisode,
    AnyFilmStreamSource,
} from "./types";

const MOVIEBOX_PROVIDER_ID = "moviebox";
const MAX_MATCH_CACHE_ENTRIES = 100;

type CachedMatch = {
    externalId: string;
    title: string;
    mediaType: AnyFilmMediaType;
};

const movieboxMatchCache = new Map<string, CachedMatch>();

function rememberMatch(key: string, match: CachedMatch): void {
    if (movieboxMatchCache.size >= MAX_MATCH_CACHE_ENTRIES) {
        const oldestKey = movieboxMatchCache.keys().next().value;
        if (oldestKey !== undefined) {
            movieboxMatchCache.delete(oldestKey);
        }
    }
    movieboxMatchCache.set(key, match);
}

function extractYearFromDate(value?: string | null): number | null {
    if (!value) return null;
    const match = value.match(/^(\d{4})/);
    if (!match) return null;
    const year = Number(match[1]);
    return Number.isInteger(year) && year > 1880 && year < 2100 ? year : null;
}

function normalizeMovieBoxSources(rawSources: AnyFilmStreamSource[]): AnyFilmPlaybackSource[] {
    const seenUrls = new Set<string>();
    const seenQualities = new Set<string>();
    const normalized: AnyFilmPlaybackSource[] = [];

    for (const src of rawSources) {
        if (src.stream_type !== "mp4") continue;
        const streamUrl = resolveMovieBoxProxyUrl(src.stream_url);
        if (!streamUrl || seenUrls.has(streamUrl)) continue;

        const qualityKey = (src.quality || "").trim().toLowerCase();
        if (qualityKey && seenQualities.has(qualityKey)) continue;

        seenUrls.add(streamUrl);
        if (qualityKey) seenQualities.add(qualityKey);

        normalized.push({
            sourceId: src.source_id,
            providerId: src.provider_id,
            serverName: src.server_name,
            streamUrl,
            streamType: "mp4",
            quality: src.quality,
            language: src.language,
            audioTracks: [],
            subtitles: [],
            skip: null,
            expiresAt: src.expires_at,
        });
    }

    return normalized;
}

async function resolveMovieBoxMatch(options: {
    cacheKey: string;
    titles: string[];
    year: number | null;
    expectedMediaType: AnyFilmMediaType;
    minScore: number;
    signal?: AbortSignal;
}): Promise<CachedMatch> {
    const cached = movieboxMatchCache.get(options.cacheKey);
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
            MOVIEBOX_PROVIDER_ID,
            query,
            1,
            options.signal
        );
        const match = pickBestMediaMatch(search.results, queries, options.year, {
            expectedMediaType: options.expectedMediaType,
            minScore: options.minScore,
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
        "MovieBox didn't return a reliable match for this title.",
        404,
        "moviebox_match_not_found"
    );
}

async function fetchMovieBoxMp4Streams(options: {
    match: CachedMatch;
    season: number;
    episode: number;
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    const response = await getProviderStreams(MOVIEBOX_PROVIDER_ID, {
        id: options.match.externalId,
        season: options.season,
        episode: options.episode,
        signal: options.signal,
    });

    const sources = normalizeMovieBoxSources(response.sources);
    if (sources.length === 0) {
        throw new AnyFilmApiError(
            "MovieBox returned no playable MP4 stream for this entry.",
            404,
            "moviebox_stream_unavailable"
        );
    }

    return {
        providerId: MOVIEBOX_PROVIDER_ID,
        externalId: options.match.externalId,
        matchedTitle: options.match.title,
        season: options.season,
        episode: options.episode,
        language: "default",
        selectedSource: sources[0],
        sources,
    };
}

export async function resolveMovieBoxCinemaTitle(options: {
    tmdbId: number;
    mediaType: "movie" | "tv";
    title?: string | null;
    year?: number | null;
    season?: number;
    episode?: number;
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

    const match = await resolveMovieBoxMatch({
        cacheKey: `${options.mediaType}:${options.tmdbId}`,
        titles: [title].filter(Boolean),
        year,
        expectedMediaType: options.mediaType,
        minScore: 60,
        signal: options.signal,
    });

    return fetchMovieBoxMp4Streams({
        match,
        season: options.mediaType === "tv" ? (options.season ?? 1) : 0,
        episode: options.mediaType === "tv" ? (options.episode ?? 1) : 0,
        signal: options.signal,
    });
}

/**
 * MovieBox stores anime under movie/tv subject types (`subjectType` 1 or 2)
 * without explicit sub/dub tags. Matches conservatively using title + year.
 */
export async function resolveMovieBoxAnimeEpisode(options: {
    anilistId: number;
    season?: number;
    episode: number;
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    const details = await getDetails("anime", options.anilistId);
    if (options.signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
    }

    const isAnimeMovie = details.format?.toUpperCase() === "MOVIE";
    const expectedType: AnyFilmMediaType = isAnimeMovie ? "movie" : "tv";

    const match = await resolveMovieBoxMatch({
        cacheKey: `anime:${options.anilistId}`,
        titles: [details.title, details.romaji_title ?? ""].filter(Boolean),
        year: details.year ?? extractYearFromDate(details.release_date),
        expectedMediaType: expectedType,
        minScore: 70,
        signal: options.signal,
    });

    return fetchMovieBoxMp4Streams({
        match,
        season: isAnimeMovie ? 0 : (options.season ?? 1),
        episode: isAnimeMovie ? 0 : options.episode,
        signal: options.signal,
    });
}

export async function getMovieBoxDetails(
    subjectId: string,
    signal?: AbortSignal
): Promise<AnyFilmMediaDetails> {
    return getProviderDetails(MOVIEBOX_PROVIDER_ID, subjectId, signal);
}

export async function getMovieBoxEpisodes(
    subjectId: string,
    season = 1,
    signal?: AbortSignal
): Promise<AnyFilmEpisodeItem[]> {
    const resp = await getProviderEpisodes(MOVIEBOX_PROVIDER_ID, subjectId, season, signal);
    return resp.episodes;
}

export function clearMovieBoxMatchCache(): void {
    movieboxMatchCache.clear();
}
