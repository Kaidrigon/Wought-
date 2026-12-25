

export type CatalogSourceId =
    | "tmdb"
    | "anilist"
    | "meowtv"
    | "meowverse"
    | "meowtoon"
    | "xon";


export type CatalogMediaType =
    | "movie"
    | "tv"
    | "anime";

export type CatalogEpisode = {
    id: string;

    sourceId: CatalogSourceId;

    seasonNumber: number;
    episodeNumber: number;

    title?: string | null;
    description?: string | null;

    thumbnail?: string | null;

    duration?: number | null;

    airDate?: string | null;
};

export type CatalogSeason = {
    seasonNumber: number;

    name?: string | null;

    episodes: CatalogEpisode[];
};

export type CatalogMedia = {
    sourceId: CatalogSourceId;

    sourceMediaId: string;

    mediaType: CatalogMediaType;

    title: string;

    originalTitle?: string | null;

    description?: string | null;

    poster?: string | null;
    backdrop?: string | null;

    releaseYear?: number | null;

    genres?: string[];

    rating?: number | null;

    externalIds?: {
        tmdbId?: number | null;
        imdbId?: string | null;
        anilistId?: number | null;
    };

    seasons?: CatalogSeason[];
};

export type CatalogSearchRequest = {
    query: string;

    mediaType?: CatalogMediaType;

    page?: number;
};

export type CatalogSearchResult = {
    sourceId: CatalogSourceId;

    results: CatalogMedia[];

    page?: number;

    hasNextPage?: boolean;
};

export type CatalogDetailsRequest = {
    sourceMediaId: string;

    mediaType: CatalogMediaType;

    includeEpisodes?: boolean;
};

export interface CatalogSource {
    id: CatalogSourceId;

    name: string;

    search(
        request: CatalogSearchRequest
    ): Promise<CatalogSearchResult>;

    getDetails(
        request: CatalogDetailsRequest
    ): Promise<CatalogMedia | null>;
}
