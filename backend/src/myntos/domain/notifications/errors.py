"""Domain exceptions for mobile push notifications."""

from __future__ import annotations


class NotificationError(Exception):
    """Base error for mobile push notification operations."""


class InvalidPushDeviceError(NotificationError):
    """Raised when a push device registration payload is malformed."""


class PushCompanyNotFoundError(NotificationError):
    """Raised when a user tries to mute a company they do not belong to."""


class PushDeviceRateLimitedError(NotificationError):
    """Raised when a client floods ``PUT /account/notifications/devices``."""

    def __init__(self, message: str, *, retry_after: int = 60) -> None:
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))
