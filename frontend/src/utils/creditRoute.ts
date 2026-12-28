/**
 * Resolves a person credit card click to a valid existing route in AppContent.
 *
 * Route map (verified in AppContent.tsx):
 * - Anime: `/anime/movie/:id` or `/anime/tv/:id` (note: `/anime/anime/:id` does NOT exist)
 * - Cinema: `/cinema/movie/:id` or `/cinema/tv/:id`
 *
 * Returns `null` when the credit ID or media type cannot safely map to an existing route.
 */
export function resolvePersonCreditRoute(
    creditId: number,
    mediaType: string | null | undefined,
    isAnime: boolean
): string | null {
    if (!Number.isInteger(creditId) || creditId <= 0) {
        return null;
    }

    const normalizedType = (mediaType ?? "").trim().toLowerCase();

    if (isAnime) {
        if (normalizedType === "movie") {
            return `/anime/movie/${creditId}`;
        }
        if (normalizedType === "tv" || normalizedType === "anime") {
            return `/anime/tv/${creditId}`;
        }
        return null;
    }

    if (normalizedType === "tv") {
        return `/cinema/tv/${creditId}`;
    }
    if (normalizedType === "movie") {
        return `/cinema/movie/${creditId}`;
    }
    return null;
}
