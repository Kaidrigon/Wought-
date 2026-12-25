
import { apiFetch } from "../../api/api";

import {
    getApiError,
    getArray,
    getGenres,
    getMediaTitle,
    getNumber,
    getString,
    getYear,
    asRecord,
    normalizeImage,
} from "../catalogAdapterUtils";

import {
    getDetails as fetchDetails,
} from "../../api/detailsApi";

import type {
    CatalogMedia,
    CatalogSearchRequest,
    CatalogSearchResult,
    CatalogSource,
} from "../types";

import type {
    DetailsData,
} from "../../../types/details";

function normalizeTmdbMedia(
    value: unknown
): CatalogMedia | null {
    const record = asRecord(value);

    const id = getNumber(
        record,
        "tmdb_id",
        "id",
        "movie_id",
        "tv_id"
    );

    const title = getMediaTitle(record);

    const rawType = getString(
        record,
        "media_type",
        "type"
    );

    if (
        id === undefined ||
        !title ||
        (rawType !== "movie" && rawType !== "tv")
    ) {
        return null;
    }

    return {
        sourceId: "tmdb",
        sourceMediaId: String(id),
        mediaType: rawType,

        title,

        originalTitle: getString(
            record,
            "original_title",
            "original_name"
        ),

        description: getString(
            record,
            "description",
            "overview"
        ),

        poster: normalizeImage(
            record.poster_link ??
            record.poster_url ??
            record.poster_path ??
            record.poster
        ),

        backdrop: normalizeImage(
            record.backdrop_link ??
            record.backdrop_url ??
            record.backdrop_path ??
            record.backdrop
        ),

        releaseYear: getYear(
            record,
            "release_date",
            "first_air_date",
            "release_year",
            "year"
        ),

        genres: getGenres(record.genres),

        rating: getNumber(
            record,
            "vote_average",
            "rating"
        ),

        externalIds: {
            tmdbId: id,
            imdbId: getString(record, "imdb_id"),
        },
    };
}

function normalizeTmdbDetails(
    details: DetailsData,
    mediaType: "movie" | "tv",
    requestedId: number
): CatalogMedia {
    const record = details as unknown as Record<
        string,
        unknown
    >;

    const id = getNumber(
        record,
        "tmdb_id",
        "id"
    ) ?? requestedId;

    return {
        sourceId: "tmdb",
        sourceMediaId: String(id),
        mediaType,

        title: getMediaTitle(record) ?? "Untitled",

        originalTitle: getString(
            record,
            "original_title",
            "original_name"
        ),

        description: getString(
            record,
            "description",
            "overview"
        ),

        poster: normalizeImage(
            record.poster_link
        ),

        backdrop: normalizeImage(
            record.backdrop_link
        ),

        releaseYear: getYear(
            record,
            "release_date",
            "first_air_date",
            "release_year"
        ),

        genres: getGenres(record.genres),

        rating: getNumber(
            record,
            "vote_average",
            "rating"
        ),

        externalIds: {
            tmdbId: id,
            imdbId: getString(record, "imdb_id"),
        },
    };
}

export const tmdbSource: CatalogSource = {
    id: "tmdb",
    name: "TMDB",

    async search(
        request: CatalogSearchRequest
    ): Promise<CatalogSearchResult> {
        if (request.mediaType === "anime") {
            return {
                sourceId: "tmdb",
                results: [],
                page: request.page ?? 1,
                hasNextPage: false,
            };
        }

        const params = new URLSearchParams({
            title: request.query,
        });

        if (request.page) {
            params.set("page", String(request.page));
        }

        const response = await apiFetch(
            `/search?${params.toString()}`
        );

        if (!response.ok) {
            const errorData = await response
                .json()
                .catch(() => null);

            throw new Error(
                getApiError(
                    errorData,
                    "TMDB search failed."
                )
            );
        }

        const payload: unknown = await response.json();

        const results = getArray(payload)
            .map(normalizeTmdbMedia)
            .filter(
                (item): item is CatalogMedia =>
                    item !== null
            )
            .filter((item) =>
                !request.mediaType ||
                item.mediaType === request.mediaType
            );

        const payloadRecord = asRecord(payload);

        const currentPage = getNumber(
            payloadRecord,
            "page"
        ) ?? request.page ?? 1;

        const totalPages = getNumber(
            payloadRecord,
            "total_pages"
        );

        return {
            sourceId: "tmdb",
            results,
            page: currentPage,
            hasNextPage:
                totalPages !== undefined
                    ? currentPage < totalPages
                    : undefined,
        };
    },

    async getDetails(request): Promise<CatalogMedia | null> {
        if (
            request.mediaType !== "movie" &&
            request.mediaType !== "tv"
        ) {
            return null;
        }

        const id = Number(request.sourceMediaId);

        if (!Number.isFinite(id)) {
            throw new Error("Invalid TMDB content ID.");
        }

        const details = await fetchDetails(
            request.mediaType,
            id
        );

        return normalizeTmdbDetails(
            details,
            request.mediaType,
            id
        );
    },
};
