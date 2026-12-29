"""The signed-in person's own account: where they are signed in, and leaving.

Everything here is about one person and none of it about a company, so nothing
takes a ``company_id`` and nothing is checked against a CompanyMembership. The
wall that matters instead is between people: every session id is looked up
with the caller's own user id beside it, so naming somebody else's is a 404.

Separate from :mod:`myntos.api.v1.auth`, which signs people in and out. These
endpoints assume somebody is already in and is managing what that means.
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from myntos.api.deps import (
    CurrentSession,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    clear_session_cookie,
)
from myntos.api.v1 import account_profile
from myntos.api.v1.account_profile import lock_live_user_and_session as _lock_live_user_and_session
from myntos.api.v1.account_schemas import (
    AccountPreferencesRequest,
    AccountPreferencesResponse,
    BiometricDeviceEnrollRequest,
    BiometricDeviceEnrollResponse,
    BiometricDeviceInfo,
    CompanyOutcomeResponse,
    EraseRequest,
    ErasurePlanResponse,
    IdentityInfo,
    SessionInfo,
    SwitchToEmailResponse,
    TotpConfirmRequest,
    TotpPasswordRequest,
    TotpRecoveryCodesResponse,
    TotpSetupResponse,
    TotpStatusResponse,
)
from myntos.auth import idempotency
from myntos.auth.devices import describe_device
from myntos.auth.oidc.providers import LABELS
from myntos.auth.sessions import (
    get_own_session,
    list_live_sessions,
    revoke_all_sessions,
    revoke_session,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, normalize_language
from myntos.core.mail import Mail, Mailer
from myntos.core.security import is_portal_origin
from myntos.domain.identity import (
    biometric_service,
    email_tokens,
    erasure,
    service,
    totp_service,
)
from myntos.domain.identity.account_mail import security_event_mail, switch_to_email_mail
from myntos.domain.identity.errors import (
    EmailDeliveryUnavailableError,
    PermissionDeniedError,
    SessionNotFoundError,
)
from myntos.domain.identity.favorites import (
    parse_favorite_nav_paths,
    serialize_favorite_nav_paths,
)
from myntos.domain.identity.models import IdentityProvider, User
from myntos.domain.identity.service.common import is_valid_pg_int32

logger = logging.getLogger(__name__)


async def _send_quietly(post: Mailer, message: Mail, *, context: str = "account") -> None:
    try:
        await post.send(message)
    except Exception:
        logger.exception("failed to send %s security alert mail", context)


def notify_security_event(
    background: BackgroundTasks,
    post: Mailer,
    user: User,
    *,
    event_nb: str,
    event_en: str,
    context: str = "account",
) -> None:
    if not post.configured or email_tokens.is_released_placeholder_email(user.email):
        return
    base = get_settings().frontend_base_url.rstrip("/")
    background.add_task(
        _send_quietly,
        post,
        security_event_mail(
            to=user.email,
            full_name=user.full_name,
            event_nb=event_nb,
            event_en=event_en,
            url=f"{base}/konto/",
            language=normalize_language(user.preferred_language),
        ),
        context=context,
    )


_notify_security_event = notify_security_event


router = APIRouter(prefix="/account", tags=["account"])
router.include_router(account_profile.router)


@router.patch("/preferences")
async def update_preferences(
    payload: AccountPreferencesRequest,
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
) -> AccountPreferencesResponse:
    """Update the signed-in person's account preferences (language, booking mode).

    Saves ``preferred_language`` (``"nb"`` for Norwegian Bokmål or ``"en"`` for
    English), ``hide_agent_invite_warning``, ``hide_psd2_payment_fee_confirm``,
    and ``mottak_direct_account`` on the user's account so the web app,
    employee portal, timesheets portal, account emails, and AI responses follow
    the chosen settings across devices. Browser sessions only; closed to API
    keys (403 ``not_for_agent_keys``).
    """
    if is_portal_origin(request) and (
        payload.hide_agent_invite_warning is not None
        or payload.hide_psd2_payment_fee_confirm is not None
        or payload.mottak_direct_account is not None
        or payload.favorite_nav_paths is not None
    ):
        raise PermissionDeniedError(
            "sikkerhets- og varselinnstillinger må endres i Myntos, "
            "ikke fra ansatt- eller timelisteportalen."
        )
    locked_user, _ = await _lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    if payload.preferred_language is not None:
        locked_user.preferred_language = payload.preferred_language
    if payload.hide_agent_invite_warning is not None:
        locked_user.hide_agent_invite_warning = payload.hide_agent_invite_warning
    if payload.hide_psd2_payment_fee_confirm is not None:
        locked_user.hide_psd2_payment_fee_confirm = payload.hide_psd2_payment_fee_confirm
    if payload.mottak_direct_account is not None:
        locked_user.mottak_direct_account = payload.mottak_direct_account
    if payload.favorite_nav_paths is not None:
        locked_user.favorite_nav_paths = serialize_favorite_nav_paths(payload.favorite_nav_paths)
    await db.flush()
    response = AccountPreferencesResponse(
        preferred_language=normalize_language(locked_user.preferred_language),
        hide_agent_invite_warning=bool(locked_user.hide_agent_invite_warning),
        hide_psd2_payment_fee_confirm=bool(locked_user.hide_psd2_payment_fee_confirm),
        mottak_direct_account=bool(locked_user.mottak_direct_account),
        favorite_nav_paths=parse_favorite_nav_paths(locked_user.favorite_nav_paths),
    )
    await db.commit()
    return response


@router.get("/sessions")
async def sessions(user: CurrentUser, session: CurrentSession, db: DbSession) -> list[SessionInfo]:
    """List every active browser or bearer session that can currently act as the caller.

    Returns each session's ``id``, device summary, creation/last-seen/expiry
    timestamps, and ``current: true`` on the session making the request.
    Browser sessions only; closed to API keys (403 ``not_for_agent_keys``).
    """
    lang = current_language()
    return [
        SessionInfo(
            id=row.id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            expires_at=row.expires_at,
            device=describe_device(row.user_agent, language=lang),
            current=row.id == session.id,
        )
        for row in await list_live_sessions(db, user.id)
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def end_session(
    session_id: int,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    response: Response,
) -> None:
    """Sign out a single active session by id, immediately invalidating its cookie or token.

    Ending the caller's current session also clears the ``myntos_session`` cookie.
    Refusals: 404 ``session_not_found`` for unknown or another user's session id.
    Browser sessions only; closed to API keys.
    """
    locked_user, live_session = await _lock_live_user_and_session(
        db, user_id=user.id, session_id=session.id
    )
    if not is_valid_pg_int32(session_id):
        raise SessionNotFoundError("fant ingen slik innlogging")
    target = await get_own_session(db, user_id=locked_user.id, session_id=session_id)
    revoke_session(target)
    if target.id == live_session.id:
        clear_session_cookie(response)
    await db.commit()


@router.post("/sessions/revoke-others", status_code=status.HTTP_204_NO_CONTENT)
async def end_other_sessions(user: CurrentUser, session: CurrentSession, db: DbSession) -> None:
    """Sign out everywhere except here, and cancel pending credential-change links.

    The one in hand is spared because the person pressing the button is the
    one who should still be signed in afterwards; "everywhere including here"
    is the sign-out button followed by this one. Retiring pending email-change,
    password-reset, and switch-to-email links ensures that BankID and
    passwordless accounts (which have no password to change) acting on a
    security alert neutralise any credential link started from a hijacked
    device.
    """
    locked_user, live_session = await _lock_live_user_and_session(
        db, user_id=user.id, session_id=session.id
    )
    await revoke_all_sessions(db, locked_user.id, except_session_id=live_session.id)
    await email_tokens.retire_pending_credential_links(db, locked_user.id)
    await service.revoke_unconfirmed_totp(db, locked_user.id)
    await service.revoke_pending_login_challenges(db, locked_user.id)
    await service.revoke_pending_oauth_attempts(db, locked_user.id)
    await service.revoke_pending_oauth_codes(db, locked_user.id)
    await service.revoke_pending_government_attempts(db, locked_user.id)
    await idempotency.purge_for_user(db, user_id=locked_user.id)
    await db.commit()


@router.get("/identities")
async def identities(user: CurrentUser, db: DbSession) -> list[IdentityInfo]:
    """The providers linked to the caller's account, and which of them may go.

    Linking one is not here: it is a trip through the provider, which starts at
    ``/auth/{provider}/start?intent=link`` with the caller's session.
    """
    rows = await service.list_identities(db, user.id)
    return [
        IdentityInfo(
            provider=row.provider,
            label=LABELS[row.provider],
            linked_at=as_utc(row.created_at),
            last_login_at=as_utc(row.last_login_at) if row.last_login_at else None,
            removable=service.can_remove_identity(user, rows, row),
        )
        for row in rows
    ]


@router.delete("/identities/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_identity(
    provider: IdentityProvider,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Stop letting a provider sign in to this account.

    Refused with 409 ``last_sign_in_method`` when it is the only way in left,
    and with 409 ``bankid_account`` for BankID, always: on a BankID account it
    is the only way in by rule, and the way out is
    ``POST /account/switch-to-email``. Sessions it opened are left alone: they
    are the person's own, on their own devices, and the session list beside
    this is where to end them.
    """
    locked_user, _ = await _lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    await service.unlink_provider(db, locked_user, provider)
    label = LABELS[provider]
    _notify_security_event(
        background,
        post,
        locked_user,
        event_nb=f"innlogging med {label} ble fjernet fra kontoen",
        event_en=f"{label} sign-in was removed from your account",
    )
    await db.commit()


