"""Session and OAuth flow-binding cookie helpers for :mod:`myntos.api.deps`."""

from __future__ import annotations

import hmac
from datetime import timedelta
from typing import Literal

from fastapi import Request, Response

from myntos.auth.tokens import hash_token
from myntos.core.config import get_settings


def set_session_cookie(response: Response, token: str) -> None:
    """Attach a session cookie to ``response``.

    ``httponly`` keeps the token away from any script on the page, which is the
    single most valuable property here: an XSS bug then cannot exfiltrate a
    login. ``secure`` is off only in development, where there is no HTTPS.
    """
    settings = get_settings()
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_lifetime_days * 24 * 60 * 60,
        httponly=True,
        secure=settings.session_cookie_secure,
        # "lax", not "strict": the Google callback arrives as a cross-site
        # top-level redirect, and "strict" would withhold the cookie we just
        # set, leaving the user looking at a logged-out page.
        samesite="lax",
        domain=settings.session_cookie_domain,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Remove the session cookie. Attributes must match the ones it was set with."""
    settings = get_settings()
    response.delete_cookie(
        key=settings.session_cookie_name,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        domain=settings.session_cookie_domain,
        path="/",
    )


# --- Which browser started a sign-in --------------------------------------------
#
# A provider's callback URL, code and state included, is an ordinary link, and
# whoever started the flow can stop short of it and hand it to somebody else.
# Opened in a stranger's browser, a login callback signed that browser into the
# starter's account, so whatever the stranger then typed, uploaded or proved
# with ID-porten landed on an account the starter could open. The state was
# single-use and unguessable, which is no help when the attacker is the one who
# was given it. So the browser that starts a flow is handed a cookie naming the
# state, and only a callback that brings it back is honoured.


def _flow_cookie(digest: str) -> str:
    # One cookie per flow rather than one for all of them: a person who starts
    # a Google link and then the switch to BankID before finishing the first
    # must still be able to finish it. Each lapses with its attempt.
    prefix = "__Host-" if get_settings().session_cookie_secure else ""
    return f"{prefix}myntos_flow_{digest[:16]}"


def bind_flow(
    response: Response, state: str, lifetime: timedelta, *, cross_site_post: bool = False
) -> None:
    """Mark this browser as the one that started the flow with ``state``.

    Host-only on the API. Uses ``SameSite=Lax`` for GET callbacks (Google,
    Microsoft, BankID) and ``SameSite=None; Secure`` when ``cross_site_post`` is
    True (Sign in with Apple ``response_mode=form_post``), because browsers do
    not send ``SameSite=Lax`` cookies on cross-site POST requests. Holds a
    digest rather than the state itself, which the callback URL already carries
    in the clear.
    """
    digest = hash_token(state)
    secure = get_settings().session_cookie_secure
    samesite: Literal["lax", "none"] = "none" if (cross_site_post and secure) else "lax"
    response.set_cookie(
        key=_flow_cookie(digest),
        value=digest,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=secure,
        samesite=samesite,
        # __Host- cookies require Path=/ and no Domain attribute.
        path="/" if secure else "/api/v1/",
    )


def started_here(request: Request, state: str) -> bool:
    """Whether this browser is the one that started the flow with ``state``."""
    digest = hash_token(state)
    cookie = request.cookies.get(_flow_cookie(digest))
    return cookie is not None and hmac.compare_digest(
        cookie.encode("utf-8"), digest.encode("utf-8")
    )


def clear_flow(response: Response, state: str, *, cross_site_post: bool = False) -> None:
    """Remove the single-use browser flow cookie created by :func:`bind_flow`."""
    digest = hash_token(state)
    secure = get_settings().session_cookie_secure
    samesite: Literal["lax", "none"] = "none" if (cross_site_post and secure) else "lax"
    response.delete_cookie(
        key=_flow_cookie(digest),
        path="/" if secure else "/api/v1/",
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
