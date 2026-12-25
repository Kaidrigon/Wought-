
import type {
    CatalogMedia,
    CatalogMediaType,
} from "./types";

export type CatalogMatchReason =
    | "tmdb-id"
    | "imdb-id"
    | "anilist-id"
    | "title-and-year"
    | "title";

export type CatalogMatch = {
    matched: boolean;
    score: number;
    reason: CatalogMatchReason | null;
};

export type CatalogMatchGroup = {
    id: string;
    items: CatalogMedia[];
    matchScore: number;
    matchReason: CatalogMatchReason | null;
};

function normalizeTitle(value: string): string {
    return value
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase()
        .replace(/&/g, " and ")
        .replace(/[^a-z0-9]+/g, " ")
        .trim()
        .replace(/\s+/g, " ");
}

function getTitles(media: CatalogMedia): string[] {
    return [
        media.title,
        media.originalTitle,
    ]
        .filter(
            (title): title is string =>
                typeof title === "string" &&
                title.trim().length > 0
        )
        .map(normalizeTitle)
        .filter(Boolean);
}

function hasMatchingId(
    first: string | number | null | undefined,
    second: string | number | null | undefined
): boolean {
    if (
        first === undefined ||
        first === null ||
        second === undefined ||
        second === null
    ) {
        return false;
    }

    const a = String(first).trim().toLowerCase();
    const b = String(second).trim().toLowerCase();

    return a.length > 0 && a === b;
}

function hasConflictingExternalIds(
    first: CatalogMedia,
    second: CatalogMedia
): boolean {
    const firstIds = first.externalIds;
    const secondIds = second.externalIds;

    if (!firstIds || !secondIds) {
        return false;
    }

    const idKeys = [
        "tmdbId",
        "imdbId",
        "anilistId",
    ] as const;

    return idKeys.some((key) => {
        const a = firstIds[key];
        const b = secondIds[key];

        if (
            a === undefined ||
            a === null ||
            b === undefined ||
            b === null
        ) {
            return false;
        }

        return String(a).trim().toLowerCase() !==
            String(b).trim().toLowerCase();
    });
}

function hasCompatibleMediaType(
    first: CatalogMediaType,
    second: CatalogMediaType
): boolean {
    return first === second;
}

export function matchCatalogMedia(
    first: CatalogMedia,
    second: CatalogMedia
): CatalogMatch {
    if (first.sourceId === second.sourceId) {
        return {
            matched: false,
            score: 0,
            reason: null,
        };
    }

    if (
        !hasCompatibleMediaType(
            first.mediaType,
            second.mediaType
        )
    ) {
        return {
            matched: false,
            score: 0,
            reason: null,
        };
    }

    const firstIds = first.externalIds;
    const secondIds = second.externalIds;

    if (
        hasMatchingId(
            firstIds?.tmdbId,
            secondIds?.tmdbId
        )
    ) {
        return {
            matched: true,
            score: 100,
            reason: "tmdb-id",
        };
    }

    if (
        hasMatchingId(
            firstIds?.imdbId,
            secondIds?.imdbId
        )
    ) {
        return {
            matched: true,
            score: 100,
            reason: "imdb-id",
        };
    }

    if (
        hasMatchingId(
            firstIds?.anilistId,
            secondIds?.anilistId
        )
    ) {
        return {
            matched: true,
            score: 100,
            reason: "anilist-id",
        };
    }

    // Avoid merging records when their known IDs disagree.
    if (hasConflictingExternalIds(first, second)) {
        return {
            matched: false,
            score: 0,
            reason: null,
        };
    }

    const firstTitles = getTitles(first);
    const secondTitles = getTitles(second);

    const titleMatches = firstTitles.some((title) =>
        secondTitles.includes(title)
    );

    if (!titleMatches) {
        return {
            matched: false,
            score: 0,
            reason: null,
        };
    }

    const firstYear = first.releaseYear;
    const secondYear = second.releaseYear;

    if (
        firstYear !== undefined &&
        firstYear !== null &&
        secondYear !== undefined &&
        secondYear !== null
    ) {
        if (firstYear !== secondYear) {
            return {
                matched: false,
                score: 0,
                reason: null,
            };
        }

        return {
            matched: true,
            score: 95,
            reason: "title-and-year",
        };
    }

    return {
        matched: true,
        score: 75,
        reason: "title",
    };
}

export function groupCatalogResults(
    items: CatalogMedia[]
): CatalogMatchGroup[] {
    const groups: CatalogMatchGroup[] = [];

    for (const item of items) {
        let bestGroup: CatalogMatchGroup | null = null;
        let bestMatch: CatalogMatch | null = null;

        for (const group of groups) {
            for (const existingItem of group.items) {
                const match = matchCatalogMedia(
                    item,
                    existingItem
                );

                if (
                    match.matched &&
                    (!bestMatch || match.score > bestMatch.score)
                ) {
                    bestGroup = group;
                    bestMatch = match;
                }
            }
        }

        if (bestGroup && bestMatch) {
            bestGroup.items.push(item);

            if (bestMatch.score > bestGroup.matchScore) {
                bestGroup.matchScore = bestMatch.score;
                bestGroup.matchReason = bestMatch.reason;
            }

            continue;
        }

        groups.push({
            id: `${item.sourceId}:${item.sourceMediaId}`,
            items: [item],
            matchScore: 0,
            matchReason: null,
        });
    }

    return groups;
}