@router.post("/switch-to-email", status_code=status.HTTP_202_ACCEPTED)
async def switch_to_email(
    user: CurrentUser, session: CurrentSession, db: DbSession, post: OutgoingMail
) -> SwitchToEmailResponse:
    """Mail a BankID account the link that moves it to e-mail and password.

    Nothing changes yet. BankID goes on working until the link is opened and a
    password chosen (``POST /auth/switch-to-email/confirm``); asking and not
    following it up leaves the account as it was. The link goes to the address
    on the account, which this takes no other of, so a session cannot point it
    at an inbox of its own: the inbox is the proof, and BankID is only what let
    the person ask (docs/integrations/bankid.md).

    Inline, unlike the signup mail, because the person pressed a button and is
    waiting to hear whether it went. Refused with 404 ``identity_not_found`` for
    an account that does not sign in with BankID, 409 ``released_email_missing``
    when the account's unconfirmed email address was released and has not been
    replaced yet, 429 past the hourly cap, and 503 on a deployment that sends no
    mail.
    """
    if not post.configured:
        raise EmailDeliveryUnavailableError("denne installasjonen sender ikke e-post")
    locked_user, _ = await _lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    link = await email_tokens.request_switch_to_email(db, locked_user)
    target_email = link.user.email
    target_name = link.user.full_name
    target_lang = normalize_language(link.user.preferred_language)
    await db.commit()
    settings = get_settings()
    delivery = await post.send(
        switch_to_email_mail(
            to=target_email,
            full_name=target_name,
            # In the fragment, as every mailed link is: see auth._frontend_link.
            url=f"{settings.frontend_base_url.rstrip('/')}/bytt-til-epost/#token={link.token}",
            minutes=settings.password_reset_lifetime_minutes,
            language=target_lang,
        )
    )
    return SwitchToEmailResponse(sent=delivery.sent, email=target_email)


