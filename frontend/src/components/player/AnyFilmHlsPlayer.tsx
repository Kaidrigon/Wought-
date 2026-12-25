import {
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
    type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import Hls, { type ErrorData } from "hls.js";
import {
    ArrowUpRight,
    Check,
    Maximize2,
    Minimize2,
    Pause,
    Play,
    RotateCcw,
    SlidersHorizontal,
    Subtitles,
    Volume2,
    VolumeX,
    X,
} from "lucide-react";

import type {
    AnyFilmPlaybackEvent,
    AnyFilmPlaybackEventStatus,
    AnyFilmPlaybackSource,
} from "../../services/integrations/anyfilm";

import "./AnyFilmHlsPlayer.css";

type AnyFilmHlsPlayerProps = {
    source: AnyFilmPlaybackSource;
    anilistId: number;
    episode: number;
    title: string;
    startAt?: number;
    onEvent?: (event: AnyFilmPlaybackEvent) => void;
    onFallbackRequested?: () => void;
};

type QualityOption = {
    index: number;
    label: string;
    height: number;
};

type AudioOption = {
    index: number;
    label: string;
    lang: string;
};

type MenuTab = "quality" | "audio" | "subtitles";

type WebkitVideoElement = HTMLVideoElement & {
    webkitEnterFullscreen?: () => void;
    webkitExitFullscreen?: () => void;
};

const MAX_RECOVERIES_PER_SOURCE = 2;
const CONTROLS_HIDE_DELAY_MS = 3500;
const NON_RETRYABLE_PROXY_ERROR_CODES = new Set([
    "upstream_access_denied",
    "proxy_blocked",
    "provider_disabled",
    "integrations_disabled",
    "invalid_proxy_ref",
]);

type NonRetryableReason = "access_denied" | "blocked";
type FatalErrorState = {
    kind: "anifam_access" | "generic";
    message: string;
};

function decodeBodySnippet(value: unknown): string | null {
    if (typeof value === "string") {
        return value.slice(0, 4096);
    }
    if (value instanceof ArrayBuffer) {
        try {
            return new TextDecoder("utf-8").decode(value.slice(0, 4096));
        } catch {
            return null;
        }
    }
    if (ArrayBuffer.isView(value)) {
        try {
            const view = new Uint8Array(
                value.buffer,
                value.byteOffset,
                Math.min(value.byteLength, 4096)
            );
            return new TextDecoder("utf-8").decode(view);
        } catch {
            return null;
        }
    }
    return null;
}

function extractProxyErrorPayload(
    value: unknown
): { code: string | null; message: string | null } {
    if (!value) {
        return { code: null, message: null };
    }

    let obj: Record<string, unknown> | null = null;
    if (typeof value === "object" && !(value instanceof ArrayBuffer) && !ArrayBuffer.isView(value)) {
        obj = value as Record<string, unknown>;
    } else {
        const text = decodeBodySnippet(value)?.trim();
        if (!text || !text.startsWith("{")) {
            return { code: null, message: null };
        }
        try {
            const parsed: unknown = JSON.parse(text);
            if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                obj = parsed as Record<string, unknown>;
            }
        } catch {
            return { code: null, message: null };
        }
    }

    if (!obj) {
        return { code: null, message: null };
    }

    const detail =
        obj.detail && typeof obj.detail === "object" && !Array.isArray(obj.detail)
            ? (obj.detail as Record<string, unknown>)
            : null;
    const rawCode =
        typeof obj.error === "string"
            ? obj.error
            : typeof detail?.error === "string"
                ? detail.error
                : null;
    const rawMessage =
        typeof obj.message === "string"
            ? obj.message
            : typeof detail?.message === "string"
                ? detail.message
                : null;

    return {
        code: rawCode ? rawCode.trim().toLowerCase() : null,
        message: rawMessage ? rawMessage.trim().toLowerCase() : null,
    };
}

function classifyHttpFailure(
    status: number | undefined,
    bodyCandidates: unknown[]
): NonRetryableReason | null {
    // Definitive HTTP authorization / permission failures.
    if (status === 401 || status === 403) {
        return "access_denied";
    }

    // Distinguish structured proxy denial errors from generic/transient 502s.
    for (const candidate of bodyCandidates) {
        const { code, message } = extractProxyErrorPayload(candidate);
        if (code && NON_RETRYABLE_PROXY_ERROR_CODES.has(code)) {
            return code === "upstream_access_denied" ? "access_denied" : "blocked";
        }
        if (
            message &&
            (message.includes("upstream media rejected request (http 403)") ||
                message.includes("upstream media rejected request (http 401)"))
        ) {
            return "access_denied";
        }
    }

    return null;
}

function readXhrBodyCandidates(xhr: XMLHttpRequest): unknown[] {
    const candidates: unknown[] = [];
    try {
        if (xhr.responseType === "" || xhr.responseType === "text") {
            if (xhr.responseText) {
                candidates.push(xhr.responseText);
            }
        } else if (xhr.response !== null && xhr.response !== undefined) {
            candidates.push(xhr.response);
        }
    } catch {
        // Ignore XHR InvalidStateError for unsupported responseType access.
    }
    return candidates;
}

