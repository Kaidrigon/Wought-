import type {
    PlayerCandidate,
    PlayerOptions,
    PlayerRequest,
    VideoProvider,
} from "./types";

import { cinemaosProvider } from "./providers/cinemaos";
import { framextvProvider } from "./providers/framextv";
import { vidsrcProvider } from "./providers/vidsrc";
import { vidfastProvider } from "./providers/vidfast";
import { vidnestProvider } from "./providers/vidnest";
import { vidlyProvider } from "./providers/vidly";

const providers: VideoProvider[] = [
    cinemaosProvider,
    framextvProvider,
    vidsrcProvider,
    vidfastProvider,
    vidnestProvider,
    vidlyProvider,
].sort(
    (a, b) => b.priority - a.priority
);

function buildProviderUrl(
    provider: VideoProvider,
    request: PlayerRequest,
    options: PlayerOptions
): string | null {
    const providerBaseUrl =
        options.providerBaseUrls?.[provider.id];

    try {
        return provider.buildUrl(
            request,
            {
                ...options,
                baseUrl:
                    providerBaseUrl ??
                    options.baseUrl,
            }
        );
    } catch (error) {
        console.warn(
            `[Wought+ Player] ${provider.name} could not build a URL.`,
            error
        );

        return null;
    }
}

/**
 * Returns every registered provider.
 * A copy is returned so callers cannot mutate the registry.
 */
export function getRegisteredProviders(): VideoProvider[] {
    return [...providers];
}

/**
 * Returns providers that support the requested media.
 */
export function getProviderCandidates(
    request: PlayerRequest
): VideoProvider[] {
    return providers.filter((provider) => {
        try {
            return provider.supports(request);
        } catch {
            return false;
        }
    });
}

/**
 * Builds URLs for every compatible provider.
 *
 * This only confirms that a provider can construct a URL.
 * It does not confirm that the actual stream works.
 */
export function buildPlayerCandidates(
    request: PlayerRequest,
    options: PlayerOptions,
    preferredProviderId?: string | null
): PlayerCandidate[] {
    const candidates = getProviderCandidates(request);

    const orderedCandidates = [...candidates];

    if (preferredProviderId) {
        orderedCandidates.sort((a, b) => {
            if (a.id === preferredProviderId) return -1;
            if (b.id === preferredProviderId) return 1;

            return b.priority - a.priority;
        });
    }

    const results: PlayerCandidate[] = [];

    for (const provider of orderedCandidates) {
        const url = buildProviderUrl(
            provider,
            request,
            options
        );

        if (!url) continue;

        results.push({
            provider,
            url,
        });
    }

    return results;
}

/**
 * Selects the highest-priority compatible provider.
 */
export function selectProvider(
    request: PlayerRequest
): VideoProvider | null {
    return getProviderCandidates(request)[0] ?? null;
}

/**
 * Backwards-compatible single-provider resolver.
 *
 * Existing pages can continue using this function.
 */
export function buildPlayerUrl(
    request: PlayerRequest,
    options: PlayerOptions,
    preferredProviderId?: string | null
): {
    provider: VideoProvider;
    url: string;
} | null {
    const candidates = buildPlayerCandidates(
        request,
        options,
        preferredProviderId
    );

    return candidates[0] ?? null;
}

/**
 * Parses messages from registered providers.
 */
export function parsePlayerEvent(
    event: MessageEvent
) {
    for (const provider of providers) {
        if (!provider.parseEvent) continue;

        try {
            const parsed = provider.parseEvent(event);

            if (parsed) {
                return parsed;
            }
        } catch {
            // An invalid message from one provider
            // must not prevent other providers
            // from processing the event.
        }
    }

    return null;
}
