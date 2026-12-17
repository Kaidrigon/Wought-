
import {
    lazy,
    Suspense,
    useEffect,
    useRef,
    useState,
} from "react";

import type { ReactNode } from "react";

import Hero from "../components/hero/Hero";

import HeroNavigation
    from "../components/hero/HeroNavigation";

/*
 * Lazy-loaded homepage sections.
 */
const DonationJokeSection = lazy(
    () => import("../components/sections/DonationJokeSection")
);

const ContinueWatchingSection = lazy(
    () => import("../components/sections/ContinueWatchingSection")
);

const TrendingSection = lazy(
    () => import("../components/sections/TrendingSection")
);

const NowPlayingSection = lazy(
    () => import("../components/sections/NowPlayingSection")
);

import {
    useHero,
} from "../hooks/useHero";

import "./CinemaPage.css";

type HeroDirection =
    | "next"
    | "previous";

/*
 * Deferred section loader.
 *
 * The actual component is not mounted,
 * and its JavaScript chunk is not requested,
 * until the user approaches the section.
 */
interface DeferredSectionProps {
    children: ReactNode;
}

function DeferredSection({
    children,
}: DeferredSectionProps) {
    const [visible, setVisible] = useState(false);

    const triggerRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (visible) {
            return;
        }

        const element = triggerRef.current;

        if (!element) {
            return;
        }

        /*
         * Browser fallback.
         * Older browsers without IntersectionObserver
         * simply load the section normally.
         */
        if (typeof IntersectionObserver === "undefined") {
            setVisible(true);
            return;
        }

        const observer = new IntersectionObserver(
            ([entry]) => {
                if (entry.isIntersecting) {
                    setVisible(true);
                    observer.disconnect();
                }
            },
            {
                /*
                 * Start loading before the section
                 * actually enters the viewport.
                 */
                rootMargin: "600px 0px",
                threshold: 0,
            }
        );

        observer.observe(element);

        return () => {
            observer.disconnect();
        };
    }, [visible]);

    return (
        <>
            {!visible && (
                <div
                    ref={triggerRef}
                    aria-hidden="true"
                    style={{
                        width: "100%",
                        height: 1,
                        pointerEvents: "none",
                    }}
                />
            )}

            {visible && (
                <Suspense fallback={null}>
                    {children}
                </Suspense>
            )}
        </>
    );
}

export default function CinemaPage() {
    const {
        heroes,
        loading,
    } = useHero();

    const [
        activeIndex,
        setActiveIndex,
    ] = useState(0);

    const [
        direction,
        setDirection,
    ] = useState<HeroDirection>("next");

    const goToSlide = (
        nextIndex: number,
        nextDirection: HeroDirection
    ) => {
        if (
            heroes.length <= 1 ||
            nextIndex === activeIndex
        ) {
            return;
        }

        setDirection(nextDirection);

        setActiveIndex(nextIndex);
    };

    const goNext = () => {
        if (heroes.length <= 1) {
            return;
        }

        const nextIndex =
            (activeIndex + 1) %
            heroes.length;

        goToSlide(
            nextIndex,
            "next"
        );
    };

    const goPrevious = () => {
        if (heroes.length <= 1) {
            return;
        }

        const previousIndex =
            activeIndex === 0
                ? heroes.length - 1
                : activeIndex - 1;

        goToSlide(
            previousIndex,
            "previous"
        );
    };

    /*
     * Keep the hero as the priority.
     */
    if (
        loading ||
        heroes.length === 0
    ) {
        return null;
    }

    return (
        <main className="home-page">

            {/* Immediately loaded hero */}

            <section className="home-page__hero">

                <Hero
                    hero={
                        heroes[activeIndex]
                    }
                    direction={
                        direction
                    }
                />

                <HeroNavigation
                    activeIndex={
                        activeIndex
                    }
                    total={
                        heroes.length
                    }
                    onPrevious={
                        goPrevious
                    }
                    onNext={
                        goNext
                    }
                />

            </section>

            {/* Deferred homepage sections */}

            <div className="home-page__content">

                <DeferredSection>
                    <DonationJokeSection />
                </DeferredSection>

                <DeferredSection>
                    <ContinueWatchingSection />
                </DeferredSection>

                <DeferredSection>
                    <TrendingSection />
                </DeferredSection>

                <DeferredSection>
                    <NowPlayingSection />
                </DeferredSection>

            </div>

        </main>
    );
}