function classifyHlsError(data: ErrorData): NonRetryableReason | null {
    const bodyCandidates: unknown[] = [];
    let status =
        typeof data.response?.code === "number" ? data.response.code : undefined;

    if (data.response?.data !== undefined) {
        bodyCandidates.push(data.response.data);
    }
    if (data.response?.text) {
        bodyCandidates.push(data.response.text);
    }

    const details = data.networkDetails;
    if (typeof XMLHttpRequest !== "undefined" && details instanceof XMLHttpRequest) {
        if (status === undefined && details.status > 0) {
            status = details.status;
        }
        bodyCandidates.push(...readXhrBodyCandidates(details));
    }

    return classifyHttpFailure(status, bodyCandidates);
}

function formatTime(seconds: number): string {
    if (!Number.isFinite(seconds) || seconds < 0) {
        return "0:00";
    }
    const total = Math.floor(seconds);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hrs > 0) {
        return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    }
    return `${mins}:${String(secs).padStart(2, "0")}`;
}

function parseSubtitleDisplay(
    rawLabel: string,
    language: string
): { primary: string; meta: string | null } {
    const trimmed = rawLabel.trim();
    const match = trimmed.match(/^([^(]+?)\s*\((.+)\)\s*$/);
    const base = (match ? match[1] : trimmed).trim() || language.toUpperCase();
    if (!match) {
        return { primary: base, meta: null };
    }

    const inner = match[2];
    const tags: string[] = [];
    const low = inner.toLowerCase();
    if (low.includes("signs") && low.includes("songs")) {
        tags.push("Signs & Songs");
    } else if (low.includes("forced")) {
        tags.push("Forced");
    } else if (low.includes("full")) {
        tags.push("Full");
    }
    if (low.includes("honorifics")) {
        tags.push("Honorifics");
    }
    if (tags.length === 0) {
        const cleaned = inner
            .replace(/\s*\/\s*/g, " ")
            .replace(/\s+/g, " ")
            .trim();
        if (cleaned && cleaned.toLowerCase() !== base.toLowerCase()) {
            return { primary: base, meta: cleaned.slice(0, 24) };
        }
        return { primary: base, meta: null };
    }
    return { primary: base, meta: tags.join(" · ") };
}

export default function AnyFilmHlsPlayer({
    source,
    anilistId,
    episode,
    title,
    startAt = 0,
    onEvent,
    onFallbackRequested,
}: AnyFilmHlsPlayerProps) {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const videoRef = useRef<WebkitVideoElement | null>(null);
    const hlsRef = useRef<Hls | null>(null);
    const hideTimerRef = useRef<number | null>(null);
    const initialSeekDoneRef = useRef(false);
    const recoveryCountRef = useRef(0);
    const terminalErrorRef = useRef(false);
    const onEventRef = useRef(onEvent);
    const activeSubtitleIdRef = useRef<string | null>(null);
    const startAtRef = useRef(startAt);

    const isAniFam = source.providerId.trim().toLowerCase() === "anifam";

    useEffect(() => {
        onEventRef.current = onEvent;
    }, [onEvent]);

    useEffect(() => {
        startAtRef.current = startAt;
    }, [startAt]);

    const [reloadToken, setReloadToken] = useState(0);
    const [loading, setLoading] = useState(true);
    const [buffering, setBuffering] = useState(false);
    const [fatalError, setFatalError] = useState<FatalErrorState | null>(null);

    const [playing, setPlaying] = useState(false);
    const [currentTime, setCurrentTime] = useState(0);
    const [duration, setDuration] = useState(0);
    const [bufferedEnd, setBufferedEnd] = useState(0);
    const [muted, setMuted] = useState(false);
    const [volume, setVolume] = useState(1);

    const [isFullscreen, setIsFullscreen] = useState(false);
    const [isMaximized, setIsMaximized] = useState(false);
    const [controlsVisible, setControlsVisible] = useState(true);
    const [isNarrowPortrait, setIsNarrowPortrait] = useState(() =>
        typeof window !== "undefined"
            ? window.matchMedia("(max-width: 600px)").matches
            : false
    );

    useEffect(() => {
        if (typeof window === "undefined") return;
        const mq = window.matchMedia("(max-width: 600px)");
        const onChange = (e: MediaQueryListEvent) => setIsNarrowPortrait(e.matches);
        mq.addEventListener("change", onChange);
        return () => mq.removeEventListener("change", onChange);
    }, []);

    const [menuOpen, setMenuOpen] = useState(false);
    const [menuTab, setMenuTab] = useState<MenuTab>("subtitles");

    const [qualities, setQualities] = useState<QualityOption[]>([]);
    const [activeQuality, setActiveQuality] = useState(-1); // -1 = Auto
    const [detectedHeight, setDetectedHeight] = useState<number | null>(null);

    const [audioTracks, setAudioTracks] = useState<AudioOption[]>([]);
    const [activeAudioTrack, setActiveAudioTrack] = useState(0);

    const defaultSubtitleId = useMemo(() => {
        const isEnglish = (lang: string) =>
            lang === "en" || lang === "eng" || lang.startsWith("en-");
        const preferred =
            source.subtitles.find((s) => s.isDefault) ??
            source.subtitles.find((s) => {
                const low = s.label.toLowerCase();
                return isEnglish(s.language) && low.includes("full") && !low.includes("forced");
            }) ??
            source.subtitles.find((s) => {
                const low = s.label.toLowerCase();
                return isEnglish(s.language) && !low.includes("signs") && !low.includes("forced");
            }) ??
            source.subtitles.find((s) => isEnglish(s.language)) ??
            null;
        return preferred ? preferred.id : null;
    }, [source.subtitles]);

    const [subtitleChoice, setSubtitleChoice] = useState<{
        streamUrl: string;
        id: string | null;
    } | null>(null);

    const activeSubtitleId =
        subtitleChoice && subtitleChoice.streamUrl === source.streamUrl
            ? subtitleChoice.id
            : defaultSubtitleId;

    const emitEvent = useCallback(
        (status: AnyFilmPlaybackEventStatus, timeVal?: number, durVal?: number) => {
            const video = videoRef.current;
            onEventRef.current?.({
                providerId: source.providerId,
                sourceId: source.sourceId,
                anilistId,
                episode,
                status,
                currentTime: Math.max(0, Number(timeVal ?? video?.currentTime ?? 0) || 0),
                duration: Math.max(0, Number(durVal ?? video?.duration ?? 0) || 0),
            });
        },
        [anilistId, episode, source.providerId, source.sourceId]
    );

    const clearHideTimer = useCallback(() => {
        if (hideTimerRef.current !== null) {
            window.clearTimeout(hideTimerRef.current);
            hideTimerRef.current = null;
        }
    }, []);

    const scheduleHideControls = useCallback(() => {
        clearHideTimer();
        setControlsVisible(true);
        if (!playing || menuOpen || fatalError || loading) {
            return;
        }
        hideTimerRef.current = window.setTimeout(() => {
            setControlsVisible(false);
        }, CONTROLS_HIDE_DELAY_MS);
    }, [clearHideTimer, fatalError, loading, menuOpen, playing]);

    const effectiveControlsVisible =
        !playing || menuOpen || Boolean(fatalError) || loading || controlsVisible;

    useEffect(() => {
        if (!playing || menuOpen || fatalError || loading) {
            clearHideTimer();
            return;
        }
        hideTimerRef.current = window.setTimeout(() => {
            setControlsVisible(false);
        }, CONTROLS_HIDE_DELAY_MS);
        return clearHideTimer;
    }, [clearHideTimer, fatalError, loading, menuOpen, playing]);

    // Sync subtitle track modes cleanly against the video element.
    const applySubtitleSelection = useCallback(
        (targetId: string | null) => {
            const video = videoRef.current;
            if (!video) return;

            const tracks = video.textTracks;
            for (let i = 0; i < tracks.length; i += 1) {
                const track = tracks[i];
                const meta = source.subtitles[i];
                const matches = Boolean(meta && targetId && meta.id === targetId);
                track.mode = matches ? "showing" : "hidden";
            }
        },
        [source.subtitles]
    );

    useEffect(() => {
        activeSubtitleIdRef.current = activeSubtitleId;
        applySubtitleSelection(activeSubtitleId);
    }, [activeSubtitleId, applySubtitleSelection]);

    // Core HLS.js / native playback lifecycle.
    useEffect(() => {
        const video = videoRef.current;
        if (!video) return;

        let cancelled = false;
        let hls: Hls | null = null;
        initialSeekDoneRef.current = false;
        recoveryCountRef.current = 0;
        terminalErrorRef.current = false;

        setLoading(true);
        setBuffering(false);
        setFatalError(null);
        setPlaying(false);
        setCurrentTime(0);
        setDuration(0);
        setBufferedEnd(0);
        setQualities([]);
        setActiveQuality(-1);
        setDetectedHeight(null);
        setAudioTracks([]);
        setActiveAudioTrack(0);

        const teardownMediaPipeline = () => {
            if (hls) {
                const instance = hls;
                hls = null;
                if (hlsRef.current === instance) {
                    hlsRef.current = null;
                }
                instance.stopLoad();
                instance.detachMedia();
                instance.destroy();
            }
            video.pause();
            video.removeAttribute("src");
            video.load();
        };

        const failPermanently = (errorState: FatalErrorState) => {
            if (cancelled || terminalErrorRef.current) return;
            terminalErrorRef.current = true;
            setLoading(false);
            setBuffering(false);
            setFatalError(errorState);
            emitEvent("error");
            // Defer teardown by a microtask when triggered from an XHR load event
            // so hls.js finishes its current callback before destroying loaders/timers.
            queueMicrotask(() => {
                if (!cancelled) {
                    teardownMediaPipeline();
                }
            });
        };

        const buildNonRetryableState = (reason: NonRetryableReason): FatalErrorState => {
            if (isAniFam) {
                return {
                    kind: "anifam_access",
                    message: "Try another provider. 😭",
                };
            }
            return {
                kind: "generic",
                message:
                    reason === "access_denied"
                        ? "The upstream media server rejected this stream."
                        : "This stream was blocked before playback could start.",
            };
        };

        const tryApplyStartOffset = () => {
            if (initialSeekDoneRef.current) return;
            const offset = startAtRef.current;
            if (offset > 5 && Number.isFinite(video.duration) && offset < video.duration - 5) {
                initialSeekDoneRef.current = true;
                try {
                    video.currentTime = offset;
                } catch {
                    // Ignore browsers that block pre-play seek.
                }
            }
        };

        const updateBuffered = () => {
            if (!video.buffered || video.buffered.length === 0) {
                setBufferedEnd(0);
                return;
            }
            const end = video.buffered.end(video.buffered.length - 1);
            setBufferedEnd(Number.isFinite(end) ? end : 0);
        };

        const onLoadedMetadata = () => {
            if (cancelled) return;
            setDuration(Number.isFinite(video.duration) ? video.duration : 0);
            tryApplyStartOffset();
            applySubtitleSelection(activeSubtitleIdRef.current);
        };
        const onCanPlay = () => {
            if (cancelled) return;
            setLoading(false);
            setBuffering(false);
            applySubtitleSelection(activeSubtitleIdRef.current);
        };
        const onWaiting = () => {
            if (cancelled) return;
            setBuffering(true);
        };
        const onPlayingEvent = () => {
            if (cancelled) return;
            setLoading(false);
            setBuffering(false);
            setPlaying(true);
            emitEvent("playing");
        };
        const onPauseEvent = () => {
            if (cancelled) return;
            setPlaying(false);
            emitEvent("paused");
        };
        const onTimeUpdate = () => {
            if (cancelled) return;
            setCurrentTime(video.currentTime || 0);
            if (Number.isFinite(video.duration)) {
                setDuration(video.duration);
            }
            updateBuffered();
            emitEvent("timeupdate");
        };
        const onSeeked = () => {
            if (cancelled) return;
            setCurrentTime(video.currentTime || 0);
            emitEvent("seeked");
        };
        const onEnded = () => {
            if (cancelled) return;
            setPlaying(false);
            emitEvent("completed");
        };
        const onVolumeChange = () => {
            if (cancelled) return;
            setMuted(video.muted);
            setVolume(video.volume);
        };
        const onNativeError = () => {
            if (cancelled || hls !== null || terminalErrorRef.current) return;
            terminalErrorRef.current = true;
            setLoading(false);
            setBuffering(false);
            setFatalError({
                kind: "generic",
                message: "The feed blinked. Retry if you're stubborn.",
            });
            emitEvent("error");
        };

        video.addEventListener("loadedmetadata", onLoadedMetadata);
        video.addEventListener("canplay", onCanPlay);
        video.addEventListener("waiting", onWaiting);
        video.addEventListener("playing", onPlayingEvent);
        video.addEventListener("pause", onPauseEvent);
        video.addEventListener("timeupdate", onTimeUpdate);
        video.addEventListener("seeked", onSeeked);
        video.addEventListener("ended", onEnded);
        video.addEventListener("volumechange", onVolumeChange);
        video.addEventListener("error", onNativeError);

        if (Hls.isSupported()) {
            hls = new Hls({
                enableWorker: true,
                lowLatencyMode: false,
                backBufferLength: 60,
                maxBufferLength: 30,
                manifestLoadingMaxRetry: 1,
                fragLoadingMaxRetry: 2,
                xhrSetup: (xhr) => {
                    xhr.withCredentials = false;
                    // Inspect non-2xx responses immediately so deterministic proxy denial
                    // responses (e.g. HTTP 502 with error="upstream_access_denied") fail
                    // fast before hls.js schedules internal retries.
                    xhr.addEventListener(
                        "load",
                        () => {
                            if (cancelled || terminalErrorRef.current || xhr.status < 400) {
                                return;
                            }
                            const reason = classifyHttpFailure(
                                xhr.status,
                                readXhrBodyCandidates(xhr)
                            );
                            if (reason) {
                                failPermanently(buildNonRetryableState(reason));
                            }
                        },
                        { once: true }
                    );
                },
            });
            hlsRef.current = hls;

            const syncQualities = () => {
                if (!hls || cancelled) return;
                const mapped: QualityOption[] = hls.levels
                    .map((level, index) => ({
                        index,
                        height: level.height || 0,
                        label: level.height
                            ? `${level.height}p`
                            : `${Math.round((level.bitrate || 0) / 1000)}k`,
                    }))
                    .sort((a, b) => b.height - a.height);
                setQualities(mapped);
            };

            const syncAudioTracks = () => {
                if (!hls || cancelled) return;
                const mapped: AudioOption[] = hls.audioTracks.map((track, index) => ({
                    index,
                    label: track.name || track.lang || `Track ${index + 1}`,
                    lang: track.lang || "und",
                }));
                setAudioTracks(mapped);
                setActiveAudioTrack(hls.audioTrack >= 0 ? hls.audioTrack : 0);
            };

            hls.on(Hls.Events.MANIFEST_PARSED, () => {
                if (cancelled) return;
                syncQualities();
                syncAudioTracks();
                setLoading(false);
                void video.play().catch(() => {
                    // Autoplay may be blocked by browser policy; user can tap Play.
                });
            });

            hls.on(Hls.Events.LEVEL_SWITCHED, (_evt, data) => {
                if (!hls || cancelled) return;
                const lvl = hls.levels[data.level];
                setDetectedHeight(lvl?.height || null);
            });

            hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => {
                syncAudioTracks();
            });

            hls.on(Hls.Events.AUDIO_TRACK_SWITCHED, (_evt, data) => {
                if (cancelled) return;
                setActiveAudioTrack(data.id);
            });

            hls.on(Hls.Events.ERROR, (_evt, data) => {
                if (cancelled || terminalErrorRef.current) return;

                // Fail fast on definitive HTTP 401/403 or structured proxy denial errors
                // even before hls.js escalates them to fatal after internal retries.
                if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
                    const nonRetryableReason = classifyHlsError(data);
                    if (nonRetryableReason) {
                        failPermanently(buildNonRetryableState(nonRetryableReason));
                        return;
                    }
                }

                if (!data.fatal) return;

                if (recoveryCountRef.current < MAX_RECOVERIES_PER_SOURCE) {
                    if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
                        recoveryCountRef.current += 1;
                        setBuffering(true);
                        hls?.startLoad();
                        return;
                    }
                    if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
                        recoveryCountRef.current += 1;
                        setBuffering(true);
                        hls?.recoverMediaError();
                        return;
                    }
                }

                failPermanently({
                    kind: "generic",
                    message:
                        data.type === Hls.ErrorTypes.NETWORK_ERROR
                            ? "The stream stopped answering. Probably dramatic, possibly offline."
                            : "The decoder lost its nerve on this feed.",
                });
            });

            hls.loadSource(source.streamUrl);
            hls.attachMedia(video);
        } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
            video.src = source.streamUrl;
            video.load();
            void video.play().catch(() => {
                // Autoplay may be blocked; tap Play manually.
            });
        } else {
            terminalErrorRef.current = true;
            setLoading(false);
            setFatalError({
                kind: "generic",
                message: "This browser refuses to speak HLS.",
            });
            emitEvent("error");
        }

        return () => {
            cancelled = true;
            video.removeEventListener("loadedmetadata", onLoadedMetadata);
            video.removeEventListener("canplay", onCanPlay);
            video.removeEventListener("waiting", onWaiting);
            video.removeEventListener("playing", onPlayingEvent);
            video.removeEventListener("pause", onPauseEvent);
            video.removeEventListener("timeupdate", onTimeUpdate);
            video.removeEventListener("seeked", onSeeked);
            video.removeEventListener("ended", onEnded);
            video.removeEventListener("volumechange", onVolumeChange);
            video.removeEventListener("error", onNativeError);

            teardownMediaPipeline();
        };
    }, [applySubtitleSelection, emitEvent, isAniFam, reloadToken, source.streamUrl]);

    // Fullscreen change listener (standard + Escape on fallback maximized).
    useEffect(() => {
        const onFsChange = () => {
            const active = document.fullscreenElement === containerRef.current;
            setIsFullscreen(active);
            if (!active) {
                setIsMaximized(false);
            }
        };
        const onWindowKey = (e: KeyboardEvent) => {
            if (e.key === "Escape") {
                setMenuOpen(false);
                setIsMaximized(false);
            }
        };
        document.addEventListener("fullscreenchange", onFsChange);
        window.addEventListener("keydown", onWindowKey);
        return () => {
            document.removeEventListener("fullscreenchange", onFsChange);
            window.removeEventListener("keydown", onWindowKey);
        };
    }, []);

    const togglePlay = useCallback(() => {
        const video = videoRef.current;
        if (!video) return;
        if (video.paused || video.ended) {
            void video.play().catch(() => {});
        } else {
            video.pause();
        }
        scheduleHideControls();
    }, [scheduleHideControls]);

    const toggleMute = useCallback(() => {
        const video = videoRef.current;
        if (!video) return;
        video.muted = !video.muted;
        scheduleHideControls();
    }, [scheduleHideControls]);

    const handleVolumeChange = useCallback(
        (nextVolume: number) => {
            const video = videoRef.current;
            if (!video) return;
            video.volume = nextVolume;
            video.muted = nextVolume === 0;
            scheduleHideControls();
        },
        [scheduleHideControls]
    );

    const handleSeek = useCallback(
        (nextTime: number) => {
            const video = videoRef.current;
            if (!video || !Number.isFinite(nextTime)) return;
            video.currentTime = Math.max(0, Math.min(duration || 0, nextTime));
            setCurrentTime(video.currentTime);
            scheduleHideControls();
        },
        [duration, scheduleHideControls]
    );

    const toggleFullscreen = useCallback(async () => {
        const container = containerRef.current;
        const video = videoRef.current;
        if (!container) return;

        if (document.fullscreenElement === container) {
            await document.exitFullscreen().catch(() => {});
            return;
        }
        if (isMaximized) {
            setIsMaximized(false);
            return;
        }

        if (typeof container.requestFullscreen === "function") {
            try {
                await container.requestFullscreen();
                return;
            } catch {
                // Fall through to mobile/CSS fallback.
            }
        }
        if (video && typeof video.webkitEnterFullscreen === "function") {
            try {
                video.webkitEnterFullscreen();
                return;
            } catch {
                // Fall through to CSS maximized mode.
            }
        }
        setIsMaximized(true);
    }, [isMaximized]);

    const handleKeyDown = useCallback(
        (event: ReactKeyboardEvent<HTMLDivElement>) => {
            const target = event.target as HTMLElement | null;
            if (target?.tagName === "INPUT") return;

            if (event.key === " " || event.key.toLowerCase() === "k") {
                event.preventDefault();
                togglePlay();
            } else if (event.key.toLowerCase() === "m") {
                event.preventDefault();
                toggleMute();
            } else if (event.key.toLowerCase() === "f") {
                event.preventDefault();
                void toggleFullscreen();
            } else if (event.key === "ArrowLeft") {
                event.preventDefault();
                handleSeek(currentTime - 10);
            } else if (event.key === "ArrowRight") {
                event.preventDefault();
                handleSeek(currentTime + 10);
            }
        },
        [currentTime, handleSeek, toggleFullscreen, toggleMute, togglePlay]
    );

    const selectQuality = (levelIndex: number) => {
        setActiveQuality(levelIndex);
        if (hlsRef.current) {
            hlsRef.current.currentLevel = levelIndex;
        }
        setMenuOpen(false);
    };

    const selectAudio = (trackIndex: number) => {
        setActiveAudioTrack(trackIndex);
        if (hlsRef.current) {
            hlsRef.current.audioTrack = trackIndex;
        }
        setMenuOpen(false);
    };

    const selectSubtitle = (subId: string | null) => {
        setSubtitleChoice({ streamUrl: source.streamUrl, id: subId });
        applySubtitleSelection(subId);
        setMenuOpen(false);
    };

    // Active skip interval check.
    const activeSkip = useMemo(() => {
        const skip = source.skip;
        if (!skip) return null;
        if (
            skip.introStart !== null &&
            skip.introEnd !== null &&
            currentTime >= skip.introStart &&
            currentTime < skip.introEnd
        ) {
            return { label: "Skip intro", target: skip.introEnd };
        }
        if (
            skip.outroStart !== null &&
            skip.outroEnd !== null &&
            currentTime >= skip.outroStart &&
            currentTime < skip.outroEnd
        ) {
            return { label: "Skip outro", target: skip.outroEnd };
        }
        return null;
    }, [currentTime, source.skip]);

    const progressPct = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0;
    const bufferedPct = duration > 0 ? Math.min(100, (bufferedEnd / duration) * 100) : 0;

    const qualityBadge = useMemo(() => {
        if (activeQuality >= 0) {
            const picked = qualities.find((q) => q.index === activeQuality);
            if (picked) return picked.label;
        }
        if (detectedHeight) return `${detectedHeight}p`;
        return source.quality ?? "HLS";
    }, [activeQuality, detectedHeight, qualities, source.quality]);

    const hasMenuOptions =
        qualities.length > 0 || audioTracks.length > 1 || source.subtitles.length > 0;

    const wrapperClass = [
        "af-player",
        !effectiveControlsVisible ? "af-player--controls-hidden" : "",
        isMaximized ? "af-player--maximized" : "",
    ]
        .filter(Boolean)
        .join(" ");

    const menuNode = menuOpen && hasMenuOptions ? (
        <>
            <div
                className="af-player__menu-backdrop"
                onClick={() => setMenuOpen(false)}
                aria-hidden="true"
            />
            <div
                className="af-player__menu"
                role="dialog"
                aria-label="Playback settings"
            >
                <div className="af-player__menu-header">
                    <span className="af-player__menu-title">FEED // CONFIG</span>
                    <button
                        type="button"
                        className="af-player__menu-close"
                        onClick={() => setMenuOpen(false)}
                        aria-label="Close settings"
                    >
                        <X size={15} />
                    </button>
                </div>

                <div className="af-player__menu-tabs">
                    <button
                        type="button"
                        className={`af-player__menu-tab${menuTab === "subtitles" ? " active" : ""}`}
                        onClick={() => setMenuTab("subtitles")}
                    >
                        Subs
                    </button>
                    {audioTracks.length > 1 && (
                        <button
                            type="button"
                            className={`af-player__menu-tab${menuTab === "audio" ? " active" : ""}`}
                            onClick={() => setMenuTab("audio")}
                        >
                            Audio
                        </button>
                    )}
                    {qualities.length > 0 && (
                        <button
                            type="button"
                            className={`af-player__menu-tab${menuTab === "quality" ? " active" : ""}`}
                            onClick={() => setMenuTab("quality")}
                        >
                            Quality
                        </button>
                    )}
                </div>

                <div className="af-player__menu-list">
                    {menuTab === "subtitles" && (
                        <>
                            <button
                                type="button"
                                className={`af-player__menu-item${activeSubtitleId === null ? " active" : ""}`}
                                onClick={() => selectSubtitle(null)}
                            >
                                <span className="af-player__menu-label">Off</span>
                                {activeSubtitleId === null && <Check size={14} />}
                            </button>
                            {source.subtitles.map((sub) => {
                                const display = parseSubtitleDisplay(
                                    sub.label,
                                    sub.language
                                );
                                return (
                                    <button
                                        key={sub.id}
                                        type="button"
                                        title={sub.label}
                                        className={`af-player__menu-item${activeSubtitleId === sub.id ? " active" : ""}`}
                                        onClick={() => selectSubtitle(sub.id)}
                                    >
                                        <span className="af-player__menu-label">
                                            <span className="af-player__menu-primary">
                                                {display.primary}
                                            </span>
                                            {display.meta && (
                                                <span className="af-player__menu-meta">
                                                    {display.meta}
                                                </span>
                                            )}
                                        </span>
                                        {activeSubtitleId === sub.id && (
                                            <Check size={14} />
                                        )}
                                    </button>
                                );
                            })}
                            {source.subtitles.length === 0 && (
                                <p className="af-player__state-note">
                                    No subtitle tracks attached.
                                </p>
                            )}
                        </>
                    )}

                    {menuTab === "audio" &&
                        audioTracks.map((track) => (
                            <button
                                key={track.index}
                                type="button"
                                className={`af-player__menu-item${activeAudioTrack === track.index ? " active" : ""}`}
                                onClick={() => selectAudio(track.index)}
                            >
                                <span className="af-player__menu-label">
                                    {track.label}
                                </span>
                                {activeAudioTrack === track.index && (
                                    <Check size={14} />
                                )}
                            </button>
                        ))}

                    {menuTab === "quality" && (
                        <>
                            <button
                                type="button"
                                className={`af-player__menu-item${activeQuality === -1 ? " active" : ""}`}
                                onClick={() => selectQuality(-1)}
                            >
                                <span className="af-player__menu-label">
                                    <span className="af-player__menu-primary">Auto</span>
                                    {detectedHeight && (
                                        <span className="af-player__menu-meta">
                                            {detectedHeight}p
                                        </span>
                                    )}
                                </span>
                                {activeQuality === -1 && <Check size={14} />}
                            </button>
                            {qualities.map((q) => (
                                <button
                                    key={q.index}
                                    type="button"
                                    className={`af-player__menu-item${activeQuality === q.index ? " active" : ""}`}
                                    onClick={() => selectQuality(q.index)}
                                >
                                    <span className="af-player__menu-label">
                                        {q.label}
                                    </span>
                                    {activeQuality === q.index && <Check size={14} />}
                                </button>
                            ))}
                        </>
                    )}
                </div>
            </div>
        </>
    ) : null;

    const shouldPortalMenu =
        Boolean(menuNode) && isNarrowPortrait && !isFullscreen && typeof document !== "undefined";

    return (
        <div
            ref={containerRef}
            className={wrapperClass}
            tabIndex={0}
            onKeyDown={handleKeyDown}
            onMouseMove={scheduleHideControls}
            onTouchStart={scheduleHideControls}
            aria-label={title}
        >
            <video
                ref={videoRef}
                className="af-player__video"
                playsInline
                crossOrigin="anonymous"
                preload="metadata"
            >
                {source.subtitles.map((sub) => (
                    <track
                        key={sub.id}
                        kind="subtitles"
                        src={sub.url}
                        srcLang={sub.language}
                        label={sub.label}
                        default={sub.id === activeSubtitleId}
                    />
                ))}
            </video>

            <div
                className="af-player__tapzone"
                onClick={() => {
                    if (menuOpen) {
                        setMenuOpen(false);
                        return;
                    }
                    if (!controlsVisible && playing) {
                        scheduleHideControls();
                        return;
                    }
                    togglePlay();
                }}
                aria-hidden="true"
            />

            <div className="af-player__marks" aria-hidden="true">
                <span className="af-player__mark af-player__mark--tl" />
                <span className="af-player__mark af-player__mark--tr" />
            </div>

            <div className="af-player__top">
                <div className="af-player__title-wrap">
                    <span className="af-player__eyebrow">
                        EP {String(episode).padStart(2, "0")}
                    </span>
                    <p className="af-player__title">{title}</p>
                </div>
                <span className="af-player__badge">
                    <span className="af-player__dot" aria-hidden="true" />
                    <span>{source.serverName}</span>
                    <span className="af-player__badge-sep">//</span>
                    <span>{qualityBadge}</span>
                </span>
            </div>

            {!playing && !loading && !buffering && !fatalError && (
                <button
                    type="button"
                    className="af-player__center-play"
                    onClick={togglePlay}
                    aria-label="Play"
                >
                    <Play size={22} fill="currentColor" />
                </button>
            )}

            {(loading || buffering) && !fatalError && (
                <div className="af-player__state" aria-live="polite">
                    <div className="af-player__scan" aria-hidden="true">
                        <span />
                    </div>
                    <span className="af-player__signal">
                        {loading ? "SIGNAL // ACQUIRING" : "SIGNAL // BUFFERING"}
                    </span>
                    <p className="af-player__state-note">
                        {loading
                            ? "Negotiating with the stream."
                            : "Catching its breath."}
                    </p>
                </div>
            )}

            {fatalError && (
                <div
                    className={`af-player__state af-player__state--solid${
                        fatalError.kind === "anifam_access" ? " af-player__state--anifam-fail" : ""
                    }`}
                    role="alert"
                >
                    {fatalError.kind === "anifam_access" ? (
                        <div className="af-player__meme-card">
                            <span className="af-player__signal af-player__signal--err af-player__meme-status">
                                STATUS: NOT THE GOAT. NOT READY.
                            </span>
                            <h3 className="af-player__meme-headline">
                                BRO, THE ANIME IS NOT GOING ANYWHERE. 💀
                            </h3>
                            <p className="af-player__meme-copy">
                                You were so desperate to watch this show that you found a provider
                                that&apos;s still fighting for its life.
                            </p>
                            <p className="af-player__meme-copy">
                                AniFam isn&apos;t ready for production yet. Maybe let it finish its
                                character development first.
                            </p>
                            <p className="af-player__meme-cta">
                                {fatalError.message}
                            </p>
                            <div className="af-player__state-actions">
                                {onFallbackRequested && (
                                    <button
                                        type="button"
                                        className="af-player__action-btn"
                                        onClick={onFallbackRequested}
                                    >
                                        <span>Try another provider</span>
                                    </button>
                                )}
                                <button
                                    type="button"
                                    className="af-player__action-btn af-player__action-btn--ghost"
                                    onClick={() => setReloadToken((n) => n + 1)}
                                >
                                    <RotateCcw size={14} />
                                    <span>Retry</span>
                                </button>
                            </div>
                        </div>
                    ) : (
                        <>
                            <span className="af-player__signal af-player__signal--err">
                                FEED // INTERRUPTED
                            </span>
                            <p className="af-player__state-title">The feed blinked.</p>
                            <p className="af-player__state-note">{fatalError.message}</p>
                            <div className="af-player__state-actions">
                                <button
                                    type="button"
                                    className="af-player__action-btn"
                                    onClick={() => setReloadToken((n) => n + 1)}
                                >
                                    <RotateCcw size={14} />
                                    <span>Retry</span>
                                </button>
                                {onFallbackRequested && (
                                    <button
                                        type="button"
                                        className="af-player__action-btn af-player__action-btn--ghost"
                                        onClick={onFallbackRequested}
                                    >
                                        <span>Try another provider</span>
                                    </button>
                                )}
                            </div>
                        </>
                    )}
                </div>
            )}

            {activeSkip && !fatalError && (
                <button
                    type="button"
                    className="af-player__skip"
                    onClick={() => handleSeek(activeSkip.target)}
                >
                    <span>{activeSkip.label}</span>
                    <ArrowUpRight size={14} aria-hidden="true" />
                </button>
            )}

            {!shouldPortalMenu && menuNode}
            {shouldPortalMenu && menuNode && createPortal(menuNode, document.body)}

            <div className="af-player__controls">
                <div className="af-player__scrubber">
                    <div className="af-player__rail">
                        <div
                            className="af-player__buffered"
                            style={{ width: `${bufferedPct}%` }}
                        />
                        <div
                            className="af-player__progress"
                            style={{ width: `${progressPct}%` }}
                        />
                    </div>
                    <input
                        type="range"
                        className="af-player__range"
                        min={0}
                        max={duration > 0 ? duration : 0}
                        step={0.5}
                        value={Math.min(currentTime, duration || 0)}
                        onChange={(e) => handleSeek(Number(e.target.value))}
                        aria-label="Seek"
                    />
                </div>

                <div className="af-player__row">
                    <div className="af-player__group">
                        <button
                            type="button"
                            className="af-player__btn"
                            onClick={togglePlay}
                            aria-label={playing ? "Pause" : "Play"}
                        >
                            {playing ? <Pause size={18} /> : <Play size={18} />}
                        </button>

                        <div className="af-player__volume-wrap">
                            <button
                                type="button"
                                className="af-player__btn"
                                onClick={toggleMute}
                                aria-label={muted || volume === 0 ? "Unmute" : "Mute"}
                            >
                                {muted || volume === 0 ? (
                                    <VolumeX size={18} />
                                ) : (
                                    <Volume2 size={18} />
                                )}
                            </button>
                            <input
                                type="range"
                                className="af-player__volume"
                                min={0}
                                max={1}
                                step={0.05}
                                value={muted ? 0 : volume}
                                onChange={(e) => handleVolumeChange(Number(e.target.value))}
                                aria-label="Volume"
                            />
                        </div>

                        <span className="af-player__time">
                            <span>{formatTime(currentTime)}</span>
                            <span className="af-player__time-sep">//</span>
                            <span className="af-player__time-total">{formatTime(duration)}</span>
                        </span>
                    </div>

                    <div className="af-player__group">
                        {hasMenuOptions && (
                            <>
                                <button
                                    type="button"
                                    className="af-player__btn"
                                    aria-label="Subtitles"
                                    aria-expanded={menuOpen && menuTab === "subtitles"}
                                    onClick={() => {
                                        if (menuOpen && menuTab === "subtitles") {
                                            setMenuOpen(false);
                                        } else {
                                            setMenuTab("subtitles");
                                            setMenuOpen(true);
                                        }
                                    }}
                                >
                                    <Subtitles size={18} />
                                </button>
                                <button
                                    type="button"
                                    className="af-player__btn"
                                    aria-label="Quality and audio settings"
                                    aria-expanded={menuOpen && menuTab !== "subtitles"}
                                    onClick={() => {
                                        const preferredTab: MenuTab =
                                            qualities.length > 0
                                                ? "quality"
                                                : audioTracks.length > 1
                                                    ? "audio"
                                                    : "subtitles";
                                        if (menuOpen && menuTab === preferredTab) {
                                            setMenuOpen(false);
                                        } else {
                                            setMenuTab(preferredTab);
                                            setMenuOpen(true);
                                        }
                                    }}
                                >
                                    <SlidersHorizontal size={17} />
                                </button>
                            </>
                        )}

                        <button
                            type="button"
                            className="af-player__btn"
                            onClick={() => void toggleFullscreen()}
                            aria-label={isFullscreen || isMaximized ? "Exit fullscreen" : "Fullscreen"}
                        >
                            {isFullscreen || isMaximized ? (
                                <Minimize2 size={18} />
                            ) : (
                                <Maximize2 size={18} />
                            )}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
}
