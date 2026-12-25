
import { apiFetch } from "../../api/api";

import {
    asRecord,
    getApiError,
    getArray,
    getGenres,
    getMediaTitle,
    getNestedString,
    getNumber,
    getString,
    getYear,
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

function normalizeAniListMedia(
    value: unknown
): CatalogMedia | null {
    const record = asRecord(value);

    const id = getNumber(
        record,
        "anilist_id",
        "id"
    );

    const title = getMediaTitle(record);

    if (id === undefined || !title) {
        return null;
    }

    const titleRecord = asRecord(record.title);

    return {
        sourceId: "anilist",
        sourceMediaId: String(id),
        mediaType: "anime",

        title,

        originalTitle:
            getString(
                record,
                "original_title",
                "originalTitle"
            ) ??
            getString(titleRecord, "romaji", "native"),

        description: getString(
            record,
            "description",
            "overview"
        ),

        poster: normalizeImage(
            getNestedString(
                record.coverImage,
                "extraLarge",
                "large"
            ) ??
            getString(
                record,
                "cover_image",
                "poster_link",
                "poster"
            )
        ),

        backdrop: normalizeImage(
            getString(
                record,
                "bannerImage",
                "banner_image",
                "backdrop_link"
            )
        ),

        releaseYear: getYear(
            record,
            "startDate",
            "release_year",
            "year"
        ),

        genres: getGenres(record.genres),

        rating: getNumber(
            record,
            "averageScore",
            "rating"
        ),

        externalIds: {
            anilistId: id,
        },
    };
}

function normalizeAniListDetails(
    details: DetailsData,
    requestedId: number
): CatalogMedia {
    const record = details as unknown as Record<
        string,
        unknown
    >;

    const id = getNumber(
        record,
        "anilist_id",
        "id"
    ) ?? requestedId;

    const titleRecord = asRecord(record.title);

    return {
        sourceId: "anilist",
        sourceMediaId: String(id),
        mediaType: "anime",

        title: getMediaTitle(record) ?? "Untitled",

        originalTitle:
            getString(
                record,
                "original_title",
                "originalTitle"
            ) ??
            getString(titleRecord, "romaji", "native"),

        description: getString(
            record,
            "description",
            "overview"
        ),

        poster: normalizeImage(
            getString(
                record,
                "poster_link",
                "cover_image",
                "poster"
            ) ??
            getNestedString(
                record.coverImage,
                "extraLarge",
                "large"
            )
        ),

        backdrop: normalizeImage(
            getString(
                record,
                "banner_link",
                "bannerImage",
                "banner_image",
                "backdrop_link"
            )
        ),

        releaseYear: getYear(
            record,
            "startDate",
            "release_year",
            "year"
        ),

        genres: getGenres(record.genres),

        rating: getNumber(
            record,
            "averageScore",
            "rating"
        ),

        externalIds: {
            anilistId: id,
        },
    };
}

export const anilistSource: CatalogSource = {
    id: "anilist",
    name: "AniList",

    async search(
        request: CatalogSearchRequest
    ): Promise<CatalogSearchResult> {
        if (
            request.mediaType &&
            request.mediaType !== "anime"
        ) {
            return {
                sourceId: "anilist",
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
            `/search/anime?${params.toString()}`
        );

        if (!response.ok) {
            const errorData = await response
                .json()
                .catch(() => null);

            throw new Error(
                getApiError(
                    errorData,
                    "AniList search failed."
                )
            );
        }

        const payload: unknown = await response.json();

        const results = getArray(payload)
            .map(normalizeAniListMedia)
            .filter(
                (item): item is CatalogMedia =>
                    item !== null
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
            sourceId: "anilist",
            results,
            page: currentPage,
            hasNextPage:
                totalPages !== undefined
                    ? currentPage < totalPages
                    : undefined,
        };
    },

    async getDetails(request): Promise<CatalogMedia | null> {
        if (request.mediaType !== "anime") {
            return null;
        }

        const id = Number(request.sourceMediaId);

        if (!Number.isFinite(id)) {
            throw new Error("Invalid AniList content ID.");
        }

        const details = await fetchDetails(
            "anime",
            id
        );

        return normalizeAniListDetails(
            details,
            id
        );
    },
};
