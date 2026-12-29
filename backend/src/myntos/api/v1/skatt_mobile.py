"""Mobile ID-porten launch handoff routes (included by :mod:`myntos.api.v1.skatt`)."""

from __future__ import annotations

import logging
from typing import Any, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import CursorResult, select, update

from myntos.api.deps import CurrentSession, CurrentUser, DbSession, bind_flow
from myntos.api.v1.account_profile import lock_live_user_and_session
from myntos.api.v1.skatt_helpers import (
    _MOBILE_LAUNCH_LIFETIME,
    _MOBILE_PENDING,
    _build_authorization_url,
    _mobile_failed,
    _mobile_launched_redirect,
    _open_mobile_launch,
    _pkce_challenge,
    _public_api_base,
    _seal_mobile_launch,
    _unavailable,
)
from myntos.api.v1.skatt_schemas import MobileIdPortenStartRequest, MobileIdPortenStartResponse
from myntos.auth import rate_limit
from myntos.auth.idporten.client import (
    IdPortenError,
    IdPortenScopeNotConfiguredError,
    new_pkce_pair,
    resolve_scope_for_purpose,
)
from myntos.auth.sessions import is_live as session_is_live
from myntos.auth.tokens import generate_token
from myntos.core import brand as core_brand
from myntos.domain.identity.models import GovernmentLoginAttempt, User, UserSession

router = APIRouter(tags=["skatt"])
logger = logging.getLogger(__name__)


@router.post("/idporten/mobile/start")
async def idporten_mobile_start(
    request: Request,
    response: Response,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    body: MobileIdPortenStartRequest | None = None,
) -> MobileIdPortenStartResponse:
    """Start a mobile ID-porten flow for Bearer-authenticated native app clients.

    Returns a single-use, 2-minute encrypted ``launch_url`` that the mobile app
    opens inside ``ASWebAuthenticationSession`` / Chrome Custom Tabs. Opening
    ``launch_url`` binds the browser-side flow cookie to ``attempt.state`` and
    redirects to ID-porten; the existing ``/idporten/callback`` then stores the
    government token on ``user.id`` and redirects back to ``<scheme>://idporten/callback``.

    Optional JSON body ``{"purpose": ...}`` narrows the requested scopes to that
    purpose; omitting the body preserves full configured scopes for existing
    mobile binaries. Closed to agent keys (403 ``not_for_agent_keys``). Returns
    503 when ID-porten, the token vault, or the requested purpose's scopes are
    unconfigured.
    """
    from myntos.api.v1 import skatt as skatt_routes

    if not skatt_routes.is_configured() or not skatt_routes.vault_is_configured():
        raise _unavailable()

    purpose = body.purpose if body is not None else None
    try:
        scope_str = resolve_scope_for_purpose(purpose)
    except IdPortenScopeNotConfiguredError as err:
        logger.warning("Mobile ID-porten start refused for purpose=%s: %s", purpose, err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innlogging med ID-porten er ikke satt opp for dette formålet",
        ) from None

    from myntos.core.i18n import pick_language

    locked_user, live_session = await lock_live_user_and_session(
        db, user_id=user.id, session_id=session.id
    )
    pkce = new_pkce_pair()
    now = skatt_routes.utc_now()
    attempt = GovernmentLoginAttempt(
        user_id=locked_user.id,
        state=generate_token(),
        nonce=generate_token(),
        code_verifier=pkce.verifier,
        redirect_to=_MOBILE_PENDING,
        requested_scope=scope_str,
        created_at=now,
        expires_at=now + skatt_routes.ATTEMPT_LIFETIME,
    )
    db.add(attempt)
    await db.commit()

    ui_locales = pick_language(user_language=locked_user.preferred_language)
    ticket = _seal_mobile_launch(
        attempt.state, locked_user.id, ui_locales, session_id=live_session.id
    )
    base = _public_api_base(request)
    response.headers["Cache-Control"] = "private, no-store"
    return MobileIdPortenStartResponse(
        launch_url=f"{base}/api/v1/skatt/idporten/mobile/launch?t={quote(ticket, safe='')}",
        callback_url=core_brand.mobile_idporten_callback_uri(),
        expires_at=(now + _MOBILE_LAUNCH_LIFETIME).isoformat(),
    )


@router.get(
    "/idporten/mobile/launch",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def idporten_mobile_launch(
    db: DbSession,
    t: str | None = None,
) -> RedirectResponse:
    """Consume a one-time mobile launch ticket, bind the flow cookie, and redirect to ID-porten.

    A browser auth sheet is looking at this URL, so missing, short, overlong, or
    tampered tickets redirect back to the mobile callback with an error marker
    instead of triggering FastAPI's 422 ``RequestValidationError`` (which renders
    raw JSON in the auth sheet and logs an ERROR to ``/drift/``).
    """
    from myntos.api.v1 import skatt as skatt_routes

    if not skatt_routes.is_configured() or not skatt_routes.vault_is_configured():
        return _mobile_failed("innlogging_ikke_mulig")

    if not t or not (16 <= len(t) <= 2048):
        return _mobile_failed("innlogging_utlopt")

    opened = _open_mobile_launch(t)
    if opened is None:
        return _mobile_failed("innlogging_utlopt")
    state, user_id, ui_locales, session_id = opened

    # Lock app_user FOR UPDATE first (canonical User -> GovernmentLoginAttempt
    # lock order) so a deactivated/erased account or revoked initiating mobile
    # session never transitions an attempt to _MOBILE_LAUNCHED or races with
    # concurrent GDPR erasure.
    owner = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if owner is None or not owner.is_active or owner.deleted_at is not None:
        await db.rollback()
        return _mobile_failed("innlogging_utlopt")

    now = skatt_routes.utc_now()
    if session_id is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == session_id, UserSession.user_id == owner.id)
            .execution_options(populate_existing=True)
        )
        if live_session is None or not session_is_live(live_session, now=now):
            await db.rollback()
            return _mobile_failed("innlogging_utlopt")
    claimed = await db.execute(
        update(GovernmentLoginAttempt)
        .where(
            GovernmentLoginAttempt.state == state,
            GovernmentLoginAttempt.user_id == owner.id,
            GovernmentLoginAttempt.redirect_to == _MOBILE_PENDING,
            GovernmentLoginAttempt.consumed_at.is_(None),
            GovernmentLoginAttempt.expires_at > now,
        )
        .values(redirect_to=_mobile_launched_redirect(session_id))
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        await db.rollback()
        return _mobile_failed("innlogging_utlopt")

    attempt = await db.scalar(
        select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
    )
    if attempt is None:
        await db.rollback()
        return _mobile_failed("innlogging_utlopt")
    await db.commit()
    challenge = _pkce_challenge(attempt.code_verifier)
    client = skatt_routes.get_client()
    try:
        url = await _build_authorization_url(
            client,
            state=attempt.state,
            nonce=attempt.nonce,
            code_challenge=challenge,
            ui_locales=ui_locales,
            scope=attempt.requested_scope or None,
        )
    except IdPortenError:
        logger.exception("ID-porten mobile launch failed to build authorization URL")
        return _mobile_failed("innlogging_ikke_mulig")

    redirect = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    redirect.headers["Cache-Control"] = "private, no-store"
    bind_flow(redirect, attempt.state, skatt_routes.ATTEMPT_LIFETIME)
    return redirect
