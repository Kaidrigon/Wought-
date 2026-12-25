
import type {
    CatalogDetailsRequest,
    CatalogMedia,
    CatalogSearchRequest,
    CatalogSourceId,
} from "./types";

import {
    getCatalogSource,
    getRegisteredCatalogSources,
} from "./catalogRegistry";

import {
    groupCatalogResults,
    type CatalogMatchGroup,
} from "./catalogMatcher";

import {
    registerDefaultCatalogSources,
} from "./catalogSources";

export type CatalogSourceError = {
    sourceId: CatalogSourceId;
    message: string;
};

export type CatalogSearchResponse = {
    query: string;
    results: CatalogMedia[];
    groups: CatalogMatchGroup[];
    errors: CatalogSourceError[];
};

function getErrorMessage(error: unknown): string {
    if (error instanceof Error) {
        return error.message;
    }

    return "An unknown catalogue error occurred.";
}

export async function searchCatalogs(
    request: CatalogSearchRequest,
    sourceIds?: CatalogSourceId[]
): Promise<CatalogSearchResponse> {
    registerDefaultCatalogSources();

    const selectedSources = getRegisteredCatalogSources()
        .filter((source) =>
            !sourceIds || sourceIds.includes(source.id)
        );

    const settledResults = await Promise.allSettled(
        selectedSources.map((source) =>
            source.search(request)
        )
    );

    const results: CatalogMedia[] = [];
    const errors: CatalogSourceError[] = [];

    settledResults.forEach((result, index) => {
        const source = selectedSources[index];

        if (result.status === "fulfilled") {
            results.push(...result.value.results);
            return;
        }

        errors.push({
            sourceId: source.id,
            message: getErrorMessage(result.reason),
        });
    });

    return {
        query: request.query,
        results,
        groups: groupCatalogResults(results),
        errors,
    };
}

export async function getCatalogDetails(
    sourceId: CatalogSourceId,
    request: CatalogDetailsRequest
): Promise<CatalogMedia | null> {
    registerDefaultCatalogSources();

    const source = getCatalogSource(sourceId);

    if (!source) {
        throw new Error(
            `Catalogue source "${sourceId}" is not registered.`
        );
    }

    return source.getDetails(request);
}
