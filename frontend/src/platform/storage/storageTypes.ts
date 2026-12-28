/**
 * Storage contract and preserved key constants for Wought+.
 *
 * Security distinction:
 * - `credentials` scope MUST be backed by native secure storage (Keystore /
 *   Keychain) on future native platforms. On web, `localStorage` is NOT secure.
 * - `general` scope covers non-secret preferences and playback progress.
 */

export const STORAGE_KEYS = Object.freeze({
    AUTH_TOKEN: "token",
    CINEMA_PROGRESS_PREFIX: "wought:progress:",
    ANIME_PROGRESS: "wought_anime_progress",
    ANIVEXA_PROVIDER: "wought_anivexa_provider",
});

export type StorageScope = "general" | "credentials";

export type RawKeyValueStorage = {
    readonly length: number;
    key(index: number): string | null;
    getItem(key: string): string | null;
    setItem(key: string, value: string): void;
    removeItem(key: string): void;
    clear(): void;
};

export type StorageAdapter = {
    readonly scope: StorageScope;
    /** True only when backed by OS/hardware-protected credential storage. */
    readonly isSecure: boolean;
    getItem(key: string): string | null;
    setItem(key: string, value: string): boolean;
    removeItem(key: string): boolean;
    clear(): boolean;
    keys(): string[];
    getJson<T>(key: string, fallback: T): T;
    setJson<T>(key: string, value: T): boolean;
};