@router.get("/erasure")
async def erasure_plan(
    user: CurrentUser, session: CurrentSession, db: DbSession
) -> ErasurePlanResponse:
    """Preview what deleting the account (GDPR erasure) will erase, retain, or refuse.

    Inspects every company membership and statutory 5-year bookkeeping retention
    requirement before ``POST /api/v1/account/erasure`` is called, indicating
    whether reauthentication or transferring sole ownership is required first.
    Browser sessions only; closed to API keys.
    """
    plan = await erasure.plan_erasure(db, user)
    totp_current = await totp_service.get_status(db, user)
    return ErasurePlanResponse(
        companies=[
            CompanyOutcomeResponse(
                company_id=outcome.company_id,
                company_name=outcome.company_name,
                fate=outcome.fate.value,
            )
            for outcome in plan.companies
        ],
        keeps_name=plan.keeps_name,
        blocked=plan.blocked,
        requires_password=user.has_password,
        recent_login_until=(
            None if user.has_password else as_utc(session.created_at) + service.RECENT_LOGIN_WINDOW
        ),
        requires_totp=totp_current.enabled,
    )


@router.post("/erasure", status_code=status.HTTP_204_NO_CONTENT)
async def erase(
    payload: EraseRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    storage: Storage,
    response: Response,
) -> None:
    """Delete the account. Cannot be undone, which is why it asks for proof first.

    Requires confirming identity (current password, or a recent login within 10
    minutes on passwordless accounts) plus a valid 6-digit TOTP or recovery code
    in ``totp_code`` when two-factor authentication is enabled on the account.

    POST with a body rather than DELETE: the password and 2FA code travel in the
    body, and a DELETE with a body is something proxies and fetch
    implementations are allowed to mishandle.

    Refusals: 401 ``invalid_totp_code`` when 2FA is active and ``totp_code`` is
    missing or wrong, 403 ``reauthentication_required`` /
    ``reauthentication_failed``, 409 ``erasure_blocked`` while sole owner of
    books others need, and 429 ``account_locked``.
    """
    await service.confirm_identity(
        db, user, password=payload.password, session=session, action="slette kontoen"
    )
    await totp_service.verify_second_factor(db, user, code=payload.totp_code)
    await erasure.erase_account(db, user, storage=storage)
    clear_session_cookie(response)


