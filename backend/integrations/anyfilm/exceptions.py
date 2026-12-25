"""Typed exception hierarchy for the AnyFilm integration subsystem."""

from __future__ import annotations


class AnyFilmIntegrationError(Exception):
    """Base error for all AnyFilm integration failures."""

    code: str = "integration_error"
    http_status: int = 500

    def __init__(self, message: str, *, provider_id: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.provider_id = provider_id

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "error": self.code,
            "message": self.message,
        }
        if self.provider_id:
            payload["provider_id"] = self.provider_id
        return payload


class IntegrationsDisabledError(AnyFilmIntegrationError):
    code = "integrations_disabled"
    http_status = 503


class ProviderDisabledError(AnyFilmIntegrationError):
    code = "provider_disabled"
    http_status = 503


class ProviderNotFoundError(AnyFilmIntegrationError):
    code = "provider_not_found"
    http_status = 404


class DuplicateProviderError(AnyFilmIntegrationError):
    code = "duplicate_provider"
    http_status = 409


class UnsupportedOperationError(AnyFilmIntegrationError):
    code = "unsupported_operation"
    http_status = 501


class UpstreamError(AnyFilmIntegrationError):
    code = "upstream_error"
    http_status = 502


class UpstreamTimeoutError(UpstreamError):
    code = "upstream_timeout"
    http_status = 504


class UpstreamAccessError(UpstreamError):
    """Raised on upstream 401/403 responses; automatic fallback must NOT retry aggressively."""

    code = "upstream_access_denied"
    http_status = 502


class ProxyBlockedError(AnyFilmIntegrationError):
    code = "proxy_blocked"
    http_status = 403
