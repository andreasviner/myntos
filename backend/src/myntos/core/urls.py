"""URL validation helpers for external redirects and links."""

from __future__ import annotations

from urllib.parse import urlparse


def safe_https_url(url: str | None) -> str | None:
    """Return a stripped ``https://`` URL with a host and no credentials, or ``None``.

    Rejects non-HTTPS schemes (``javascript:``, ``data:``, ``http:``, etc.),
    control characters, embedded userinfo, and relative URLs so upstream
    responses cannot inject unsafe redirect or ``href`` targets.
    """
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() != "https":
        return None
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return None
    return cleaned
