
import { useEffect, useState } from "react";

import OpeningTerminal from "../components/opening/OpeningTerminal";

import {
    initializeOpeningSystem,
    completeOpening,
} from "../services/opening/OpeningManager";

import { preloadHeroStartup } from "../utils/heroStartup";

import type { OpeningDecision } from "../types/opening";

interface CorporateOrientationProps {
    onComplete?: () => void;
}

function CorporateOrientation({
    onComplete,
}: CorporateOrientationProps) {
    const [decision, setDecision] =
        useState<OpeningDecision | null>(null);

    const [decisionReady, setDecisionReady] =
        useState(false);

    const [startupReady, setStartupReady] =
        useState(false);

    const [completing, setCompleting] =
        useState(false);

    /*
     * Run opening initialization and hero startup
     * independently.
     */
    useEffect(() => {
        let cancelled = false;

        /*
         * Determine whether an opening should appear.
         */
        initializeOpeningSystem()
            .then((result) => {
                if (cancelled) return;

                setDecision(result);
                setDecisionReady(true);
            })
            .catch((error) => {
                console.error(
                    "Opening initialization failed:",
                    error
                );

                if (cancelled) return;

                setDecision(null);
                setDecisionReady(true);
            });

        /*
         * Preload hero data and initial hero artwork.
         *
         * This must finish before Continue becomes
         * available.
         */
        preloadHeroStartup()
            .then(() => {
                if (cancelled) return;

                setStartupReady(true);
            })
            .catch((error) => {
                console.error(
                    "Hero startup preload failed:",
                    error
                );

                /*
                 * Fail open if the preload fails.
                 *
                 * We don't want a network failure
                 * trapping someone on the opening page.
                 */
                if (cancelled) return;

                setStartupReady(true);
            });

        return () => {
            cancelled = true;
        };
    }, []);

    const shouldShowOpening =
        decision?.shouldShowOpening === true;

    /*
     * When no opening is required, wait for startup
     * to settle and then mount the real application.
     */
    useEffect(() => {
        if (
            decisionReady &&
            startupReady &&
            !shouldShowOpening
        ) {
            onComplete?.();
        }
    }, [
        decisionReady,
        startupReady,
        shouldShowOpening,
        onComplete,
    ]);

    /*
     * Wait for the opening decision.
     */
    if (!decisionReady) {
        return null;
    }

    /*
     * Nothing to display.
     */
    if (!decision || !decision.shouldShowOpening) {
        return null;
    }

    /*
     * Select a random joke.
     */
    const joke =
        decision.jokes.length > 0
            ? decision.jokes[
                Math.floor(
                    Math.random() *
                    decision.jokes.length
                )
            ].text
            : "";

    /*
     * Complete the opening.
     */
    const handleContinue = async () => {
        if (
            completing ||
            !startupReady
        ) {
            return;
        }

        setCompleting(true);

        try {
            await completeOpening(decision);

            onComplete?.();
        } catch (error) {
            console.error(
                "Failed to complete opening:",
                error
            );

            setCompleting(false);
        }
    };

    return (
        <OpeningTerminal
            title="Corporate Orientation"
            joke={joke}
            ready={
                startupReady &&
                !completing
            }
            onContinue={handleContinue}
        />
    );
}

export default CorporateOrientation;
