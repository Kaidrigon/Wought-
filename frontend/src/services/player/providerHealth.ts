import type {
    PlayerProviderId,
    ProviderHealth,
} from "./types";

const FAILURE_COOLDOWN_MS = 60_000;

type InternalProviderHealth = {
    consecutiveFailures: number;
    successfulSessions: number;

    lastFailureAt: number | null;
    lastSuccessAt: number | null;
};

const healthRecords = new Map<
    PlayerProviderId,
    InternalProviderHealth
>();

function getOrCreateRecord(
    providerId: PlayerProviderId
): InternalProviderHealth {
    let record = healthRecords.get(providerId);

    if (!record) {
        record = {
            consecutiveFailures: 0,
            successfulSessions: 0,
            lastFailureAt: null,
            lastSuccessAt: null,
        };

        healthRecords.set(providerId, record);
    }

    return record;
}

export function markProviderFailure(
    providerId: PlayerProviderId
): void {
    const record = getOrCreateRecord(providerId);

    record.consecutiveFailures += 1;
    record.lastFailureAt = Date.now();
}

export function markProviderSuccess(
    providerId: PlayerProviderId
): void {
    const record = getOrCreateRecord(providerId);

    record.consecutiveFailures = 0;
    record.successfulSessions += 1;
    record.lastSuccessAt = Date.now();
}

export function getProviderHealth(
    providerId: PlayerProviderId
): ProviderHealth {
    const record = getOrCreateRecord(providerId);

    const isCoolingDown =
        record.consecutiveFailures >= 2 &&
        record.lastFailureAt !== null &&
        Date.now() - record.lastFailureAt <
            FAILURE_COOLDOWN_MS;

    return {
        providerId,

        consecutiveFailures:
            record.consecutiveFailures,

        successfulSessions:
            record.successfulSessions,

        lastFailureAt:
            record.lastFailureAt,

        lastSuccessAt:
            record.lastSuccessAt,

        isCoolingDown,
    };
}

export function getAllProviderHealth(): ProviderHealth[] {
    return Array.from(
        healthRecords.keys()
    ).map(getProviderHealth);
}

/**
 * Useful for development and testing.
 */
export function resetProviderHealth(
    providerId?: PlayerProviderId
): void {
    if (providerId) {
        healthRecords.delete(providerId);
        return;
    }

    healthRecords.clear();
}
