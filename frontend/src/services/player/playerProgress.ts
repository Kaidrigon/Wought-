import { storage, STORAGE_KEYS } from "../../platform";

const PROGRESS_PREFIX = STORAGE_KEYS.CINEMA_PROGRESS_PREFIX.replace(/:$/, "");

export type LocalProgress = {
    currentTime: number;
    duration: number;
    updatedAt: number;
};

export type ProgressIdentity = {
    mediaType: "movie" | "tv";

    mediaId: string | number;

    season?: number | null;
    episode?: number | null;
};

function buildKey(
    identity: ProgressIdentity
): string {
    const parts = [
        PROGRESS_PREFIX,
        identity.mediaType,
        String(identity.mediaId),
    ];

    if (identity.mediaType === "tv") {
        parts.push(
            `s${identity.season ?? 0}`,
            `e${identity.episode ?? 0}`
        );
    }

    return parts.join(":");
}

export function getLocalProgress(
    identity: ProgressIdentity
): LocalProgress | null {
    const parsed = storage.getJson<Partial<LocalProgress> | null>(
        buildKey(identity),
        null
    );

    if (
        !parsed ||
        typeof parsed.currentTime !== "number" ||
        typeof parsed.duration !== "number"
    ) {
        return null;
    }

    return parsed as LocalProgress;
}

export function saveLocalProgress(
    identity: ProgressIdentity,
    currentTime: number,
    duration: number
): void {
    if (
        !Number.isFinite(currentTime) ||
        !Number.isFinite(duration) ||
        duration <= 0
    ) {
        return;
    }

    const progress: LocalProgress = {
        currentTime,
        duration,
        updatedAt: Date.now(),
    };

    storage.setJson(buildKey(identity), progress);
}

export function clearLocalProgress(
    identity: ProgressIdentity
): void {
    storage.removeItem(buildKey(identity));
}