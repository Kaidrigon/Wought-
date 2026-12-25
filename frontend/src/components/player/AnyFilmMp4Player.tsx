import {
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
    type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import {
    Check,
    Maximize2,
    Minimize2,
    Pause,
    Play,
    RotateCcw,
    SlidersHorizontal,
    Volume2,
    VolumeX,
    X,
} from "lucide-react";

import type {
    AnyFilmPlaybackEvent,
    AnyFilmPlaybackEventStatus,
    AnyFilmPlaybackSource,
} from "../../services/integrations/anyfilm";

import "./AnyFilmMp4Player.css";

type AnyFilmMp4PlayerProps = {
    sources: AnyFilmPlaybackSource[];
    initialSourceId?: string;
    anilistId: number;
    episode: number;
    title: string;
    eyebrow?: string;
    startAt?: number;
    onEvent?: (event: AnyFilmPlaybackEvent) => void;
    onFallbackRequested?: () => void;
};

type MenuTab = "quality" | "speed";

type WebkitVideoElement = HTMLVideoElement & {
    webkitEnterFullscreen?: () => void;
};

const SPEED_OPTIONS = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;
const CONTROLS_HIDE_DELAY_MS = 3500;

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

/**
 * Dedicated native HTML5 `<video>` player for MovieBox bounded MP4 Range playback.
 * Does NOT use hls.js, MediaSource, or Blob downloads.
 */
export default function AnyFilmMp4Player({
    sources,
    initialSourceId,
    anilistId,
    episode,
    title,
    eyebrow,
    startAt = 0,
    onEvent,
    onFallbackRequested,
}: AnyFilmMp4PlayerProps) {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const videoRef = useRef<WebkitVideoElement | null>(null);
    const hideTimerRef = useRef<number | null>(null);
    const onEventRef = useRef(onEvent);
    const pendingResumeRef = useRef<{ time: number; shouldPlay: boolean } | null>(
        startAt > 5 ? { time: startAt, shouldPlay: true } : null
    );
    const playbackRateRef = useRef(1);

    useEffect(() => {
        onEventRef.current = onEvent;
    }, [onEvent]);

    // Deduplicate qualities defensively so identical URLs never show duplicate options.
    const uniqueSources = useMemo(() => {
        const seen = new Set<string>();
        return sources.filter((src) => {
            if (!src.streamUrl || seen.has(src.streamUrl)) return false;
            seen.add(src.streamUrl);
            return true;
        });
    }, [sources]);

    const [selectedSourceId, setSelectedSourceId] = useState<string>(
        () => initialSourceId ?? uniqueSources[0]?.sourceId ?? ""
    );

    const activeSource = useMemo(
        () =>
            uniqueSources.find((src) => src.sourceId === selectedSourceId) ??
            uniqueSources[0] ??
            null,
        [selectedSourceId, uniqueSources]
    );

    const [reloadToken, setReloadToken] = useState(0);
    const [loading, setLoading] = useState(true);
    const [buffering, setBuffering] = useState(false);
    const [fatalError, setFatalError] = useState<string | null>(null);

    const [playing, setPlaying] = useState(false);
    const [currentTime, setCurrentTime] = useState(0);
    const [duration, setDuration] = useState(0);
    const [bufferedEnd, setBufferedEnd] = useState(0);
    const [muted, setMuted] = useState(false);
    const [volume, setVolume] = useState(1);
    const [playbackRate, setPlaybackRate] = useState(1);

    const [isFullscreen, setIsFullscreen] = useState(false);
    const [isMaximized, setIsMaximized] = useState(false);
    const [controlsVisible, setControlsVisible] = useState(true);

    const [menuOpen, setMenuOpen] = useState(false);
    const [menuTab, setMenuTab] = useState<MenuTab>(() =>
        uniqueSources.length > 1 ? "quality" : "speed"
    );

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

    const emitEvent = useCallback(
        (status: AnyFilmPlaybackEventStatus, timeVal?: number, durVal?: number) => {
            const video = videoRef.current;
            onEventRef.current?.({
                providerId: activeSource?.providerId ?? "moviebox",
                sourceId: activeSource?.sourceId ?? "",
                anilistId,
                episode,
                status,
                currentTime: Math.max(0, Number(timeVal ?? video?.currentTime ?? 0) || 0),
                duration: Math.max(0, Number(durVal ?? video?.duration ?? 0) || 0),
            });
        },
        [activeSource?.providerId, activeSource?.sourceId, anilistId, episode]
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

    // Core native MP4 playback lifecycle & clean source teardown.
    useEffect(() => {
        const video = videoRef.current;
        if (!video || !activeSource) return;

        let cancelled = false;

        const resetAndAttach = () => {
            video.pause();
            video.removeAttribute("src");
            video.load();
            video.src = activeSource.streamUrl;
            video.playbackRate = playbackRateRef.current;
            video.load();
        };

        const applyPendingResume = () => {
            const pending = pendingResumeRef.current;
            if (!pending) return;
            pendingResumeRef.current = null;
            if (
                pending.time > 0 &&
                Number.isFinite(video.duration) &&
                pending.time < Math.max(0, video.duration - 2)
            ) {
                try {
                    video.currentTime = pending.time;
                } catch {
                    // Ignore browsers blocking pre-play seek.
                }
            }
            if (pending.shouldPlay) {
                void video.play().catch(() => {});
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

        const onLoadStart = () => {
            if (cancelled) return;
            setLoading(true);
            setBuffering(false);
            setFatalError(null);
            setPlaying(false);
        };
        const onLoadedMetadata = () => {
            if (cancelled) return;
            setDuration(Number.isFinite(video.duration) ? video.duration : 0);
            setLoading(false);
            applyPendingResume();
        };
        const onCanPlay = () => {
            if (cancelled) return;
            setLoading(false);
            setBuffering(false);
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
            updateBuffered();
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
        const onError = () => {
            if (cancelled) return;
            setLoading(false);
            setBuffering(false);
            const code = video.error?.code;
            const message =
                code === 2
                    ? "The MP4 stream dropped mid-transfer. Retry if you're stubborn."
                    : code === 4
                        ? "This browser couldn't decode the MP4 response."
                        : "The feed blinked before it could settle.";
            setFatalError(message);
            emitEvent("error");
        };

        video.addEventListener("loadstart", onLoadStart);
        video.addEventListener("loadedmetadata", onLoadedMetadata);
        video.addEventListener("canplay", onCanPlay);
        video.addEventListener("waiting", onWaiting);
        video.addEventListener("playing", onPlayingEvent);
        video.addEventListener("pause", onPauseEvent);
        video.addEventListener("timeupdate", onTimeUpdate);
        video.addEventListener("seeked", onSeeked);
        video.addEventListener("ended", onEnded);
        video.addEventListener("volumechange", onVolumeChange);
        video.addEventListener("error", onError);

        resetAndAttach();

        return () => {
            cancelled = true;
            video.removeEventListener("loadstart", onLoadStart);
            video.removeEventListener("loadedmetadata", onLoadedMetadata);
            video.removeEventListener("canplay", onCanPlay);
            video.removeEventListener("waiting", onWaiting);
            video.removeEventListener("playing", onPlayingEvent);
            video.removeEventListener("pause", onPauseEvent);
            video.removeEventListener("timeupdate", onTimeUpdate);
            video.removeEventListener("seeked", onSeeked);
            video.removeEventListener("ended", onEnded);
            video.removeEventListener("volumechange", onVolumeChange);
            video.removeEventListener("error", onError);

            video.pause();
            video.removeAttribute("src");
            video.load();
        };
    }, [activeSource, emitEvent, reloadToken]);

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

    const handleSelectQuality = useCallback(
        (nextSourceId: string) => {
            if (!activeSource || nextSourceId === activeSource.sourceId) {
                setMenuOpen(false);
                return;
            }
            const video = videoRef.current;
            pendingResumeRef.current = {
                time: video?.currentTime ?? currentTime,
                shouldPlay: Boolean(video && !video.paused && !video.ended),
            };
            setSelectedSourceId(nextSourceId);
            setMenuOpen(false);
        },
        [activeSource, currentTime]
    );

    const handleSelectSpeed = useCallback((rate: number) => {
        playbackRateRef.current = rate;
        setPlaybackRate(rate);
        if (videoRef.current) {
            videoRef.current.playbackRate = rate;
        }
        setMenuOpen(false);
    }, []);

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

    const progressPct = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0;
    const bufferedPct = duration > 0 ? Math.min(100, (bufferedEnd / duration) * 100) : 0;
    const qualityBadge = activeSource?.quality ?? "MP4";

    const menuNode = menuOpen ? (
        <>
            <div
                className="amp-player__menu-backdrop"
                onClick={() => setMenuOpen(false)}
                aria-hidden="true"
            />
            <div
                className="amp-player__menu"
                role="dialog"
                aria-label="MP4 playback settings"
            >
                <div className="amp-player__menu-header">
                    <span className="amp-player__menu-title">FEED // MP4</span>
                    <button
                        type="button"
                        className="amp-player__menu-close"
                        onClick={() => setMenuOpen(false)}
                        aria-label="Close settings"
                    >
                        <X size={15} />
                    </button>
                </div>

                <div className="amp-player__menu-tabs">
                    <button
                        type="button"
                        className={`amp-player__menu-tab${menuTab === "quality" ? " active" : ""}`}
                        onClick={() => setMenuTab("quality")}
                    >
                        Quality
                    </button>
                    <button
                        type="button"
                        className={`amp-player__menu-tab${menuTab === "speed" ? " active" : ""}`}
                        onClick={() => setMenuTab("speed")}
                    >
                        Speed
                    </button>
                </div>

                <div className="amp-player__menu-list">
                    {menuTab === "quality" &&
                        uniqueSources.map((src) => (
                            <button
                                key={src.sourceId}
                                type="button"
                                className={`amp-player__menu-item${activeSource?.sourceId === src.sourceId ? " active" : ""}`}
                                onClick={() => handleSelectQuality(src.sourceId)}
                            >
                                <span>{src.quality ?? "MP4"}</span>
                                {activeSource?.sourceId === src.sourceId && <Check size={14} />}
                            </button>
                        ))}

                    {menuTab === "speed" &&
                        SPEED_OPTIONS.map((rate) => (
                            <button
                                key={rate}
                                type="button"
                                className={`amp-player__menu-item${playbackRate === rate ? " active" : ""}`}
                                onClick={() => handleSelectSpeed(rate)}
                            >
                                <span>{rate === 1 ? "1× (Normal)" : `${rate}×`}</span>
                                {playbackRate === rate && <Check size={14} />}
                            </button>
                        ))}
                </div>
            </div>
        </>
    ) : null;

    const shouldPortalMenu =
        Boolean(menuNode) && isNarrowPortrait && !isFullscreen && typeof document !== "undefined";

    const wrapperClass = [
        "amp-player",
        !effectiveControlsVisible ? "amp-player--controls-hidden" : "",
        isMaximized ? "amp-player--maximized" : "",
    ]
        .filter(Boolean)
        .join(" ");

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
                className="amp-player__video"
                playsInline
                preload="metadata"
            />

            <div
                className="amp-player__tapzone"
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

            <div className="amp-player__marks" aria-hidden="true">
                <span className="amp-player__mark amp-player__mark--tl" />
                <span className="amp-player__mark amp-player__mark--tr" />
            </div>

            <div className="amp-player__top">
                <div className="amp-player__title-wrap">
                    {eyebrow && <span className="amp-player__eyebrow">{eyebrow}</span>}
                    <p className="amp-player__title">{title}</p>
                </div>
                <span className="amp-player__badge">
                    <span className="amp-player__dot" aria-hidden="true" />
                    <span>{activeSource?.serverName ?? "MovieBox"}</span>
                    <span className="amp-player__badge-sep">//</span>
                    <span>{qualityBadge}</span>
                </span>
            </div>

            {!playing && !loading && !buffering && !fatalError && (
                <button
                    type="button"
                    className="amp-player__center-play"
                    onClick={togglePlay}
                    aria-label="Play"
                >
                    <Play size={22} fill="currentColor" />
                </button>
            )}

            {(loading || buffering) && !fatalError && (
                <div className="amp-player__state" aria-live="polite">
                    <div className="amp-player__scan" aria-hidden="true">
                        <span />
                    </div>
                    <span className="amp-player__signal">
                        {loading ? "SIGNAL // ACQUIRING" : "SIGNAL // BUFFERING"}
                    </span>
                    <p className="amp-player__state-note">
                        {loading ? "Pulling the first MP4 chunk." : "Catching its breath."}
                    </p>
                </div>
            )}

            {fatalError && (
                <div className="amp-player__state amp-player__state--solid" role="alert">
                    <span className="amp-player__signal amp-player__signal--err">
                        FEED // INTERRUPTED
                    </span>
                    <p className="amp-player__state-title">The feed blinked.</p>
                    <p className="amp-player__state-note">{fatalError}</p>
                    <div className="amp-player__state-actions">
                        <button
                            type="button"
                            className="amp-player__action-btn"
                            onClick={() => {
                                const video = videoRef.current;
                                if (video && video.currentTime > 0) {
                                    pendingResumeRef.current = {
                                        time: video.currentTime,
                                        shouldPlay: true,
                                    };
                                }
                                setReloadToken((n) => n + 1);
                            }}
                        >
                            <RotateCcw size={14} />
                            <span>Retry</span>
                        </button>
                        {onFallbackRequested && (
                            <button
                                type="button"
                                className="amp-player__action-btn amp-player__action-btn--ghost"
                                onClick={onFallbackRequested}
                            >
                                <span>Try another provider</span>
                            </button>
                        )}
                    </div>
                </div>
            )}

            {!shouldPortalMenu && menuNode}
            {shouldPortalMenu && menuNode && createPortal(menuNode, document.body)}

            <div className="amp-player__controls">
                <div className="amp-player__scrubber">
                    <div className="amp-player__rail">
                        <div
                            className="amp-player__buffered"
                            style={{ width: `${bufferedPct}%` }}
                        />
                        <div
                            className="amp-player__progress"
                            style={{ width: `${progressPct}%` }}
                        />
                    </div>
                    <input
                        type="range"
                        className="amp-player__range"
                        min={0}
                        max={duration > 0 ? duration : 0}
                        step={0.5}
                        value={Math.min(currentTime, duration || 0)}
                        onChange={(e) => handleSeek(Number(e.target.value))}
                        aria-label="Seek"
                    />
                </div>

                <div className="amp-player__row">
                    <div className="amp-player__group">
                        <button
                            type="button"
                            className="amp-player__btn"
                            onClick={togglePlay}
                            aria-label={playing ? "Pause" : "Play"}
                        >
                            {playing ? <Pause size={18} /> : <Play size={18} />}
                        </button>

                        <div className="amp-player__volume-wrap">
                            <button
                                type="button"
                                className="amp-player__btn"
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
                                className="amp-player__volume"
                                min={0}
                                max={1}
                                step={0.05}
                                value={muted ? 0 : volume}
                                onChange={(e) => handleVolumeChange(Number(e.target.value))}
                                aria-label="Volume"
                            />
                        </div>

                        <span className="amp-player__time">
                            <span>{formatTime(currentTime)}</span>
                            <span className="amp-player__time-sep">//</span>
                            <span className="amp-player__time-total">{formatTime(duration)}</span>
                        </span>
                    </div>

                    <div className="amp-player__group">
                        <button
                            type="button"
                            className="amp-player__btn"
                            aria-label="Quality and speed settings"
                            aria-expanded={menuOpen}
                            onClick={() => setMenuOpen((prev) => !prev)}
                        >
                            <SlidersHorizontal size={17} />
                        </button>

                        <button
                            type="button"
                            className="amp-player__btn"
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