# --- Two-factor authentication (TOTP + recovery codes) --------------------------


@router.get("/totp")
async def totp_status(user: CurrentUser, db: DbSession) -> TotpStatusResponse:
    """Report the caller's two-factor authentication (tofaktorautentisering, 2FA) status.

    Returns whether this deployment has ``TOTP_ENCRYPTION_KEY`` configured
    (``available``), whether TOTP is active (``enabled``) or waiting for a
    confirmation code (``pending``), when it was enabled, how many unused
    single-use recovery codes remain, and whether the account may enable it
    (password accounts only, never BankID accounts). Closed to agent keys.
    """
    current = await totp_service.get_status(db, user)
    return TotpStatusResponse(
        available=current.available,
        enabled=current.enabled,
        pending=current.pending,
        confirmed_at=current.confirmed_at,
        recovery_codes_remaining=current.recovery_codes_remaining,
        can_enable=current.can_enable,
    )


@router.post("/totp/setup")
async def totp_setup(
    payload: TotpPasswordRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
) -> TotpSetupResponse:
    """Start setting up TOTP two-factor authentication («Sett opp tofaktorautentisering»).

    Requires confirming the account's current password (and a confirmed email
    address when outgoing mail is configured, SEC-08). Stores an encrypted
    unconfirmed TOTP secret and returns the Base32 secret and standard
    ``otpauth://totp/Myntos:...`` URI once so the page can render a local SVG
    QR code. Login does not ask for a 2FA code until ``POST /account/totp/confirm``
    verifies a valid 6-digit code from the authenticator app. Closed to agent keys.

    Refusals:

    - 403 ``email_verification_required``: confirm your email address first.
    - 409 ``bankid_account``: BankID accounts sign in with BankID alone.
    - 409 ``no_password_set``: accounts without a password use their provider's 2FA.
    - 409 ``totp_already_enabled``: disable existing 2FA before setting up a new one.
    - 403 ``reauthentication_required`` / ``reauthentication_failed``: password missing or wrong.
    - 429 ``account_locked``: too many wrong password or 2FA attempts.
    - 503 ``totp_not_available``: ``TOTP_ENCRYPTION_KEY`` is not configured.
    """
    setup = await totp_service.begin_setup(
        db,
        user,
        password=payload.password,
        session=session,
        require_verified_email=post.configured,
    )
    return TotpSetupResponse(
        secret=setup.secret,
        otpauth_uri=setup.otpauth_uri,
        issuer=setup.issuer,
        account_name=setup.account_name,
        digits=setup.digits,
        period=setup.period,
    )


