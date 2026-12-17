
import type { HeroData } from "../types/hero";

import { getHeroMovies } from "../services/api/hero";
import { preloadHero } from "./preloadHero";

let heroStartupPromise: Promise<HeroData[]> | null = null;

const HEROES_TO_PRELOAD = 2;

export function preloadHeroStartup(): Promise<HeroData[]> {
    if (heroStartupPromise) {
        return heroStartupPromise;
    }

    heroStartupPromise = (async () => {
        /*
         * Fetch hero data.
         */
        const heroes = await getHeroMovies();

        /*
         * Preload the initial hero artwork.
         *
         * IMPORTANT:
         * Both preloads are awaited.
         * Continue cannot activate while either
         * of these heroes is still loading.
         */
        await Promise.all(
            heroes
                .slice(0, HEROES_TO_PRELOAD)
                .map((hero) => preloadHero(hero))
        );

        return heroes;
    })().catch((error) => {
        /*
         * Clear the cached promise on failure,
         * allowing a subsequent attempt to retry.
         */
        heroStartupPromise = null;

        throw error;
    });

    return heroStartupPromise;
}
