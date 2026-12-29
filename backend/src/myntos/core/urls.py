"""URL validation helpers for external redirects and links."""

from __future__ import annotations

from urllib.parse import urlparse


def safe_https_url(url: str | None) -> str | None:
    """Return a stripped ``https://`` URL with a host and no credentials, or ``None``.

    Rejects non-HTTPS schemes (``javascript:``, ``data:``, ``http:``, etc.),
    control characters, whitespace, authority backslashes, embedded userinfo,
    invalid ports, and relative URLs so upstream responses cannot inject unsafe
    redirect or ``href`` targets.
    """
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u0085\u2028\u2029"
        or ch.isspace()
        for ch in cleaned
    ):
        return None
    before_query = cleaned.split("?", 1)[0].split("#", 1)[0]
    if "\\" in before_query:
        return None
    try:
        parsed = urlparse(cleaned)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() != "https":
        return None
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        return None
    return cleaned
