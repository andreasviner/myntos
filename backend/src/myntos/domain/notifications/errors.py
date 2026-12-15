"""Domain exceptions for mobile push notifications."""

from __future__ import annotations


class NotificationError(Exception):
    """Base error for mobile push notification operations."""


class InvalidPushDeviceError(NotificationError):
    """Raised when a push device registration payload is malformed."""


class PushCompanyNotFoundError(NotificationError):
    """Raised when a user tries to mute a company they do not belong to."""
