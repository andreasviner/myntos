"""Domain errors for public status monitoring and incident management."""

from __future__ import annotations


class StatusError(Exception):
    """Base error for status monitoring and incident management."""


class StatusIncidentNotFoundError(StatusError):
    """The requested status incident id does not exist."""


class InvalidStatusIncidentError(StatusError):
    """The supplied status incident fields failed validation."""
