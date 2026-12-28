import { navigation } from "../navigation/index.ts";
import { getCurrentPlatform } from "../platform.ts";

export type AppLifecycleState = {
    isActive: boolean;
};

export type AndroidBridgeHandle = {
    dispose(): void;
    onAppStateChange(listener: (state: AppLifecycleState) => void): () => void;
};

let activeCleanup: (() => void) | null = null;
const lifecycleListeners = new Set<(state: AppLifecycleState) => void>();

/**
 * Initializes real Capacitor Android shell integrations:
 * - Hardware/system back button integrated with the existing `NavigationAdapter`
 * - Dark status bar styling aligned with Wought+'s dark visual identity
 * - Lifecycle `appStateChange` listener hook (preventing duplicate listeners)
 *
 * Safe no-op on web and unimplemented platforms.
 */
export function initializeAndroidBridge(): AndroidBridgeHandle {
    const noopHandle: AndroidBridgeHandle = {
        dispose: () => {},
        onAppStateChange: (listener) => {
            lifecycleListeners.add(listener);
            return () => {
                lifecycleListeners.delete(listener);
            };
        },
    };

    if (getCurrentPlatform() !== "android") {
        return noopHandle;
    }

    // Prevent duplicate listener registration on re-mounts or hot reloads.
    if (activeCleanup) {
        return {
            dispose: () => {
                activeCleanup?.();
                activeCleanup = null;
            },
            onAppStateChange: noopHandle.onAppStateChange,
        };
    }

    let disposed = false;
    const removers: Array<() => Promise<void> | void> = [];

    const setup = async () => {
        try {
            const { StatusBar, Style } = await import("@capacitor/status-bar");
            if (!disposed) {
                await StatusBar.setStyle({ style: Style.Dark });
                await StatusBar.setBackgroundColor({ color: "#0a0a0a" });
            }
        } catch {
            // StatusBar customization is optional; never block app startup.
        }

        try {
            const { App } = await import("@capacitor/app");
            if (disposed) return;

            const backHandle = await App.addListener("backButton", ({ canGoBack }) => {
                // Allow registered modal/overlay handlers to intercept first.
                const intercepted = navigation.tryHandleBack?.() === true;
                if (intercepted) {
                    return;
                }

                if (canGoBack && window.history.length > 1) {
                    window.history.back();
                    return;
                }

                const isRoot =
                    window.location.pathname === "/" ||
                    window.location.pathname === "/cinema" ||
                    window.location.pathname === "/anime";

                if (!isRoot) {
                    window.history.replaceState(null, "", "/cinema");
                    window.dispatchEvent(new PopStateEvent("popstate"));
                    return;
                }

                void App.exitApp();
            });
            removers.push(() => backHandle.remove());

            const stateHandle = await App.addListener("appStateChange", (state) => {
                for (const listener of lifecycleListeners) {
                    try {
                        listener({ isActive: state.isActive });
                    } catch {
                        // Isolate listener failures.
                    }
                }
            });
            removers.push(() => stateHandle.remove());
        } catch {
            // App plugin unavailable in this runtime.
        }
    };

    void setup();

    activeCleanup = () => {
        disposed = true;
        for (const remove of removers.splice(0)) {
            void remove();
        }
    };

    return {
        dispose: () => {
            activeCleanup?.();
            activeCleanup = null;
        },
        onAppStateChange: noopHandle.onAppStateChange,
    };
}
