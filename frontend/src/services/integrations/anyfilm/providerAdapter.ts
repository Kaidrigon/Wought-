import { resolveAnyFilmProxyUrl } from "./config";
import type {
    AnyFilmMediaItem,
    AnyFilmMediaType,
    AnyFilmNormalizedSkip,
    AnyFilmNormalizedSubtitle,
    AnyFilmPlaybackSource,
    AnyFilmSkipTimestamps,
    AnyFilmStreamSource,
    AnyFilmSubtitleTrack,
} from "./types";

function normalizeTitle(value: string): string {
    return value
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, " ")
        .trim();
}

export interface MatchOptions {
    expectedMediaType?: AnyFilmMediaType;
    allowTypeFallback?: AnyFilmMediaType[];
    minScore?: number;
    rejectAmbiguous?: boolean;
}

/**
 * Picks the best deterministic media match for a title/romaji/year tuple.
 * Exact normalized matches win; media type and release year guard against
 * cross-type or ambiguous matches.
 */
export function pickBestMediaMatch(
    candidates: AnyFilmMediaItem[],
    titles: string[],
    year?: number | null,
    options?: MatchOptions
): AnyFilmMediaItem | null {
    const targets = Array.from(
        new Set(titles.map(normalizeTitle).filter(Boolean))
    );
    if (targets.length === 0 || candidates.length === 0) {
        return null;
    }

    const minScore = options?.minScore ?? 40;
    const expectedType = options?.expectedMediaType;
    const fallbackTypes = options?.allowTypeFallback ?? [];

    const scored: Array<{ item: AnyFilmMediaItem; score: number; exactTitle: boolean }> = [];

    for (const candidate of candidates) {
        const candNorm = normalizeTitle(candidate.title);
        if (!candNorm) continue;

        let score = 0;
        let exactTitle = false;

        for (const target of targets) {
            if (candNorm === target) {
                score = Math.max(score, 100);
                exactTitle = true;
            } else if (candNorm.startsWith(target) || target.startsWith(candNorm)) {
                score = Math.max(score, 65);
            } else if (candNorm.includes(target) || target.includes(candNorm)) {
                score = Math.max(score, 40);
            } else {
                const targetTokens = new Set(target.split(" "));
                const candTokens = new Set(candNorm.split(" "));
                let overlap = 0;
                for (const token of targetTokens) {
                    if (token.length > 1 && candTokens.has(token)) {
                        overlap += 1;
                    }
                }
                if (overlap > 0) {
                    score = Math.max(
                        score,
                        Math.round((overlap / Math.max(targetTokens.size, candTokens.size)) * 35)
                    );
                }
            }
        }

        if (score <= 0) continue;

        if (expectedType) {
            if (candidate.media_type === expectedType) {
                score += 18;
            } else if (fallbackTypes.includes(candidate.media_type)) {
                score += 4;
            } else {
                score -= 50;
            }
        }

        if (
            typeof year === "number" &&
            typeof candidate.release_year === "number"
        ) {
            if (candidate.release_year === year) {
                score += 15;
            } else if (Math.abs(candidate.release_year - year) === 1) {
                score += 4;
            } else {
                score -= 10;
            }
        }

        scored.push({ item: candidate, score, exactTitle });
    }

    if (scored.length === 0) {
        return null;
    }

    scored.sort((a, b) => b.score - a.score);
    const top = scored[0];
    if (top.score < minScore) {
        return null;
    }

    if (options?.rejectAmbiguous && scored.length > 1) {
        const runnerUp = scored[1];
        const sameId = runnerUp.item.external_id === top.item.external_id;
        const closeTie = top.score - runnerUp.score <= 5;
        if (!sameId && closeTie && !top.exactTitle) {
            return null;
        }
    }

    return top.item;
}

export function normalizeSkipTimestamps(
    skip: AnyFilmSkipTimestamps | null | undefined
): AnyFilmNormalizedSkip | null {
    if (!skip) return null;

    const validInterval = (
        start: number | null | undefined,
        end: number | null | undefined
    ): [number | null, number | null] => {
        if (
            typeof start === "number" &&
            typeof end === "number" &&
            Number.isFinite(start) &&
            Number.isFinite(end) &&
            start >= 0 &&
            end > start
        ) {
            return [start, end];
        }
        return [null, null];
    };

    const [introStart, introEnd] = validInterval(skip.intro_start, skip.intro_end);
    const [outroStart, outroEnd] = validInterval(skip.outro_start, skip.outro_end);

    if (introStart === null && outroStart === null) {
        return null;
    }

    return {
        introStart,
        introEnd,
        outroStart,
        outroEnd,
    };
}

export function normalizeSubtitles(
    tracks: AnyFilmSubtitleTrack[] | null | undefined
): AnyFilmNormalizedSubtitle[] {
    if (!Array.isArray(tracks) || tracks.length === 0) {
        return [];
    }

    const seen = new Set<string>();
    const normalized: AnyFilmNormalizedSubtitle[] = [];

    for (let i = 0; i < tracks.length; i += 1) {
        const track = tracks[i];
        const url = resolveAnyFilmProxyUrl(track.url);
        if (!url) continue;

        // Deduplicate identical proxy URLs cleanly.
        if (seen.has(url)) continue;
        seen.add(url);

        const language = (track.language || "und").trim().toLowerCase();
        const label = (track.label || language.toUpperCase()).trim();

        normalized.push({
            id: `${language}-${i}`,
            language,
            label,
            format: track.format,
            url,
            isDefault: Boolean(track.is_default),
        });
    }

    return normalized;
}

export function normalizeStreamSource(
    source: AnyFilmStreamSource,
    fallbackSubtitles: AnyFilmSubtitleTrack[],
    fallbackSkip: AnyFilmSkipTimestamps | null
): AnyFilmPlaybackSource | null {
    const streamUrl = resolveAnyFilmProxyUrl(source.stream_url);
    if (!streamUrl) {
        return null;
    }

    const subtitles = normalizeSubtitles(
        source.subtitles.length > 0 ? source.subtitles : fallbackSubtitles
    );

    return {
        sourceId: source.source_id,
        providerId: source.provider_id,
        serverName: source.server_name,
        streamUrl,
        streamType: source.stream_type,
        quality: source.quality,
        language: source.language,
        audioTracks: source.audio_tracks,
        subtitles,
        skip: normalizeSkipTimestamps(source.skip ?? fallbackSkip),
        expiresAt: source.expires_at,
    };
}
