"""Library exceptions. Every error AIWebKit raises on purpose derives from ``AIWebKitError``.

Every class carries a stable class-level ``code`` (``<group>.<condition>``), registered in
``ERROR_CODES``, so an agent can branch on the code and never on the message. Limit
violations derive from ``ResourceLimitError`` and carry ``limit_name``, ``limit_value``,
``observed_value`` and ``unit``. Errors survive a pickle round-trip, fields included.

Messages name the URL's host and the rule that was broken; they never contain page text,
API keys or query strings of a configured search endpoint.
"""

from __future__ import annotations

from typing import Any, ClassVar

__all__ = [
    "ERROR_CODES",
    "AIWebKitError",
    "ApprovalRequiredError",
    "BlockedAddressError",
    "BudgetExceededError",
    "ConnectError",
    "FetchError",
    "FetchTimeoutError",
    "HTTPStatusError",
    "InvalidParameterError",
    "PortNotAllowedError",
    "ProtocolError",
    "RedirectLoopError",
    "ResolveError",
    "ResourceLimitError",
    "RobotsDisallowedError",
    "SearchError",
    "SearchNotConfiguredError",
    "TooManyRedirectsError",
    "URLRejectedError",
    "UnsupportedContentTypeError",
]


class AIWebKitError(Exception):
    """Base class of all library errors."""

    code: ClassVar[str] = "error"

    def __reduce__(self) -> tuple[Any, ...]:
        return (self.__class__, self.args, dict(self.__dict__))

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping: the code, the message and the public fields."""
        out: dict[str, Any] = {"code": self.code, "message": str(self)}
        out.update({k: v for k, v in vars(self).items() if not k.startswith("_")})
        return out


class InvalidParameterError(AIWebKitError, ValueError):
    """An argument is not valid."""

    code: ClassVar[str] = "input.invalid_parameter"


class ApprovalRequiredError(AIWebKitError):
    """A gated capability (network access) was called without a person's approval."""

    code: ClassVar[str] = "gate.approval_required"


class FetchError(AIWebKitError):
    """A URL could not be fetched (base class of the fetch errors)."""

    code: ClassVar[str] = "fetch.failed"

    def __init__(self, message: str, *, host: str = "") -> None:
        super().__init__(message)
        self.host = host


class URLRejectedError(FetchError):
    """The URL is not allowed: not http(s), no host, credentials in it, an IP-literal trick."""

    code: ClassVar[str] = "fetch.url_rejected"


class PortNotAllowedError(FetchError):
    """The URL names a port that ``FetchPolicy.allowed_ports`` does not allow."""

    code: ClassVar[str] = "fetch.port_not_allowed"


class ResolveError(FetchError):
    """The host name could not be resolved."""

    code: ClassVar[str] = "fetch.resolve_failed"


class BlockedAddressError(FetchError):
    """The host resolves to an address that is not public (SSRF guard)."""

    code: ClassVar[str] = "fetch.blocked_address"


class ConnectError(FetchError):
    """The connection could not be made (refused, reset, TLS failure)."""

    code: ClassVar[str] = "fetch.connect_failed"


class FetchTimeoutError(FetchError):
    """Connecting or reading took longer than the limit."""

    code: ClassVar[str] = "fetch.timeout"


class ProtocolError(FetchError):
    """The server's answer is not valid HTTP, or is encoded in a way that is not supported."""

    code: ClassVar[str] = "fetch.protocol_error"


class TooManyRedirectsError(FetchError):
    """More redirects than ``FetchLimits.max_redirects``, without a repeated URL."""

    code: ClassVar[str] = "fetch.too_many_redirects"


class RedirectLoopError(FetchError):
    """The redirect chain returned to a URL already requested.

    v0 stores no cookies. A consent page that redirects until a cookie is set ends here;
    following more hops would not finish it, and cookie handling is not added.
    """

    code: ClassVar[str] = "fetch.redirect_loop"


class RobotsDisallowedError(FetchError):
    """The site's robots.txt does not allow this URL (or could not be read; RFC 9309)."""

    code: ClassVar[str] = "fetch.robots_disallowed"


class HTTPStatusError(FetchError):
    """The server answered with an error status (4xx or 5xx)."""

    code: ClassVar[str] = "fetch.http_status"

    def __init__(self, message: str, *, host: str = "", status: int = 0) -> None:
        super().__init__(message, host=host)
        self.status = status


class UnsupportedContentTypeError(FetchError):
    """The content type is not on the allow-list (PDF, images, binaries ...)."""

    code: ClassVar[str] = "fetch.unsupported_content_type"

    def __init__(self, message: str, *, host: str = "", content_type: str = "") -> None:
        super().__init__(message, host=host)
        self.content_type = content_type


class ResourceLimitError(AIWebKitError):
    """A configured resource limit was exceeded."""

    code: ClassVar[str] = "limit.exceeded"

    def __init__(
        self,
        message: str,
        *,
        limit_name: str = "",
        limit_value: int | float | None = None,
        observed_value: int | float | None = None,
        unit: str = "",
    ) -> None:
        super().__init__(message)
        self.limit_name = limit_name
        self.limit_value = limit_value
        self.observed_value = observed_value
        self.unit = unit


class BudgetExceededError(ResourceLimitError):
    """A research session's page, search or byte budget is used up."""

    code: ClassVar[str] = "limit.budget_exceeded"


class SearchNotConfiguredError(AIWebKitError):
    """No search provider is configured (see the environment variables in the docs)."""

    code: ClassVar[str] = "search.not_configured"


class SearchError(AIWebKitError):
    """The search provider failed or answered with something that cannot be read."""

    code: ClassVar[str] = "search.failed"


#: code -> exception class, for every error the library defines.
ERROR_CODES: dict[str, type[AIWebKitError]] = {
    c.code: c
    for c in (
        AIWebKitError,
        InvalidParameterError,
        ApprovalRequiredError,
        FetchError,
        URLRejectedError,
        PortNotAllowedError,
        ResolveError,
        BlockedAddressError,
        ConnectError,
        FetchTimeoutError,
        ProtocolError,
        RedirectLoopError,
        TooManyRedirectsError,
        RobotsDisallowedError,
        HTTPStatusError,
        UnsupportedContentTypeError,
        ResourceLimitError,
        BudgetExceededError,
        SearchNotConfiguredError,
        SearchError,
    )
}
