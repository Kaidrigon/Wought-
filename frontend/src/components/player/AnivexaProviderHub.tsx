import {
    ChevronRight,
    Layers,
    Smartphone,
    Subtitles,
    TriangleAlert,
} from "lucide-react";

import type { ProviderSummary } from "../../platform/engine/engineTypes";
import type { AnimePlayerLanguage } from "../../services/player/animeTypes";

import "./AnivexaProviderHub.css";

type AnivexaProviderHubProps = {
    providers: ProviderSummary[];
    audio: AnimePlayerLanguage;
    onSelectProvider: (providerId: string) => void;
    onFallbackIframe: () => void;
};

function passiveHealthLabel(provider: ProviderSummary): {
    label: string;
    tone: "ready" | "warn" | "error";
} {
    if (!provider.enabled || provider.health.status === "disabled") {
        return { label: "Disabled", tone: "error" };
    }
    if (provider.health.coolingDown || provider.health.status === "cooling_down") {
        return { label: "Cooldown", tone: "warn" };
    }
    if (provider.health.status === "unhealthy") {
        return { label: "Unavailable", tone: "error" };
    }
    if (provider.health.status === "degraded") {
        return { label: "Degraded", tone: "warn" };
    }
    return { label: "Local", tone: "ready" };
}

/**
 * Instant local Anivexa provider hub.
 *
 * Reads ONLY from the in-memory `ProviderRegistry` snapshot supplied by the
 * Android native engine. Performs zero network requests and zero health probes
 * when opened; a provider is contacted only after the user explicitly selects it.
 */
export default function AnivexaProviderHub({
    providers,
    audio,
    onSelectProvider,
    onFallbackIframe,
}: AnivexaProviderHubProps) {
    return (
        <div
            className="anivexa-hub"
            role="region"
            aria-label="Anivexa provider hub"
        >
            <div className="anivexa-hub__header">
                <div className="anivexa-hub__title-group">
                    <span className="anivexa-hub__badge">
                        <Layers size={12} aria-hidden="true" />
                        <span>Anivexa Hub</span>
                    </span>
                    <span className="anivexa-hub__subtitle">
                        <Smartphone size={11} aria-hidden="true" />
                        <span>Device-native registry · {audio.toUpperCase()} selected</span>
                    </span>
                </div>
                <button
                    type="button"
                    className="anivexa-hub__fallback-btn"
                    onClick={onFallbackIframe}
                >
                    Switch to MegaPlay
                </button>
            </div>

            {providers.length === 0 ? (
                <div className="anivexa-hub__empty">
                    <TriangleAlert size={22} aria-hidden="true" />
                    <p>No Anivexa providers are registered on this device yet.</p>
                </div>
            ) : (
                <div className="anivexa-hub__grid" role="list">
                    {providers.map((provider) => {
                        const supportsRequestedAudio =
                            provider.capabilities.audioModes.includes(audio);
                        const hasDub = provider.capabilities.audioModes.includes("dub");
                        const health = passiveHealthLabel(provider);
                        const formats = provider.capabilities.formats
                            .map((f) => f.toUpperCase())
                            .join(" / ");

                        return (
                            <button
                                key={provider.providerId}
                                type="button"
                                role="listitem"
                                className={`anivexa-hub__card${
                                    supportsRequestedAudio ? "" : " anivexa-hub__card--audio-warn"
                                }`}
                                onClick={() => onSelectProvider(provider.providerId)}
                                aria-label={`Select ${provider.displayName} (${
                                    hasDub ? "SUB and DUB" : "SUB only"
                                }, ${formats || "HLS"})`}
                            >
                                <div className="anivexa-hub__card-top">
                                    <span className="anivexa-hub__provider-name">
                                        {provider.displayName}
                                    </span>
                                    <span
                                        className={`anivexa-hub__health anivexa-hub__health--${health.tone}`}
                                    >
                                        {health.label}
                                    </span>
                                </div>

                                <div className="anivexa-hub__tags">
                                    <span className="anivexa-hub__tag">
                                        {hasDub ? "SUB · DUB" : "SUB ONLY"}
                                    </span>
                                    {formats && (
                                        <span className="anivexa-hub__tag">{formats}</span>
                                    )}
                                    {provider.capabilities.subtitles && (
                                        <span className="anivexa-hub__tag anivexa-hub__tag--subs">
                                            <Subtitles size={10} aria-hidden="true" />
                                            <span>Subs</span>
                                        </span>
                                    )}
                                </div>

                                <div className="anivexa-hub__card-foot">
                                    <span className="anivexa-hub__hint">
                                        {supportsRequestedAudio
                                            ? "Tap to resolve on device"
                                            : `${audio.toUpperCase()} unavailable on ${provider.displayName}`}
                                    </span>
                                    <ChevronRight size={15} aria-hidden="true" />
                                </div>
                            </button>
                        );
                    })}
                </div>
            )}

            <p className="anivexa-hub__footnote">
                Providers are contacted only when selected. Audio tracks and providers never switch automatically.
            </p>
        </div>
    );
}
