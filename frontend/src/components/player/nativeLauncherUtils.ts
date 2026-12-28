export type NativeLauncherPhase =
    | "idle"
    | "resolving"
    | "ready"
    | "launching"
    | "active"
    | "error";

export function formatPlaybackTimestamp(seconds: number): string {
    const safe = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
    const hrs = Math.floor(safe / 3600);
    const mins = Math.floor((safe % 3600) / 60);
    const secs = safe % 60;
    if (hrs > 0) {
        return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    }
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function deriveNativeLauncherPhase(input: {
    loading: boolean;
    launching: boolean;
    activeSession: boolean;
    hasSource: boolean;
    hasError: boolean;
}): NativeLauncherPhase {
    if (input.hasError) return "error";
    if (input.loading) return "resolving";
    if (input.launching) return "launching";
    if (input.activeSession && input.hasSource) return "active";
    if (input.hasSource) return "ready";
    return "idle";
}
