"""Domain errors for outbound webhooks."""

from __future__ import annotations


class WebhookError(Exception):
    """Base class for every outbound webhook refusal."""


class WebhookNotFoundError(WebhookError):
    """No webhook endpoint with that id exists in this company."""


class WebhookNotAvailableError(WebhookError):
    """No valid Fernet encryption key is configured, so signing secrets cannot be sealed."""


class InvalidWebhookUrlError(WebhookError):
    """The target URL failed HTTPS or SSRF validation."""


class InvalidWebhookEventsError(WebhookError):
    """The subscribed event list is empty or contains unknown event names."""


class InvalidWebhookDataError(WebhookError):
    """Webhook endpoint metadata failed validation (blank name or endpoint limit reached)."""
