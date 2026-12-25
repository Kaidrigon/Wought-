
import { API_BASE_URL } from "../api/api";

export type ApiRecord = Record<string, unknown>;

export function asRecord(value: unknown): ApiRecord {
    if (
        typeof value === "object" &&
        value !== null &&
        !Array.isArray(value)
    ) {
        return value as ApiRecord;
    }

    return {};
}

export function getString(
    record: ApiRecord,
    ...keys: string[]
): string | undefined {
    for (const key of keys) {
        const value = record[key];

        if (
            typeof value === "string" &&
            value.trim()
        ) {
            return value.trim();
        }

        if (typeof value === "number") {
            return String(value);
        }
    }

    return undefined;
}

export function getNumber(
    record: ApiRecord,
    ...keys: string[]
): number | undefined {
    for (const key of keys) {
        const value = record[key];

        if (
            typeof value === "number" &&
            Number.isFinite(value)
        ) {
            return value;
        }

        if (
            typeof value === "string" &&
            value.trim()
        ) {
            const parsed = Number(value);

            if (Number.isFinite(parsed)) {
                return parsed;
            }
        }
    }

    return undefined;
}

export function getArray(
    payload: unknown
): unknown[] {
    if (Array.isArray(payload)) {
        return payload;
    }

    const record = asRecord(payload);

    if (Array.isArray(record.results)) {
        return record.results;
    }

    if (Array.isArray(record.data)) {
        return record.data;
    }

    return [];
}

export function getNestedString(
    value: unknown,
    ...keys: string[]
): string | undefined {
    const record = asRecord(value);

    return getString(record, ...keys);
}

export function normalizeImage(
    value: unknown
): string | undefined {
    if (typeof value !== "string" || !value.trim()) {
        return undefined;
    }

    const image = value.trim();

    if (
        image.startsWith("https://") ||
        image.startsWith("http://") ||
        image.startsWith("data:")
    ) {
        return image;
    }

    if (image.startsWith("/")) {
        return `${API_BASE_URL}${image}`;
    }

    return image;
}

export function getGenres(
    value: unknown
): string[] | undefined {
    if (!Array.isArray(value)) {
        return undefined;
    }

    const genres = value
        .map((genre) => {
            if (typeof genre === "string") {
                return genre.trim();
            }

            return getString(asRecord(genre), "name");
        })
        .filter(
            (genre): genre is string =>
                Boolean(genre)
        );

    return genres.length > 0 ? genres : undefined;
}

export function getYear(
    record: ApiRecord,
    ...keys: string[]
): number | undefined {
    for (const key of keys) {
        const value = record[key];

        if (
            typeof value === "number" &&
            Number.isFinite(value)
        ) {
            return value;
        }

        if (typeof value === "string") {
            const match = value.match(/\b(19|20)\d{2}\b/);

            if (match) {
                return Number(match[0]);
            }
        }

        if (
            typeof value === "object" &&
            value !== null
        ) {
            const nestedYear = getNumber(
                asRecord(value),
                "year"
            );

            if (nestedYear !== undefined) {
                return nestedYear;
            }
        }
    }

    return undefined;
}

export function getApiError(
    payload: unknown,
    fallback: string
): string {
    const record = asRecord(payload);

    return getString(record, "detail", "message") ??
        fallback;
}

export function getMediaTitle(
    record: ApiRecord
): string | undefined {
    const directTitle = getString(
        record,
        "title",
        "name"
    );

    if (directTitle) {
        return directTitle;
    }

    const titleRecord = asRecord(record.title);

    return getString(
        titleRecord,
        "english",
        "userPreferred",
        "romaji",
        "native"
    );
}
