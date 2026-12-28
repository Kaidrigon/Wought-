import { useEffect, useState } from "react";

/**
 * Delays showing a skeleton placeholder so fast responses do not flash.
 */
export function useDelayedLoading(loading: boolean, delayMs = 180): boolean {
    const [readyForLoading, setReadyForLoading] = useState(false);

    useEffect(() => {
        if (!loading) {
            return;
        }
        const timer = window.setTimeout(() => setReadyForLoading(true), delayMs);
        return () => {
            window.clearTimeout(timer);
            setReadyForLoading(false);
        };
    }, [loading, delayMs]);

    return loading && readyForLoading;
}
