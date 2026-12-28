"""Typed exception hierarchy for the Anivexa integration."""

from __future__ import annotations


class AnivexaError(Exception):
    """Base error for all Anivexa integration failures."""

    code: str = "anivexa_error"
    http_status: int = 500

    def __init__(self, message: str, *, provider: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "error": self.code,
            "message": self.message,
        }
        if self.provider:
            payload["provider"] = self.provider
        return payload


class AnivexaDisabledError(AnivexaError):
    code = "anivexa_disabled"
    http_status = 503


class AnivexaInvalidParameterError(AnivexaError):
    code = "invalid_parameter"
    http_status = 400


class AnivexaProviderUnavailableError(AnivexaError):
    code = "provider_unavailable"
    http_status = 404


class AnivexaProviderCooldownError(AnivexaError):
    code = "provider_cooling_down"
    http_status = 503


class AnivexaNotFoundError(AnivexaError):
    code = "not_found"
    http_status = 404


class AnivexaUpstreamError(AnivexaError):
    code = "upstream_error"
    http_status = 502


class AnivexaUpstreamTimeoutError(AnivexaUpstreamError):
    code = "upstream_timeout"
    http_status = 504


class AnivexaAuthenticationError(AnivexaUpstreamError):
    code = "upstream_auth_failed"
    http_status = 502


class AnivexaMalformedResponseError(AnivexaUpstreamError):
    code = "malformed_upstream_response"
    http_status = 502
