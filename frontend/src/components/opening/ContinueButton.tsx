
import { useEffect, useState } from "react";

import Cursor from "./Cursor";

import {
    continuePrompts,
} from "../../data/opening/buttons";

import {
    getRandomItem,
} from "../../utils/random";

interface ContinueButtonProps {
    ready: boolean;
    onClick?: () => void;
}

function ContinueButton({
    ready,
    onClick,
}: ContinueButtonProps) {
    const [prompt] = useState(() =>
        getRandomItem(continuePrompts)
    );

    const [displayedText, setDisplayedText] =
        useState("");

    const [typingFinished, setTypingFinished] =
        useState(false);

    const [activated, setActivated] =
        useState(false);

    /*
     * Type the continue prompt.
     */
    useEffect(() => {
        let index = 0;

        const interval = window.setInterval(() => {
            setDisplayedText(
                prompt.slice(0, index + 1)
            );

            index++;

            if (index >= prompt.length) {
                window.clearInterval(interval);

                setTypingFinished(true);
            }
        }, 28);

        return () => {
            window.clearInterval(interval);
        };
    }, [prompt]);

    /*
     * Activate only when BOTH conditions
     * have been satisfied:
     *
     * 1. Typing has finished.
     * 2. Startup data and initial artwork are ready.
     */
    const canContinue =
        typingFinished && ready;

    useEffect(() => {
        if (!canContinue) {
            setActivated(false);
            return;
        }

        const timeout = window.setTimeout(() => {
            setActivated(true);
        }, 180);

        return () => {
            window.clearTimeout(timeout);
        };
    }, [canContinue]);

    /*
     * Visual activation and actual click availability
     * are tied together.
     */
    const isActive =
        canContinue && activated && Boolean(onClick);

    return (
        <button
            type="button"
            className={
                isActive
                    ? "continue-button active"
                    : "continue-button"
            }
            onClick={isActive ? onClick : undefined}
            disabled={!isActive}
        >
            {displayedText}

            {!typingFinished && (
                <Cursor />
            )}
        </button>
    );
}

export default ContinueButton;
