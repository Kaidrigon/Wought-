import type {
    RawKeyValueStorage,
    StorageAdapter,
    StorageScope,
} from "./storageTypes.ts";

function resolveBrowserLocalStorage(): RawKeyValueStorage | null {
    try {
        if (typeof window === "undefined" || !window.localStorage) {
            return null;
        }
        return window.localStorage;
    } catch {
        return null;
    }
}

/**
 * Web `localStorage` adapter.
 *
 * - Safe when storage is unavailable (private mode, restricted WebView, SSR/tests).
 * - Safe on quota errors and malformed JSON.
 * - Explicitly reports `isSecure: false` (never treat localStorage as secure storage).
 * - Preserves exact key names and JSON serialization format.
 */
export function createWebStorageAdapter(
    backingStore?: RawKeyValueStorage | null,
    scope: StorageScope = "general"
): StorageAdapter {
    const getStore = (): RawKeyValueStorage | null =>
        backingStore !== undefined ? backingStore : resolveBrowserLocalStorage();

    return {
        scope,
        isSecure: false,

        getItem(key: string): string | null {
            const store = getStore();
            if (!store) return null;
            try {
                return store.getItem(key);
            } catch {
                return null;
            }
        },

        setItem(key: string, value: string): boolean {
            const store = getStore();
            if (!store) return false;
            try {
                store.setItem(key, value);
                return true;
            } catch {
                return false;
            }
        },

        removeItem(key: string): boolean {
            const store = getStore();
            if (!store) return false;
            try {
                store.removeItem(key);
                return true;
            } catch {
                return false;
            }
        },

        clear(): boolean {
            const store = getStore();
            if (!store) return false;
            try {
                store.clear();
                return true;
            } catch {
                return false;
            }
        },

        keys(): string[] {
            const store = getStore();
            if (!store) return [];
            try {
                const result: string[] = [];
                for (let i = 0; i < store.length; i += 1) {
                    const key = store.key(i);
                    if (key !== null) {
                        result.push(key);
                    }
                }
                return result;
            } catch {
                return [];
            }
        },

        getJson<T>(key: string, fallback: T): T {
            const raw = this.getItem(key);
            if (raw === null) {
                return fallback;
            }
            try {
                return JSON.parse(raw) as T;
            } catch {
                return fallback;
            }
        },

        setJson<T>(key: string, value: T): boolean {
            try {
                return this.setItem(key, JSON.stringify(value));
            } catch {
                return false;
            }
        },
    };
}
