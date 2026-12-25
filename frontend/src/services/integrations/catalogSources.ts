
import {
    replaceCatalogSource,
} from "./catalogRegistry";

import {
    tmdbSource,
} from "./sources/tmdbSource";

import {
    anilistSource,
} from "./sources/anilistSource";

export function registerDefaultCatalogSources(): void {
    replaceCatalogSource(tmdbSource);
    replaceCatalogSource(anilistSource);
}
