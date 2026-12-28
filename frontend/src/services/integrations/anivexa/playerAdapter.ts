import type {
    AnyFilmNormalizedSubtitle,
    AnyFilmPlaybackSource,
    AnyFilmSubtitleFormat,
} from "../anyfilm";
import { ANIVEXA_NAMESPACE, getAnivexaApiBaseUrl } from "./config";
import type {
    AnivexaStreamSource,
    AnivexaSubtitleTrack,
    AnivexaWatchResponse,
} from "./types";

const ANIVEXA_PROXY_PREFIX = `${ANIVEXA_NAMESPACE}/proxy/`;

export type AnivexaPlaybackPlan =
    | {
        mode: "hls";
        primarySource: AnyFilmPlaybackSource;
        sources: AnyFilmPlaybackSource[];
        warning: string | null;
    }
    | {
        mode: "mp4";
        primarySource: AnyFilmPlaybackSource;
        sources: AnyFilmPlaybackSource[];
        warning: string | null;
    }
    | {
        mode: "embed";
        embedUrl: string;
        serverName: string;
        warning: string | null;
    }
    | {
        mode: "unsupported";
        reason: string;
    };

function resolveMediaUrl(rawUrl: string): string {
    const trimmed = rawUrl.trim();
    if (trimmed.startsWith(ANIVEXA_PROXY_PREFIX)) {
        if (trimmed.includes("..") || trimmed.includes("\\")) {
            return "";
        }
        return `${getAnivexaApiBaseUrl()}${trimmed}`;
    }
    return trimmed;
}

function mapSubtitleFormat(raw: AnivexaSubtitleTrack["format"]): AnyFilmSubtitleFormat {
    if (raw === "vtt" || raw === "srt" || raw === "ass" || raw === "ssa") {
        return raw;
    }
    return "unknown";
}

function toAnyFilmSubtitles(
    tracks: AnivexaSubtitleTrack[]
): AnyFilmNormalizedSubtitle[] {
    return tracks
        .filter((track) => track.format === "vtt" && Boolean(track.url))
        .map((track, idx) => ({
            id: `anivexa-sub-${idx}-${track.language || "und"}`,
            language: track.language || "und",
            label: track.label || track.language || `Subtitle ${idx + 1}`,
            format: mapSubtitleFormat(track.format),
            url: resolveMediaUrl(track.url),
            isDefault: track.is_default,
        }))
        .filter((track) => Boolean(track.url));
}

function toPlaybackSource(
    source: AnivexaStreamSource,
    watch: AnivexaWatchResponse
): AnyFilmPlaybackSource | null {
    const resolvedUrl = resolveMediaUrl(source.stream_url);
    if (!resolvedUrl) return null;
    const mergedSubs =
        source.subtitles.length > 0 ? source.subtitles : watch.subtitles;
    return {
        sourceId: source.source_id,
        providerId: `anivexa:${source.provider}`,
        serverName: source.server_name,
        streamUrl: resolvedUrl,
        streamType: source.stream_type === "embed" ? "iframe" : source.stream_type,
        quality: source.quality,
        language: source.audio,
        audioTracks: source.audio_tracks.map((track) => ({
            language: track.language,
            label: track.label || null,
            is_default: track.is_default,
        })),
        subtitles: toAnyFilmSubtitles(mergedSubs),
        skip:
            watch.intro || watch.outro
                ? {
                    introStart: watch.intro?.start ?? null,
                    introEnd: watch.intro?.end ?? null,
                    outroStart: watch.outro?.start ?? null,
                    outroEnd: watch.outro?.end ?? null,
                }
                : null,
        expiresAt: null,
    };
}

/**
 * Selects the best player-compatible representation from a normalized Anivexa
 * watch response. Backend-proxied HLS/MP4 streams are preferred because CORS
 * and Referer headers are handled safely server-side.
 */
export function buildAnivexaPlaybackPlan(
    watch: AnivexaWatchResponse
): AnivexaPlaybackPlan {
    const playableMp4 = watch.sources.filter(
        (src) => src.stream_type === "mp4" && !src.is_embed
    );
    const playableHls = watch.sources.filter(
        (src) =>
            src.stream_type === "hls" &&
            !src.is_embed &&
            !src.needs_manifest_decode
    );
    const embedCandidates = watch.sources.filter(
        (src) => src.is_embed || Boolean(src.embed_url)
    );
    const hasDash = watch.sources.some((src) => src.stream_type === "dash");
    const hasEncodedHls = watch.sources.some(
        (src) => src.stream_type === "hls" && src.needs_manifest_decode
    );

    const readyHls = playableHls
        .filter((src) => src.requires_proxy || !src.requires_referer)
        .map((src) => toPlaybackSource(src, watch))
        .filter((src): src is AnyFilmPlaybackSource => src !== null);

    const readyMp4 = playableMp4
        .filter((src) => src.requires_proxy || !src.requires_referer)
        .map((src) => toPlaybackSource(src, watch))
        .filter((src): src is AnyFilmPlaybackSource => src !== null);

    // Prefer proxied/clean HLS first (supports adaptive quality, multi-audio, and WebVTT).
    if (readyHls.length > 0) {
        return {
            mode: "hls",
            primarySource: readyHls[0],
            sources: readyHls,
            warning: null,
        };
    }

    // Next prefer proxied/clean MP4 via the native HTML5 Range player.
    if (readyMp4.length > 0) {
        return {
            mode: "mp4",
            primarySource: readyMp4[0],
            sources: readyMp4,
            warning: null,
        };
    }

    // Fallback to an embed player cleanly when direct streams require custom decoding or unproxied referers.
    if (embedCandidates.length > 0) {
        const chosen = embedCandidates[0];
        const url = chosen.is_embed ? chosen.stream_url : chosen.embed_url;
        if (url && /^https?:\/\//i.test(url)) {
            return {
                mode: "embed",
                embedUrl: url,
                serverName: chosen.server_name,
                warning: hasEncodedHls
                    ? "Using embedded player because this provider serves an encoded HLS manifest."
                    : null,
            };
        }
    }

    if (hasDash) {
        return {
            mode: "unsupported",
            reason: "This provider only returned a DASH (.mpd) stream, which is not supported by the current Wought+ player. Please choose another provider.",
        };
    }

    if (hasEncodedHls) {
        return {
            mode: "unsupported",
            reason: "This provider returned an encoded HLS manifest without an embed fallback. Please choose another provider.",
        };
    }

    if (playableMp4.length > 0) {
        const adapted = playableMp4
            .map((src) => toPlaybackSource(src, watch))
            .filter((src): src is AnyFilmPlaybackSource => src !== null);
        if (adapted.length > 0) {
            return {
                mode: "mp4",
                primarySource: adapted[0],
                sources: adapted,
                warning:
                    "This MP4 source may require provider Referer headers. Enable the backend proxy or switch providers if playback fails.",
            };
        }
    }

    if (playableHls.length > 0) {
        const adapted = playableHls
            .map((src) => toPlaybackSource(src, watch))
            .filter((src): src is AnyFilmPlaybackSource => src !== null);
        if (adapted.length > 0) {
            return {
                mode: "hls",
                primarySource: adapted[0],
                sources: adapted,
                warning:
                    "This HLS source may require provider Referer headers or CORS support. Enable the backend proxy or switch providers if playback fails.",
            };
        }
    }

    return {
        mode: "unsupported",
        reason: "No compatible playable source was returned for this episode.",
    };
}
