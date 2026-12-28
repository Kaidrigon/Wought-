import { STORAGE_KEYS, type StorageAdapter } from "./storageTypes.ts";
import { createWebStorageAdapter } from "./webStorage.ts";

/**
 * Default persistent storage adapter for non-secret preferences and playback progress.
 */
export const storage: StorageAdapter = createWebStorageAdapter(undefined, "general");

/**
 * Credential storage boundary.
 *
 * Currently delegates to web `localStorage` (`isSecure: false`) to preserve
 * existing web authentication without changing auth behavior. Future native
 * adapters (Android Keystore / macOS Keychain) will replace this instance.
 */
export const credentialStorage: StorageAdapter = createWebStorageAdapter(
    undefined,
    "credentials"
);

export function getAuthToken(store: StorageAdapter = credentialStorage): string | null {
    return store.getItem(STORAGE_KEYS.AUTH_TOKEN);
}

export function setAuthToken(
    token: string,
    store: StorageAdapter = credentialStorage
): boolean {
    return store.setItem(STORAGE_KEYS.AUTH_TOKEN, token);
}

export function clearAuthToken(store: StorageAdapter = credentialStorage): boolean {
    return store.removeItem(STORAGE_KEYS.AUTH_TOKEN);
}

export { STORAGE_KEYS } from "./storageTypes.ts";
export { createWebStorageAdapter } from "./webStorage.ts";
export type {
    RawKeyValueStorage,
    StorageAdapter,
    StorageScope,
} from "./storageTypes.ts";
