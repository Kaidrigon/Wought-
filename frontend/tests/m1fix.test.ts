import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { resolvePersonCreditRoute } from "../src/utils/creditRoute.ts";
import { ApiHttpError, classifyRequestError } from "../src/utils/httpErrors.ts";

describe("HTTP / network error classification", () => {
    it("renders true 404 errors with existing Wought+ not-found copy", () => {
        const detail = classifyRequestError(new ApiHttpError("Not found", 404), "detail");
        assert.equal(detail.kind, "not_found");
        assert.equal(detail.badge, "404");
        assert.equal(detail.heading, "You broke it.");

        const person = classifyRequestError(new ApiHttpError("Not found", 404), "person");
        assert.equal(person.kind, "not_found");
        assert.equal(person.badge, "404");
        assert.equal(person.heading, "Who the hell is this?");
    });

    it("does not disguise 401/403 errors as 404", () => {
        const unauth = classifyRequestError(new ApiHttpError("Unauthorized", 401), "detail");
        assert.equal(unauth.kind, "unauthorized");
        assert.equal(unauth.badge, "401");

        const forbidden = classifyRequestError(new ApiHttpError("Forbidden", 403), "person");
        assert.equal(forbidden.kind, "forbidden");
        assert.equal(forbidden.badge, "403");
    });

    it("classifies 5xx responses as server errors", () => {
        const err = classifyRequestError(new ApiHttpError("Bad Gateway", 502), "detail");
        assert.equal(err.kind, "server_error");
        assert.equal(err.status, 502);
        assert.equal(err.badge, "502");
    });

    it("classifies network and CORS failures as network errors instead of 404", () => {
        const fetchErr = classifyRequestError(new TypeError("Failed to fetch"), "detail");
        assert.equal(fetchErr.kind, "network");
        assert.equal(fetchErr.badge, "NET");
        assert.notEqual(fetchErr.badge, "404");

        const corsMsg = classifyRequestError(new Error("NetworkError when attempting to fetch resource."), "person");
        assert.equal(corsMsg.kind, "network");
        assert.equal(corsMsg.badge, "NET");
    });
});

describe("anime and cinema credit route resolution", () => {
    it("maps anime credits to existing /anime/tv/:id or /anime/movie/:id routes", () => {
        assert.equal(resolvePersonCreditRoute(154587, "anime", true), "/anime/tv/154587");
        assert.equal(resolvePersonCreditRoute(154587, "tv", true), "/anime/tv/154587");
        assert.equal(resolvePersonCreditRoute(21519, "movie", true), "/anime/movie/21519");
        assert.equal(resolvePersonCreditRoute(21519, "MOVIE", true), "/anime/movie/21519");
    });

    it("returns null for non-anime or invalid anime credit media types", () => {
        assert.equal(resolvePersonCreditRoute(123, "manga", true), null);
        assert.equal(resolvePersonCreditRoute(123, null, true), null);
        assert.equal(resolvePersonCreditRoute(0, "anime", true), null);
        assert.equal(resolvePersonCreditRoute(-5, "anime", true), null);
        assert.equal(resolvePersonCreditRoute(NaN, "anime", true), null);
    });

    it("preserves cinema movie and tv routes and rejects unknown types", () => {
        assert.equal(resolvePersonCreditRoute(550, "movie", false), "/cinema/movie/550");
        assert.equal(resolvePersonCreditRoute(1396, "tv", false), "/cinema/tv/1396");
        assert.equal(resolvePersonCreditRoute(999, "person", false), null);
        assert.equal(resolvePersonCreditRoute(999, undefined, false), null);
    });
});
