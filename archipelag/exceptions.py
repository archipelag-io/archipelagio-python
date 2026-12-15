"""
Archipelag SDK Exceptions

Custom exception classes for error handling.
"""

import re
from typing import Any, Optional


class ArchipelagError(Exception):
    """
    Base exception for all Archipelag SDK errors.

    For an API error: ``status_code`` is the HTTP status, ``code`` the
    API's short error code (such as ``"not_found"``) when it sent one,
    ``message`` its text, ``details`` any further fields (such as the
    fields that failed validation) and ``response_body`` the parsed body.
    """

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        response_body: Optional[Any] = None,
        *,
        code: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.response_body = response_body
        self.code = code
        self.details = details or {}

    @property
    def status(self) -> Optional[int]:
        """The HTTP status (same as ``status_code``)."""
        return self.status_code

    def __str__(self) -> str:
        if self.status_code:
            return f"[{self.status_code}] {self.message}"
        return self.message


class AuthenticationError(ArchipelagError):
    """Raised when authentication fails (invalid or missing API key)."""

    pass


class RateLimitError(ArchipelagError):
    """Raised when rate limit is exceeded."""

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        retry_after: Optional[int] = None,
        **kwargs: Any,
    ):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class InsufficientCreditsError(ArchipelagError):
    """Raised when the account has insufficient credits."""

    def __init__(
        self,
        message: str = "Insufficient credits",
        required: Optional[float] = None,
        available: Optional[float] = None,
        **kwargs: Any,
    ):
        super().__init__(message, **kwargs)
        self.required = required
        self.available = available


class JobFailedError(ArchipelagError):
    """Raised when a job fails during execution."""

    def __init__(
        self,
        message: str,
        job_id: Optional[str] = None,
        error_code: Optional[str] = None,
        **kwargs: Any,
    ):
        super().__init__(message, **kwargs)
        self.job_id = job_id
        self.error_code = error_code


class NotFoundError(ArchipelagError):
    """Raised when a resource is not found."""

    pass


class ValidationError(ArchipelagError):
    """Raised when request validation fails."""

    def __init__(
        self,
        message: str,
        errors: Optional[dict[str, list[str]]] = None,
        **kwargs: Any,
    ):
        if errors and "details" not in kwargs:
            kwargs["details"] = errors
        super().__init__(message, **kwargs)
        self.errors = errors or {}


# The input limit of tool (container) Cargos, in bytes of JSON
TOOL_INPUT_LIMIT_BYTES = 6 * 1024 * 1024


class InputTooLargeError(ValidationError):
    """
    Raised before submitting when a tool Job's input is over the limit
    (``archipelag.TOOL_INPUT_LIMIT``, 6 MB of JSON). ``size`` and ``limit`` are in bytes.
    """

    def __init__(self, size: int, limit: int = TOOL_INPUT_LIMIT_BYTES):
        super().__init__(
            f"Input is {_format_bytes(size)} as JSON, over the {_format_bytes(limit)} limit "
            f"for tool Cargos. Base64 makes files a third larger, so the files of one Job "
            f"can be about {_format_bytes(limit * 3 // 4)} together.",
            code="input_too_large",
            details={"size": size, "limit": limit},
        )
        self.size = size
        self.limit = limit


def _format_bytes(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB".replace(".0 MB", " MB")
    return f"{n / 1024:.1f} KB".replace(".0 KB", " KB")


class TimeoutError(ArchipelagError):
    """Raised when a request or job times out."""

    pass


class ConnectionError(ArchipelagError):
    """Raised when connection to the API fails."""

    pass


_CODE = re.compile(r"^[a-z][a-z0-9_]*$")


def parse_error_body(body: Any, fallback: str) -> tuple[str, Optional[str], dict[str, Any]]:
    """
    Read an API error body as ``(message, code, details)``. Understands:

    - ``{"error": "<code>", "message": "<text>", "details": {...}}``
    - ``{"error": "<text>"}`` (older endpoints)
    - ``{"error": {"message", "type", "code"}}`` (OpenAI-compatible endpoints)

    ``fallback`` (the response text) is the message for any other body.
    """
    if not isinstance(body, dict):
        return fallback, None, {}

    error = body.get("error")
    details: dict[str, Any] = {}
    raw_details = body.get("details", body.get("errors"))
    if isinstance(raw_details, dict):
        details = dict(raw_details)

    if isinstance(error, dict):
        message = error.get("message")
        code = error.get("code") or error.get("type")
        extra = {k: v for k, v in error.items() if k not in ("message", "code") and v is not None}
        details = {**extra, **details}
        return (
            message if isinstance(message, str) and message else fallback,
            str(code) if code else None,
            details,
        )

    message = body.get("message")
    if isinstance(error, str) and error:
        if isinstance(message, str) and message:
            return message, error, details
        if _CODE.match(error):
            # A bare code: make it readable
            return error.replace("_", " ").capitalize(), error, details
        return error, None, details
    if isinstance(message, str) and message:
        return message, None, details
    return fallback, None, details
