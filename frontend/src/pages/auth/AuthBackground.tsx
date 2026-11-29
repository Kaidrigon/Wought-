
import { useEffect, useState } from "react";
import { Ascii } from "ascii.rest/react";

import "./AuthBackground.css";

const SCENES = [
    {
        id: "alpine-dawn",
        name: "Alpine Dawn",
    },
    {
        id: "deep-reef",
        name: "Deep Reef",
    },
    {
        id: "kyoto-dusk",
        name: "Kyoto Dusk",
    },
    {
        id: "ocean-sunset",
        name: "Ocean Sunset",
    },
] as const;

const SCENE_DURATION = 14000;

interface SceneLayerProps {
    scene: (typeof SCENES)[number];
    outgoing?: boolean;
}

function SceneLayer({
    scene,
    outgoing = false,
}: SceneLayerProps) {
    return (
        <div
            className={[
                "auth-background__scene",
                outgoing
                    ? "auth-background__scene--outgoing"
                    : "auth-background__scene--active",
            ].join(" ")}
            aria-hidden="true"
        >
            <Ascii
                piece={scene.id}
                label={scene.name}
                style={{
                    width: "100%",
                }}
            />
        </div>
    );
}

export default function AuthBackground() {
    const [activeScene, setActiveScene] = useState(0);

    const [previousScene, setPreviousScene] =
        useState<number | null>(null);

    const [reducedMotion, setReducedMotion] =
        useState(false);

    // Detect the user's motion preference.
    useEffect(() => {
        const mediaQuery = window.matchMedia(
            "(prefers-reduced-motion: reduce)"
        );

        const updatePreference = () => {
            setReducedMotion(mediaQuery.matches);
        };

        updatePreference();

        mediaQuery.addEventListener(
            "change",
            updatePreference
        );

        return () => {
            mediaQuery.removeEventListener(
                "change",
                updatePreference
            );
        };
    }, []);

    // Automatically transition between scenes.
    useEffect(() => {
        if (reducedMotion) return;

        const rotation = window.setTimeout(() => {
            setPreviousScene(activeScene);

            setActiveScene(
                (activeScene + 1) % SCENES.length
            );
        }, SCENE_DURATION);

        return () => {
            window.clearTimeout(rotation);
        };
    }, [activeScene, reducedMotion]);

    // Remove the outgoing scene after its fade.
    useEffect(() => {
        if (previousScene === null) return;

        const cleanup = window.setTimeout(() => {
            setPreviousScene(null);
        }, 1900);

        return () => {
            window.clearTimeout(cleanup);
        };
    }, [previousScene]);

    return (
        <div className="auth-background">
            <div className="auth-background__scenes">

                <SceneLayer
                    key={SCENES[activeScene].id}
                    scene={SCENES[activeScene]}
                />

                {previousScene !== null && (
                    <SceneLayer
                        key={`outgoing-${SCENES[previousScene].id}`}
                        scene={SCENES[previousScene]}
                        outgoing
                    />
                )}

            </div>

            {/* Atmospheric colour treatment */}
            <div className="auth-background__veil" />

            {/* Subtle cinematic texture */}
            <div className="auth-background__texture" />

            {/* Edge shading */}
            <div className="auth-background__vignette" />

        </div>
    );
}
