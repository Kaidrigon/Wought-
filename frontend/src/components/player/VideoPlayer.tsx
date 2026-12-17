import { useCallback, useEffect, useRef, useState } from "react";
import { Maximize2, Minimize2 } from "lucide-react";

import "./VideoPlayer.css";

import { parsePlayerEvent } from "../../services/player/playerManager";
import type { PlayerEvent } from "../../services/player/types";

const HIDE_DELAY_MS = 3000;

type VideoPlayerProps = {
    url: string;
    title?: string;
    onEvent?: (event: PlayerEvent) => void;
};

export default function VideoPlayer({
    url,
    title = "Wought+ Player",
    onEvent,
}: VideoPlayerProps) {
    const containerRef = useRef<HTMLDivElement | null>(null);
    const hideTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const [isNativeFullscreen, setIsNativeFullscreen] = useState(false);
    const [isFallbackFullscreen, setIsFallbackFullscreen] = useState(false);
    const [controlsVisible, setControlsVisible] = useState(true);

    const isMaximized = isNativeFullscreen || isFallbackFullscreen;

    // --------------------------------
    // PLAYER EVENTS
    // --------------------------------

    useEffect(() => {
        const handleMessage = (event: MessageEvent) => {
            const playerEvent = parsePlayerEvent(event);
            if (!playerEvent) return;
            onEvent?.(playerEvent);
        };

        window.addEventListener("message", handleMessage);
        return () => window.removeEventListener("message", handleMessage);
    }, [onEvent]);

    // --------------------------------
    // HIDE TIMER + REVEAL
    // --------------------------------

    const clearHideTimer = useCallback(() => {
        if (hideTimerRef.current !== null) {
            clearTimeout(hideTimerRef.current);
            hideTimerRef.current = null;
        }
    }, []);

    // Show the button, then (only while maximized) schedule hiding it.
    const revealControls = useCallback(() => {
        setControlsVisible(true);
        clearHideTimer();

        if (!isMaximized) return;

        hideTimerRef.current = setTimeout(() => {
            setControlsVisible(false);
            hideTimerRef.current = null;
        }, HIDE_DELAY_MS);
    }, [isMaximized, clearHideTimer]);

    // Enter/exit maximize: show immediately, start timer when maximized.
    // The cleanup also covers unmount.
    useEffect(() => {
        if (!isMaximized) {
            setControlsVisible(true);
            clearHideTimer();
            return;
        }

        revealControls();
        return clearHideTimer;
    }, [isMaximized, revealControls, clearHideTimer]);

    // --------------------------------
    // KEYBOARD + ROTATE (parent document only)
    // --------------------------------

    useEffect(() => {
        if (!isMaximized) return;

        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape" && isFallbackFullscreen) {
                setIsFallbackFullscreen(false);
                return;
            }
            revealControls();
        };

        window.addEventListener("keydown", handleKeyDown);
        window.addEventListener("resize", revealControls); // rotation

        return () => {
            window.removeEventListener("keydown", handleKeyDown);
            window.removeEventListener("resize", revealControls);
        };
    }, [isMaximized, isFallbackFullscreen, revealControls]);

    // --------------------------------
    // NATIVE FULLSCREEN DETECTION
    // --------------------------------

    useEffect(() => {
        const handleFullscreenChange = () => {
            setIsNativeFullscreen(
                document.fullscreenElement === containerRef.current
            );
        };

        document.addEventListener("fullscreenchange", handleFullscreenChange);
        return () =>
            document.removeEventListener(
                "fullscreenchange",
                handleFullscreenChange
            );
    }, []);

    // --------------------------------
    // FALLBACK: LOCK PAGE SCROLL
    // --------------------------------

    useEffect(() => {
        if (!isFallbackFullscreen) return;

        const previousOverflow = document.body.style.overflow;
        document.body.style.overflow = "hidden";

        return () => {
            document.body.style.overflow = previousOverflow;
        };
    }, [isFallbackFullscreen]);

    // --------------------------------
    // TOGGLE
    // --------------------------------

    const handleFullscreen = async () => {
        const container = containerRef.current;
        if (!container) return;

        if (isNativeFullscreen) {
            try {
                await document.exitFullscreen();
            } catch (error) {
                console.error("Could not exit fullscreen:", error);
            }
            return;
        }

        if (isFallbackFullscreen) {
            setIsFallbackFullscreen(false);
            return;
        }

        try {
            if (typeof container.requestFullscreen === "function") {
                await container.requestFullscreen();
            } else {
                setIsFallbackFullscreen(true); // e.g. iPhone Safari
            }
        } catch (error) {
            console.warn("Native fullscreen unavailable. Using fallback.", error);
            setIsFallbackFullscreen(true);
        }
    };

    // --------------------------------
    // RENDER
    // --------------------------------

    return (
        <div
            ref={containerRef}
            className={[
                "video-player",
                isFallbackFullscreen ? "video-player--maximized" : "",
                isMaximized && !controlsVisible
                    ? "video-player--controls-hidden"
                    : "",
            ]
                .filter(Boolean)
                .join(" ")}
        >
            <iframe
                className="video-player__iframe"
                src={url}
                title={title}
                allowFullScreen
                allow="autoplay; fullscreen; picture-in-picture; encrypted-media"
                referrerPolicy="origin"
            />

            {/* The iframe eats pointer events, so this corner zone (above the
                iframe, below the button) is what wakes the button back up. */}
            {isMaximized && (
                <div
                    className="video-player__hotzone"
                    aria-hidden="true"
                    onPointerMove={revealControls}
                    onPointerDown={revealControls}
                />
            )}

            <button
                type="button"
                className="video-player__fullscreen"
                onClick={handleFullscreen}
                onPointerMove={revealControls}
                aria-label={isMaximized ? "Exit fullscreen" : "Enter fullscreen"}
                title={isMaximized ? "Exit fullscreen" : "Fullscreen"}
            >
                {isMaximized ? <Minimize2 size={20} /> : <Maximize2 size={20} />}
            </button>
        </div>
    );
}