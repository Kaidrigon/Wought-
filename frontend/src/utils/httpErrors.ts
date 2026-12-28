export class ApiHttpError extends Error {
    readonly status: number;

    constructor(message: string, status: number) {
        super(message);
        this.name = "ApiHttpError";
        this.status = status;
    }
}

export type HttpErrorKind =
    | "not_found"
    | "unauthorized"
    | "forbidden"
    | "server_error"
    | "network"
    | "client_error"
    | "unknown";

export type ClassifiedHttpError = {
    kind: HttpErrorKind;
    status: number | null;
    badge: string;
    heading: string;
    message: string;
};

function isNetworkOrCorsError(error: unknown): boolean {
    if (error instanceof TypeError) {
        return true;
    }
    if (error instanceof Error) {
        const msg = error.message.toLowerCase();
        return (
            msg.includes("failed to fetch") ||
            msg.includes("networkerror") ||
            msg.includes("network request failed") ||
            msg.includes("load failed")
        );
    }
    return false;
}

function getHttpStatus(error: unknown): number | null {
    if (error instanceof ApiHttpError && Number.isFinite(error.status)) {
        return error.status;
    }
    if (error && typeof error === "object" && "status" in error) {
        const raw = (error as { status?: unknown }).status;
        if (typeof raw === "number" && Number.isFinite(raw)) {
            return raw;
        }
    }
    return null;
}

/**
 * Classifies API / network / CORS failures accurately so non-404 errors are
 * never disguised as "404 Not Found" in DetailPage or PersonDetailPage.
 */
export function classifyRequestError(
    error: unknown,
    context: "detail" | "person"
): ClassifiedHttpError {
    const status = getHttpStatus(error);
    const fallbackMessage =
        error instanceof Error && error.message.trim()
            ? error.message.trim()
            : "Something went wrong while loading this page.";

    if (status === 404) {
        if (context === "person") {
            return {
                kind: "not_found",
                status: 404,
                badge: "404",
                heading: "Who the hell is this?",
                message:
                    "Either this person doesn't exist, or the Wought+ archives decided to stop cooperating.",
            };
        }
        return {
            kind: "not_found",
            status: 404,
            badge: "404",
            heading: "You broke it.",
            message:
                "i built this entire site with my own thumb licking, pp jorking hands and THIS is how you repay me? just go home you broke my heart a little",
        };
    }

    if (status === 401) {
        return {
            kind: "unauthorized",
            status: 401,
            badge: "401",
            heading: "Sign in required.",
            message: "Your session is missing or expired. Please sign in and try again.",
        };
    }

    if (status === 403) {
        return {
            kind: "forbidden",
            status: 403,
            badge: "403",
            heading: "Access denied.",
            message: "You don't have permission to access this resource right now.",
        };
    }

    if (status !== null && status >= 500) {
        return {
            kind: "server_error",
            status,
            badge: String(status),
            heading: "The server blinked.",
            message: "The Wought+ backend returned a server error. Please try again shortly.",
        };
    }

    if (status !== null && status >= 400) {
        return {
            kind: "client_error",
            status,
            badge: String(status),
            heading: "Request rejected.",
            message: fallbackMessage,
        };
    }

    if (isNetworkOrCorsError(error)) {
        return {
            kind: "network",
            status: null,
            badge: "NET",
            heading: "Connection interrupted.",
            message:
                "Could not reach the Wought+ API. Check your internet connection or try again shortly.",
        };
    }

    return {
        kind: "unknown",
        status: null,
        badge: "ERR",
        heading: context === "person" ? "Could not load person." : "Could not load title.",
        message: fallbackMessage,
    };
}
