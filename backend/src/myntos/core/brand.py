"""Brand mark and styling for outgoing emails, OpenAPI metadata, and feeds.

Defaults to Myntos. A sibling product plugin may supply its own
:class:`myntos.ext.BrandConfig` so emails and metadata carry that product's
logo, name, and colors without modifying core code.

A logo in an email is not the same problem as a logo on a page:
- **It cannot be a remote image** (proxies, image blocking, read receipts), so
  :func:`logo_png` travels inline as a related MIME part.
- **It cannot be an SVG** (Gmail strips SVG), so it is a 96px PNG shown at 48px
  for 2x retina sharpness.
- **It has to survive being blocked anyway**: the brand name sits next to the
  mark as text and in ``alt``.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from myntos import ext

if TYPE_CHECKING:
    from myntos.core.config import Settings

# Backwards-compatible default constants (Myntos).
LOGO_CID = "myntos-logo"
LOGO_WIDTH = 48
INK = "#1c1f1e"
# Unconfigured local dev default and the RFC 2606 test-fixture origin from
# ``tests/conftest.py`` (never a live self-hosted production domain).
_DEFAULT_DEV_FRONTEND_URLS = frozenset({"http://localhost:4321", "https://app.example"})


@lru_cache(maxsize=1)
def _default_logo_png() -> bytes:
    """Default Myntos mark as PNG bytes. Read once per process; it is 4 KB."""
    return (resources.files("myntos.core") / "assets" / "myntos-logo.png").read_bytes()


def active_brand() -> ext.BrandConfig:
    """Return the active deployment's :class:`~myntos.ext.BrandConfig`."""
    return ext.brand()


def brand_name() -> str:
    return active_brand().name


def logo_cid() -> str:
    return active_brand().logo_cid


def logo_width() -> int:
    return active_brand().logo_width


def ink_color() -> str:
    return active_brand().ink_color


def accent_color() -> str:
    return active_brand().accent_color


def button_color() -> str:
    return active_brand().button_color


def contact_email() -> str:
    return active_brand().contact_email


def trustpilot_url() -> str | None:
    return active_brand().trustpilot_url


def logo_png() -> bytes:
    """Active brand mark as PNG bytes for inline email MIME parts."""
    loader = active_brand().logo_png_loader
    if loader is not None:
        return loader()
    return _default_logo_png()


def mobile_callback_uri() -> str:
    """Custom-scheme OAuth callback URI for the active product's mobile app."""
    return f"{active_brand().mobile_scheme}://auth/callback"


def mobile_idporten_callback_uri() -> str:
    """Custom-scheme ID-porten callback URI for the active product's mobile app."""
    return f"{active_brand().mobile_scheme}://idporten/callback"


def mobile_bundle_id() -> str:
    """Default native iOS bundle identifier for Sign in with Apple."""
    return active_brand().mobile_bundle_id


def _url_host(url: str) -> str:
    return (urlparse(url.strip()).hostname or "").lower().rstrip(".")


def is_self_hosted_deployment(settings: Settings | None = None) -> bool:
    """Return True when configured for a host other than the active brand's hosted domain.

    Hosted deployments (such as ``FRONTEND_BASE_URL=https://myntos.no``) and the
    unconfigured local/test default (``http://localhost:4321``) return ``False``
    so default brand URLs and tests remain unchanged. Self-hosted deployments
    (such as ``https://regnskap.example.no`` or Docker ``http://localhost:8080``)
    return ``True``.
    """
    from myntos.core.config import get_settings

    cfg = settings or get_settings()
    frontend = cfg.frontend_base_url.strip().rstrip("/")
    if not frontend or frontend.lower() in _DEFAULT_DEV_FRONTEND_URLS:
        if cfg.public_api_base_url:
            return _url_host(cfg.public_api_base_url) != _url_host(active_brand().public_api_url)
        return False
    return _url_host(frontend) != _url_host(active_brand().website_url)


def public_website_url(settings: Settings | None = None) -> str:
    """Canonical public web app origin for links, OpenAPI metadata, and widgets."""
    from myntos.core.config import get_settings

    cfg = settings or get_settings()
    if is_self_hosted_deployment(cfg):
        return cfg.frontend_base_url.strip().rstrip("/")
    return active_brand().website_url.rstrip("/")


def public_api_url(settings: Settings | None = None) -> str:
    """Canonical public API origin for webhooks, feeds, OAuth callbacks, and OpenAPI.

    Precedence:
    1. Explicit ``PUBLIC_API_BASE_URL`` if configured (split-origin self-hosting).
    2. ``FRONTEND_BASE_URL`` on single-origin self-hosted deployments (where
       Caddy/Nginx proxies ``/api/v1/*`` on the web domain).
    3. ``active_brand().public_api_url`` on hosted deployments and default tests.
    """
    from myntos.core.config import get_settings

    cfg = settings or get_settings()
    if cfg.public_api_base_url:
        return cfg.public_api_base_url.strip().rstrip("/")
    if is_self_hosted_deployment(cfg):
        return cfg.frontend_base_url.strip().rstrip("/")
    return active_brand().public_api_url.rstrip("/")


def effective_contact_email(settings: Settings | None = None) -> str | None:
    """Operator contact mailbox for emails and OpenAPI metadata.

    Never leaks the hosted brand's mailbox (``kontakt@myntos.no``) on
    self-hosted deployments; uses ``MAIL_REPLY_TO`` or ``MAIL_FROM`` when set.
    """
    from myntos.core.config import get_settings

    cfg = settings or get_settings()
    if is_self_hosted_deployment(cfg):
        return cfg.mail_reply_to or cfg.mail_from or None
    return active_brand().contact_email


def effective_trustpilot_url(settings: Settings | None = None) -> str | None:
    """Public review link for feedback replies (disabled on self-hosted instances)."""
    from myntos.core.config import get_settings

    cfg = settings or get_settings()
    if is_self_hosted_deployment(cfg):
        return None
    return active_brand().trustpilot_url
