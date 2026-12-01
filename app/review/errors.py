"""Review-workflow errors mapped to HTTP responses by the API layer."""

from __future__ import annotations


class ReviewError(RuntimeError):
    """Base class for review errors that are safe to show to the caller."""

    status_code = 400
    reason_code = "REVIEW_ERROR"

    def __init__(self, message: str, *, reason_code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if reason_code is not None:
            self.reason_code = reason_code


class ReviewValidationError(ReviewError):
    """The request is malformed or a corrected value cannot be normalised."""

    status_code = 422
    reason_code = "INVALID_CORRECTION"


class ConflictError(ReviewError):
    """The invoice state does not allow the requested action."""

    status_code = 409
    reason_code = "INVALID_STATE"


class ForbiddenError(ReviewError):
    """The caller's role or history does not permit the action."""

    status_code = 403
    reason_code = "FORBIDDEN"


class NotFoundError(ReviewError):
    """A referenced record does not exist."""

    status_code = 404
    reason_code = "NOT_FOUND"


__all__ = [
    "ConflictError",
    "ForbiddenError",
    "NotFoundError",
    "ReviewError",
    "ReviewValidationError",
]
