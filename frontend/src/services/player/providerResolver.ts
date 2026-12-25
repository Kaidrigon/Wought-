
import type {
    PlayerCandidate,
    PlayerOptions,
    PlayerProviderId,
    PlayerRequest,
} from "./types";

import {
    buildPlayerCandidates,
} from "./playerManager";

import {
    getProviderHealth,
} from "./providerHealth";

const PREFERRED_PROVIDER_BONUS = 35;
const COOLDOWN_PENALTY = 100;
const SUCCESS_BONUS_LIMIT = 15;

export type ResolvedPlayback = {
    candidates: PlayerCandidate[];
    selected: PlayerCandidate | null;
};

function getProviderScore(
    candidate: PlayerCandidate,
    preferredProviderId?: string | null
): number {
    const provider = candidate.provider;

    const health = getProviderHealth(provider.id);

    let score = provider.priority;

    if (provider.id === preferredProviderId) {
        score += PREFERRED_PROVIDER_BONUS;
    }

    if (health.isCoolingDown) {
        score -= COOLDOWN_PENALTY;
    }

    score += Math.min(
        health.successfulSessions,
        SUCCESS_BONUS_LIMIT
    );

    score -= Math.min(
        health.consecutiveFailures * 5,
        25
    );

    return score;
}

/**
 * Finds compatible providers, builds their URLs,
 * and ranks them using recent performance.
 */
export function resolvePlayback(
    request: PlayerRequest,
    options: PlayerOptions,
    preferredProviderId?: PlayerProviderId | null
): ResolvedPlayback {
    const candidates = buildPlayerCandidates(
        request,
        options,
        preferredProviderId
    );

    const rankedCandidates = [...candidates].sort(
        (a, b) => {
            const scoreDifference =
                getProviderScore(
                    b,
                    preferredProviderId
                ) -
                getProviderScore(
                    a,
                    preferredProviderId
                );

            if (scoreDifference !== 0) {
                return scoreDifference;
            }

            return (
                b.provider.priority -
                a.provider.priority
            );
        }
    );

    return {
        candidates: rankedCandidates,
        selected: rankedCandidates[0] ?? null,
    };
}

/**
 * Returns the next candidate after a failed attempt.
 */
export function getNextPlaybackCandidate(
    candidates: PlayerCandidate[],
    failedProviderIds: PlayerProviderId[]
): PlayerCandidate | null {
    return (
        candidates.find(
            (candidate) =>
                !failedProviderIds.includes(
                    candidate.provider.id
                )
        ) ?? null
    );
}
