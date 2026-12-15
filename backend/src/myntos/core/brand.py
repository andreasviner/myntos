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

from myntos import ext

# Backwards-compatible default constants (Myntos).
LOGO_CID = "myntos-logo"
LOGO_WIDTH = 48
INK = "#1c1f1e"
GREEN = "#0f8a68"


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
