
import type {
    CatalogSource,
    CatalogSourceId,
} from "./types";

const catalogSources = new Map<
    CatalogSourceId,
    CatalogSource
>();

export function registerCatalogSource(
    source: CatalogSource
): void {
    if (catalogSources.has(source.id)) {
        throw new Error(
            `Catalogue source "${source.id}" is already registered.`
        );
    }

    catalogSources.set(source.id, source);
}

export function replaceCatalogSource(
    source: CatalogSource
): void {
    catalogSources.set(source.id, source);
}

export function unregisterCatalogSource(
    sourceId: CatalogSourceId
): boolean {
    return catalogSources.delete(sourceId);
}

export function getCatalogSource(
    sourceId: CatalogSourceId
): CatalogSource | undefined {
    return catalogSources.get(sourceId);
}

export function getRegisteredCatalogSources(): CatalogSource[] {
    return Array.from(catalogSources.values());
}

export function getRegisteredCatalogSourceIds(): CatalogSourceId[] {
    return Array.from(catalogSources.keys());
}

export function clearCatalogSources(): void {
    catalogSources.clear();
}
