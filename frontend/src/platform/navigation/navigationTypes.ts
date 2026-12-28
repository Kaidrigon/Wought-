import type { PlatformId } from "../platformTypes.ts";

export type BackNavigationHandler = () => boolean | void;

export type NavigationAdapter = {
    readonly platform: PlatformId;
    readonly supportsHardwareBack: boolean;
    goBack(fallbackPath?: string): void;
    push(path: string): void;
    replace(path: string): void;
    registerBackHandler(handler: BackNavigationHandler): () => void;
    /** Runs registered back handlers in LIFO order; returns true if handled. */
    tryHandleBack?(): boolean;
};