@router.post("/totp/confirm")
async def totp_confirm(
    payload: TotpConfirmRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> TotpRecoveryCodesResponse:
    """Confirm TOTP setup with a 6-digit code and issue 8 one-time recovery codes.

    Verifies the first 6-digit code from the user's authenticator app against
    the pending secret from ``POST /account/totp/setup``, marks 2FA active,
    records the used time step against replay, revokes all other sessions, and
    returns 8 single-use recovery codes once (stored only as SHA-256 hashes).
    Closed to agent keys.
    """
    locked_user, live_session = await _lock_live_user_and_session(
        db, user_id=user.id, session_id=session.id
    )
    codes = await totp_service.confirm_setup(db, locked_user, code=payload.code)
    live_session.mfa_verified_at = utc_now()
    await revoke_all_sessions(db, locked_user.id, except_session_id=live_session.id)
    await service.revoke_pending_login_challenges(db, locked_user.id)
    await service.revoke_pending_oauth_attempts(db, locked_user.id)
    await service.revoke_pending_oauth_codes(db, locked_user.id)
    await service.revoke_pending_government_attempts(db, locked_user.id)
    await idempotency.purge_for_user(db, user_id=locked_user.id)
    _notify_security_event(
        background,
        post,
        locked_user,
        event_nb="tofaktorautentisering (TOTP) ble slått på",
        event_en="two-factor authentication (TOTP) was enabled",
    )
    await db.commit()
    return TotpRecoveryCodesResponse(recovery_codes=codes)


@router.post("/totp/recovery-codes")
async def totp_regenerate_recovery_codes(
    payload: TotpPasswordRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> TotpRecoveryCodesResponse:
    """Generate 8 new single-use recovery codes, invalidating all previous ones.

    Requires confirming the current password and a valid TOTP/recovery code.
    Revokes all other sessions. Closed to agent keys.
    """
    codes = await totp_service.regenerate_recovery_codes(
        db, user, password=payload.password, code=payload.code, session=session
    )
    await revoke_all_sessions(db, user.id, except_session_id=session.id)
    await service.revoke_pending_login_challenges(db, user.id)
    await service.revoke_pending_oauth_attempts(db, user.id)
    await service.revoke_pending_oauth_codes(db, user.id)
    await service.revoke_pending_government_attempts(db, user.id)
    await idempotency.purge_for_user(db, user_id=user.id)
    _notify_security_event(
        background,
        post,
        user,
        event_nb="nye gjenopprettingskoder for tofaktorautentisering ble laget",
        event_en="new two-factor recovery codes were generated",
    )
    await db.commit()
    return TotpRecoveryCodesResponse(recovery_codes=codes)


@router.post("/totp/disable", status_code=status.HTTP_204_NO_CONTENT)
async def totp_disable(
    payload: TotpPasswordRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Turn off two-factor authentication and delete all TOTP secrets and recovery codes.

    Requires confirming the current password and a valid TOTP/recovery code.
    Revokes all other sessions. Closed to agent keys.
    """
    await totp_service.disable_totp(
        db, user, password=payload.password, code=payload.code, session=session
    )
    # Clear TOTP-derived MFA verification on the current session so disabling
    # TOTP never leaves a password/TOTP session marked MFA-verified if another
    # factor (such as an unused passkey) exists on the account.
    if session.auth_method not in {"passkey", "bankid"}:
        session.mfa_verified_at = None
    await revoke_all_sessions(db, user.id, except_session_id=session.id)
    await service.revoke_pending_login_challenges(db, user.id)
    await service.revoke_pending_oauth_attempts(db, user.id)
    await service.revoke_pending_oauth_codes(db, user.id)
    await service.revoke_pending_government_attempts(db, user.id)
    await idempotency.purge_for_user(db, user_id=user.id)
    _notify_security_event(
        background,
        post,
        user,
        event_nb="tofaktorautentisering (TOTP) ble slått av",
        event_en="two-factor authentication (TOTP) was disabled",
    )
    await db.commit()


# --- Mobile biometric devices (Face ID / Android Biometrics) --------------------


@router.get("/devices")
async def list_biometric_devices(user: CurrentUser, db: DbSession) -> list[BiometricDeviceInfo]:
    """List mobile devices enrolled for Face ID / Touch ID / Android biometric sign-in.

    Shown under «Mobilenheter med biometri» on ``/konto/`` so the person can see
    every phone or tablet holding a biometric key for their account and revoke
    a lost or replaced device immediately. Human sessions only; closed to API keys.
    """
    rows = await biometric_service.list_active_devices(db, user.id)
    return [
        BiometricDeviceInfo(
            id=row.id,
            device_name=row.device_name,
            platform=row.platform,
            created_at=as_utc(row.created_at),
            last_used_at=as_utc(row.last_used_at) if row.last_used_at else None,
        )
        for row in rows
    ]


@router.post("/devices", status_code=status.HTTP_201_CREATED)
async def enroll_biometric_device(
    payload: BiometricDeviceEnrollRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> BiometricDeviceEnrollResponse:
    """Register a mobile device's NIST P-256 public key for Face ID / Biometric sign-in.

    Requires re-authentication (password or fresh login within 10 minutes, plus a
    TOTP/recovery code if TOTP is active) so a hijacked session cookie cannot
    implant a persistent passwordless backdoor (SEC-06).
    """
    if await service.is_bankid_account(db, user.id):
        from myntos.domain.identity.errors import BankidAccountError

        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke sette opp biometrisk nøkkel her. "
            "BankID er den eneste måten inn på kontoen."
        )
    # Allow a fresh login (within 10 minutes) even on accounts that also have a
    # password: someone who just signed in with Google/Microsoft/Apple on iOS
    # and taps «Slå på» Face ID should not be blocked for an old password they
    # never typed. Sessions older than 10 minutes still require re-auth.
    await service.confirm_identity(
        db,
        user,
        password=payload.password,
        session=session,
        action="legge til biometrisk innlogging",
        or_recent_login=True,
    )
    await totp_service.verify_second_factor(db, user, code=payload.totp_code)
    enrolled = await biometric_service.enroll_device(
        db,
        user,
        device_name=payload.device_name,
        platform=payload.platform,
        public_key_spki=payload.public_key_spki,
    )
    device = enrolled.device
    _notify_security_event(
        background,
        post,
        user,
        event_nb=f"ny mobilenhet med biometri («{device.device_name}») ble lagt til",
        event_en=f"a new biometric mobile device ('{device.device_name}') was enrolled",
    )
    response = BiometricDeviceEnrollResponse(
        id=device.id,
        device_name=device.device_name,
        platform=device.platform,
        created_at=as_utc(device.created_at),
        last_used_at=as_utc(device.last_used_at) if device.last_used_at else None,
        device_key_id=enrolled.device_key_id,
    )
    await db.commit()
    return response


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_biometric_device(
    device_id: int,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Revoke one mobile biometric device so Face ID / Biometrics can no longer sign in from it.

    Immediately invalidates the device's public key and deletes any open login
    challenges. Existing sessions opened by that phone remain listed under
    «Innloggingene dine» where they can also be signed out.

    Refusals: 404 ``biometric_device_not_found`` for an unknown, already-revoked,
    or another user's device id. Human sessions only; closed to API keys.
    """
    locked_user, _ = await _lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    await biometric_service.revoke_device(db, user_id=locked_user.id, device_id=device_id)
    _notify_security_event(
        background,
        post,
        locked_user,
        event_nb="en mobilenhet med biometri ble fjernet",
        event_en="a biometric mobile device was revoked",
    )
    await db.commit()


@router.post("/devices/revoke-all", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_all_biometric_devices(
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Revoke every enrolled mobile biometric device on the caller's account.

    Useful after losing a phone or changing security posture. Human sessions
    only; closed to API keys.
    """
    locked_user, _ = await _lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    revoked_count = await biometric_service.revoke_all_devices(db, locked_user.id)
    if revoked_count > 0:
        _notify_security_event(
            background,
            post,
            locked_user,
            event_nb="alle mobilenheter med biometri ble fjernet",
            event_en="all biometric mobile devices were revoked",
        )
    await db.commit()
