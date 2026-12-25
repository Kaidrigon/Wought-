import { getDetails } from "../../api/detailsApi";
import { AnyFilmApiError, getProviderStreams, searchProviderMedia } from "./api";
import {
    normalizeStreamSource,
    pickBestMediaMatch,
} from "./providerAdapter";
import type {
    AnyFilmPlaybackSource,
    AnyFilmResolvedEpisode,
} from "./types";

const ANIFAM_PROVIDER_ID = "anifam";
const MAX_MATCH_CACHE_ENTRIES = 100;

type CachedMatch = {
    externalId: string;
    title: string;
};

const anilistToAniFamCache = new Map<number, CachedMatch>();

function rememberMatch(anilistId: number, match: CachedMatch): void {
    if (anilistToAniFamCache.size >= MAX_MATCH_CACHE_ENTRIES) {
        const oldestKey = anilistToAniFamCache.keys().next().value;
        if (oldestKey !== undefined) {
            anilistToAniFamCache.delete(oldestKey);
        }
    }
    anilistToAniFamCache.set(anilistId, match);
}

/**
 * Phase 5 policy: expose only the live-verified primary AniFam HLS server.
 * Unverified backup servers (HD-1 / Vidstream-*) stay hidden until approved.
 */
function isVerifiedPrimaryAniFamSource(source: AnyFilmPlaybackSource): boolean {
    if (source.streamType !== "hls") {
        return false;
    }

    const id = source.sourceId.trim().toLowerCase();
    const server = source.serverName.trim().toLowerCase();
    return id === "anifam_anifam" || server === "anifam";
}

async function resolveAniFamMediaMatch(
    anilistId: number,
    signal?: AbortSignal
): Promise<CachedMatch> {
    const cached = anilistToAniFamCache.get(anilistId);
    if (cached) {
        return cached;
    }

    const details = await getDetails("anime", anilistId);
    if (signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
    }

    const candidateTitles = [details.title, details.romaji_title]
        .filter((value): value is string => Boolean(value && value.trim()))
        .map((value) => value.trim());

    if (candidateTitles.length === 0) {
        throw new AnyFilmApiError(
            "AniList left this title blank. Bold choice.",
            404,
            "missing_title"
        );
    }

    const uniqueQueries = Array.from(new Set(candidateTitles));

    for (const query of uniqueQueries) {
        const search = await searchProviderMedia(
            ANIFAM_PROVIDER_ID,
            query,
            1,
            signal
        );
        const match = pickBestMediaMatch(
            search.results,
            uniqueQueries,
            details.year
        );
        if (match) {
            const resolved: CachedMatch = {
                externalId: match.external_id,
                title: match.title,
            };
            rememberMatch(anilistId, resolved);
            return resolved;
        }
    }

    throw new AnyFilmApiError(
        "AniFam claims it has never heard of this title.",
        404,
        "anifam_match_not_found"
    );
}

export async function resolveAniFamEpisode(options: {
    anilistId: number;
    episode: number;
    language: "sub" | "dub";
    signal?: AbortSignal;
}): Promise<AnyFilmResolvedEpisode> {
    const match = await resolveAniFamMediaMatch(options.anilistId, options.signal);

    const response = await getProviderStreams(ANIFAM_PROVIDER_ID, {
        id: match.externalId,
        episode: options.episode,
        language: options.language,
        signal: options.signal,
    });

    const normalizedSources = response.sources
        .map((source) =>
            normalizeStreamSource(source, response.subtitles, response.skip)
        )
        .filter((source): source is AnyFilmPlaybackSource => source !== null)
        .filter(isVerifiedPrimaryAniFamSource);

    if (normalizedSources.length === 0) {
        throw new AnyFilmApiError(
            "Primary AniFam stream didn't turn up for this episode.",
            404,
            "anifam_primary_unavailable"
        );
    }

    return {
        providerId: ANIFAM_PROVIDER_ID,
        externalId: match.externalId,
        matchedTitle: match.title,
        episode: options.episode,
        language: options.language,
        selectedSource: normalizedSources[0],
        sources: normalizedSources,
    };
}

export function clearAniFamMatchCache(): void {
    anilistToAniFamCache.clear();
}
