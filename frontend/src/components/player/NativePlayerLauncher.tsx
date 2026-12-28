import {
    AlertCircle,
    Loader2,
    Play,
    RotateCcw,
    Smartphone,
    Subtitles,
} from "lucide-react";

import type { NormalizedStreamSource } from "../../platform/engine/engineTypes";
import type { AnimePlayerLanguage } from "../../services/player/animeTypes";
import {
    formatPlaybackTimestamp,
    type NativeLauncherPhase,
} from "./nativeLauncherUtils";

import "./NativePlayerLauncher.css";

type NativePlayerLauncherProps = {
    phase: NativeLauncherPhase;
    providerName: string;
    episode: number;
    title: string | null;
    artworkUrl: string | null;
    audio: AnimePlayerLanguage;
    source: NormalizedStreamSource | null;
    resumePositionSec: number;
    errorMessage: string | null;
    onPlay: () => void;
    onRetry: () => void;
    onFallbackIframe: () => void;
    onBackToHub?: () => void;
    onSwitchAudioToSub?: () => void;
    audioUnsupported?: boolean;
};

/**
 * Discoverable 16:9 Android Native Media3 launcher surface.
 *
 * Intentionally does NOT render a fake HTML `<video>` element: tapping Play
 * launches the real fullscreen AndroidX Media3 `PlayerView` Activity.
 */
export default function NativePlayerLauncher({
    phase,
    providerName,
    episode,
    title,
    artworkUrl,
    audio,
    source,
    resumePositionSec,
    errorMessage,
    onPlay,
    onRetry,
    onFallbackIframe,
    onBackToHub,
    onSwitchAudioToSub,
    audioUnsupported = false,
}: NativePlayerLauncherProps) {
    const hasResume = resumePositionSec >= 5;
    const resumeLabel = formatPlaybackTimestamp(resumePositionSec);
    const subtitleCount = source?.subtitles.length ?? 0;

    return (
        <div
            className={`native-launcher native-launcher--${phase}`}
            role="region"
            aria-label={`${providerName} native player`}
        >
            {artworkUrl && (
                <img
                    className="native-launcher__artwork"
                    src={artworkUrl}
                    alt=""
                    aria-hidden="true"
                />
            )}
            <div className="native-launcher__scrim" aria-hidden="true" />

            {/* Top metadata badges */}
            <div className="native-launcher__top">
                <span className="native-launcher__engine-badge">
                    <Smartphone size={12} aria-hidden="true" />
                    <span>Android Native · Media3</span>
                </span>

                <div className="native-launcher__pills">
                    {onBackToHub && (
                        <button
                            type="button"
                            className="native-launcher__pill native-launcher__pill--action"
                            onClick={onBackToHub}
                        >
                            Anivexa Hub
                        </button>
                    )}
                    <span className="native-launcher__pill native-launcher__pill--provider">
                        {providerName}
                    </span>
                    <span className="native-launcher__pill">
                        {audio.toUpperCase()}
                    </span>
                    {source?.quality && (
                        <span className="native-launcher__pill">
                            {source.quality}
                        </span>
                    )}
                    {subtitleCount > 0 && (
                        <span className="native-launcher__pill">
                            <Subtitles size={11} aria-hidden="true" />
                            <span>{subtitleCount}</span>
                        </span>
                    )}
                </div>
            </div>

            {/* Center interactive state */}
            <div className="native-launcher__center">
                {phase === "error" ? (
                    <div className="native-launcher__error">
                        <AlertCircle size={26} aria-hidden="true" />
                        <strong className="native-launcher__error-title">
                            {audioUnsupported
                                ? `${providerName} · ${audio.toUpperCase()} unavailable`
                                : `${providerName} unavailable`}
                        </strong>
                        <p className="native-launcher__error-message">
                            {errorMessage || "Unable to prepare native stream."}
                        </p>
                        <div className="native-launcher__actions">
                            {audioUnsupported && onSwitchAudioToSub ? (
                                <button
                                    type="button"
                                    className="native-launcher__btn native-launcher__btn--primary"
                                    onClick={onSwitchAudioToSub}
                                >
                                    Switch to SUB
                                </button>
                            ) : (
                                <button
                                    type="button"
                                    className="native-launcher__btn native-launcher__btn--primary"
                                    onClick={onRetry}
                                >
                                    <RotateCcw size={15} aria-hidden="true" />
                                    <span>Retry {providerName}</span>
                                </button>
                            )}
                            {onBackToHub && (
                                <button
                                    type="button"
                                    className="native-launcher__btn native-launcher__btn--secondary"
                                    onClick={onBackToHub}
                                >
                                    Back to Anivexa Hub
                                </button>
                            )}
                            <button
                                type="button"
                                className="native-launcher__btn native-launcher__btn--secondary"
                                onClick={onFallbackIframe}
                            >
                                Switch to MegaPlay
                            </button>
                        </div>
                    </div>
                ) : phase === "resolving" || phase === "launching" || phase === "idle" ? (
                    <div className="native-launcher__loading">
                        <Loader2 className="native-launcher__spinner" size={34} aria-hidden="true" />
                        <span className="native-launcher__status-text">
                            {phase === "launching"
                                ? "Opening Media3 native player..."
                                : phase === "resolving"
                                    ? `Resolving ${providerName} directly on device...`
                                    : `Preparing ${providerName}...`}
                        </span>
                    </div>
                ) : (
                    <button
                        type="button"
                        className="native-launcher__play-btn"
                        onClick={onPlay}
                        aria-label={
                            hasResume
                                ? `Resume Episode ${episode} from ${resumeLabel} in Media3 player`
                                : `Play Episode ${episode} in Media3 player`
                        }
                    >
                        <span className="native-launcher__play-circle">
                            <Play size={28} fill="currentColor" aria-hidden="true" />
                        </span>
                        <span className="native-launcher__play-label">
                            {hasResume ? `Resume from ${resumeLabel}` : "Play in Wought+ Player"}
                        </span>
                        <span className="native-launcher__play-sub">
                            {phase === "active"
                                ? "Ready · Tap to return to playback"
                                : "In-app native Media3 player · CC & audio built in"}
                        </span>
                    </button>
                )}
            </div>

            {/* Bottom info rail */}
            <div className="native-launcher__bottom">
                <div className="native-launcher__title-group">
                    <span className="native-launcher__ep-label">
                        EP {String(episode).padStart(2, "0")}
                    </span>
                    <span className="native-launcher__title">
                        {title || `Episode ${episode}`}
                    </span>
                </div>
                {source && (
                    <span className="native-launcher__server">
                        {source.serverName} · {source.format.toUpperCase()}
                    </span>
                )}
            </div>
        </div>
    );
}
