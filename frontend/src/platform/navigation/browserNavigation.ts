import type {
    BackNavigationHandler,
    NavigationAdapter,
} from "./navigationTypes.ts";

export type BrowserHistoryLike = {
    readonly length: number;
    back(): void;
    pushState(data: unknown, unused: string, url?: string | URL | null): void;
    replaceState(data: unknown, unused: string, url?: string | URL | null): void;
};

export type BrowserWindowLike = {
    readonly history: BrowserHistoryLike;
    readonly location: { pathname: string; search: string; hash: string };
};

/**
 * Browser navigation adapter wrapping standard History API without interfering
 * with React Router. Does NOT register fake native hardware back listeners.
 */
export function createBrowserNavigationAdapter(
    winOverride?: BrowserWindowLike | null
): NavigationAdapter {
    const getWin = (): BrowserWindowLike | null => {
        if (winOverride !== undefined) return winOverride;
        return typeof window !== "undefined" ? window : null;
    };

    const backHandlers = new Set<BackNavigationHandler>();

    return {
        platform: "web",
        supportsHardwareBack: false,

        tryHandleBack(): boolean {
            const handlers = Array.from(backHandlers).reverse();
            for (const handler of handlers) {
                if (handler() === true) {
                    return true;
                }
            }
            return false;
        },

        goBack(fallbackPath = "/cinema"): void {
            if (this.tryHandleBack?.()) {
                return;
            }

            const win = getWin();
            if (!win) return;

            if (win.history.length > 1) {
                win.history.back();
            } else {
                win.history.replaceState(null, "", fallbackPath);
            }
        },

        push(path: string): void {
            const win = getWin();
            if (!win) return;
            win.history.pushState(null, "", path);
        },

        replace(path: string): void {
            const win = getWin();
            if (!win) return;
            win.history.replaceState(null, "", path);
        },

        registerBackHandler(handler: BackNavigationHandler): () => void {
            backHandlers.add(handler);
            return () => {
                backHandlers.delete(handler);
            };
        },
    };
}

export const navigation: NavigationAdapter = createBrowserNavigationAdapter();
