"""Email verification, password reset, BankID email release/switch, and invitation routes."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status

from myntos.api.deps import CurrentUser, DbSession, OutgoingMail, clear_session_cookie
from myntos.auth import agent_keys, idempotency, rate_limit
from myntos.auth.sessions import revoke_all_sessions
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, normalize_language
from myntos.core.turnstile import verify_turnstile
from myntos.domain.identity import biometric_service, email_tokens, service
from myntos.domain.identity.account_mail import (
    bankid_sign_in_mail,
    email_changed_notice_mail,
    password_reset_mail,
)
from myntos.domain.identity.email_tokens import BankidNotice
from myntos.domain.identity.errors import EmailDeliveryUnavailableError
from myntos.domain.identity.models import AgentKeyStop

from .helpers import (
    _frontend_link,
    _frontend_url,
    _send_quietly,
    _session_response,
    _verification_message,
)
from .schemas import (
    AcceptInvitationRequest,
    EmailChangeConfirmResponse,
    EmailTokenRequest,
    ForgotPasswordRequest,
    InvitationLookupResponse,
    MailSentResponse,
    ResetPasswordRequest,
    SessionResponse,
)

router = APIRouter(tags=["auth"])

# --- The address: confirming it, and getting back in through it ---------------
#
# What an unconfirmed account may do is deliberately almost everything. It signs
# in, keeps books, invites and accepts invitations exactly as before this
# existed, because every password account made before it is unconfirmed and
# none of them may be locked out by a feature they never had the chance to use.
# What it does not get is its address vouched for to somebody else: an
# invitation from an unconfirmed account does not name the inviter's address
# (see myntos.api.v1.members), because a question should never go to an address
# nobody has shown is theirs.


@router.post(
    "/email/verify",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def verify_email(payload: EmailTokenRequest, db: DbSession) -> None:
    """Confirm an address with the link that was mailed to it.

    No session required and none issued: the link may be opened in another
    browser, or fetched by a mail scanner, and neither should end up signed in.
    POST with the token in the body, for the reason the invitation lookup gives.
    """
    await email_tokens.verify_email(db, token=payload.token)
    await db.commit()


@router.post(
    "/email-change/confirm",
    status_code=status.HTTP_200_OK,
    summary="Confirm a self-service email address change with the mailed link",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def confirm_email_change(
    payload: EmailTokenRequest,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
    response: Response,
) -> EmailChangeConfirmResponse:
    """Confirm a requested email address change using the single-use mailed link.

    Step 2 of two-step verified self-service email change (opened from
    ``/bekreft-epostbytte/#token=...``). Atomically spends the token, updates
    ``app_user.email`` to the verified target address, stamps
    ``email_verified_at``, revokes every active session and enrolled mobile
    biometric device for the account (and clears any session cookie on this
    response) so the owner signs in cleanly with the new email address, and
    mails a security confirmation to the previous address if that previous
    address was already verified. Preserves all company memberships, linked
    federated identities (matched by ``provider_subject``), two-factor settings,
    and historical voucher audit attribution. No session required and none
    issued. Human-only; closed to API keys (403 ``not_for_agent_keys``).

    Refusals:

    - 400 ``invalid_email_token``: the link is unknown, expired, already used,
      superseded, belongs to another purpose, or the account's email changed
      since the link was issued.
    - 409 ``email_already_registered``: another account claimed the target
      email address before this link was confirmed.
    - 429 ``auth_rate_limited``: too many public token verification attempts.
    """
    result = await email_tokens.confirm_email_change(db, token=payload.token)
    await revoke_all_sessions(db, result.user.id)
    await biometric_service.revoke_all_devices(db, result.user.id)
    clear_session_cookie(response)
    await idempotency.purge_for_user(db, user_id=result.user.id)

    if (
        post.configured
        and result.old_email_verified
        and not email_tokens.is_released_placeholder_email(result.old_email)
    ):
        mail_lang = normalize_language(result.user.preferred_language)
        if current_language() == "en":
            mail_lang = "en"
        background.add_task(
            _send_quietly,
            post,
            email_changed_notice_mail(
                to=result.old_email,
                full_name=result.user.full_name,
                url=_frontend_url("/logg-inn/"),
                language=mail_lang,
            ),
        )

    await db.commit()
    return EmailChangeConfirmResponse(email=result.new_email)


@router.post(
    "/email/release",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Release an unconfirmed email address from a BankID account",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def release_unconfirmed_email(payload: EmailTokenRequest, db: DbSession) -> None:
    """Release an unconfirmed email address held by a BankID signup («Frigjør e-postadresse»).

    Used by the real owner of an email inbox who received a BankID sign-in
    notice with a single-use release link from ``POST /api/v1/auth/password/forgot``
    because someone typed their email address during a BankID registration and
    never confirmed it.

    Replaces the BankID account's unconfirmed email with a unique
    ``@released.invalid`` placeholder and retires every open email token for
    that account, freeing the original address immediately so its real owner
    can sign up with password, Google, Microsoft, Apple, or BankID.

    Honors BankID Merchant Terms § 7.2 (no ID-veksling): requires no session,
    issues no session, sets no password, reveals nothing about the BankID
    account, and leaves the BankID account's identity, memberships, and books
    untouched. The BankID user can enter their own email address later via
    ``PUT /api/v1/account/email`` on ``/konto/``. Closed to API keys.

    Refusals:

    - 400 ``invalid_email_token``: the link is unknown, expired, already used,
      superseded, belongs to another purpose, or the email address has since
      been confirmed (verified BankID addresses can never be released).
    """
    await email_tokens.release_unconfirmed_bankid_email(db, token=payload.token)
    await db.commit()


@router.post("/email/verification", status_code=status.HTTP_202_ACCEPTED)
async def send_verification(
    user: CurrentUser, db: DbSession, post: OutgoingMail
) -> MailSentResponse:
    """Mail the signed-in account a fresh confirmation link.

    Inline, unlike the one sent at signup: the person pressed a button and is
    waiting to hear whether it went, which is the invitation's reasoning. The
    previous link stops working, so only the newest message is live.
    """
    if not post.configured:
        raise EmailDeliveryUnavailableError("denne installasjonen sender ikke e-post")
    link = await email_tokens.issue_verification_link(db, user, enforce_cooldown=True)
    await db.commit()
    delivery = await post.send(_verification_message(link))
    return MailSentResponse(sent=delivery.sent)


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> Response:
    """Mail a reset link to ``email`` if it has an account. Never say whether it does.

    The same 202 and the same empty body for an address with an account, one
    without, a deactivated one and one that has hit the hourly cap. The message
    is sent in a background task, after the response, so the time a relay takes
    to answer is not a second way of saying the same thing. The remaining
    difference is spelled out in
    :func:`myntos.domain.identity.email_tokens.request_password_reset`.

    Returns an explicit empty :class:`Response` rather than ``None`` because
    FastAPI serialises ``None`` on a 202 into JSON ``null`` instead of an empty
    body.

    A deployment that sends no mail answers 503 before looking anything up:
    that is a fact about the deployment, the same for every address.

    An account that signs in with BankID gets the same 202 and a message that
    says so, with a link to the login page and nothing that sets a password
    (:func:`myntos.domain.identity.account_mail.bankid_sign_in_mail`). If that
    BankID account's email address has never been confirmed, the message also
    includes a single-use link to ``/frigjor-epost/`` so the real owner of the
    inbox can release their address without gaining access to the BankID
    account.
    """
    if not post.configured:
        raise EmailDeliveryUnavailableError("denne installasjonen sender ikke e-post")
    rate_limit.check_password_reset_rate_limit(request)
    await verify_turnstile(
        payload.turnstile_token,
        remote_ip=rate_limit.client_ip(request),
    )
    link = await email_tokens.request_password_reset(db, email=payload.email)
    if link is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    if isinstance(link, BankidNotice):
        mail_lang = normalize_language(link.user.preferred_language)
        if current_language() == "en":
            mail_lang = "en"
        release_url = (
            _frontend_link("/frigjor-epost/", link.release_token)
            if link.release_token is not None
            else None
        )
        release_minutes = (
            get_settings().password_reset_lifetime_minutes
            if link.release_token is not None
            else None
        )
        background.add_task(
            _send_quietly,
            post,
            bankid_sign_in_mail(
                to=link.user.email,
                # Do not disclose the BankID holder's name to an unconfirmed inbox.
                full_name=None if link.release_token is not None else link.user.full_name,
                url=_frontend_url("/logg-inn/"),
                release_url=release_url,
                release_minutes=release_minutes,
                language=mail_lang,
            ),
        )
        await db.commit()
        return Response(status_code=status.HTTP_202_ACCEPTED)
    mail_lang = normalize_language(link.user.preferred_language)
    if current_language() == "en":
        mail_lang = "en"
    background.add_task(
        _send_quietly,
        post,
        password_reset_mail(
            to=link.user.email,
            full_name=link.user.full_name,
            url=_frontend_link("/nytt-passord/", link.token),
            minutes=get_settings().password_reset_lifetime_minutes,
            language=mail_lang,
        ),
    )
    await db.commit()
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/password/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def reset_password(payload: ResetPasswordRequest, db: DbSession) -> None:
    """Set a new password with a reset link, and sign the account out everywhere.

    Every session ends, with no exception for the caller's own: unlike a
    password change, nobody here has proved they were the one signed in. A
    reset is what somebody does when they think another person has their
    password, and leaving that person's session alive would make it theatre.
    No session is issued either; the person signs in with the new password,
    which is also the proof that they typed what they meant to. Two-factor
    authentication (TOTP and recovery codes) stays active after a password
    reset so a compromised email inbox cannot bypass 2FA; only pending login
    challenges from the old password are discarded.

    A link for an account that signs in with BankID is refused with 409
    ``bankid_account``, however it came to exist.
    """
    user = await email_tokens.reset_password(
        db, token=payload.token, new_password=payload.new_password
    )
    await revoke_all_sessions(db, user.id)
    # Revoke enrolled mobile biometric devices as well as sessions and agent keys
    # so a compromise-driven password reset invalidates every credential.
    await biometric_service.revoke_all_devices(db, user.id)
    # And every key, for the same reason: whoever had the password could have
    # made one, and a key outlives the session it was made in.
    await agent_keys.stop_keys(db, reason=AgentKeyStop.PASSWORD_RESET, user_id=user.id)
    await idempotency.purge_for_user(db, user_id=user.id)
    await db.commit()


@router.post(
    "/switch-to-email/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def confirm_switch_to_email(payload: ResetPasswordRequest, db: DbSession) -> None:
    """Finish moving a BankID account to e-mail and password, with the mailed link.

    The link from ``POST /account/switch-to-email``, opened at /bytt-til-epost/.
    This, and not the request, is when BankID stops working: the password is
    set, the BankID link deleted and the address confirmed together, because
    the link is the proof that the inbox is the person's, and BankID must not
    be what makes the password (docs/integrations/bankid.md).

    Every session ends, the caller's included, for the reason a reset gives:
    nobody here proved they were the one signed in, and the sessions BankID
    opened were opened by a way in that no longer exists. No session is issued;
    the person signs in with the new password. Same body as a reset, because
    it is the same question: which link, and which password.
    """
    user = await email_tokens.complete_switch_to_email(
        db, token=payload.token, new_password=payload.new_password
    )
    await revoke_all_sessions(db, user.id)
    await biometric_service.revoke_all_devices(db, user.id)
    await agent_keys.stop_keys(
        db,
        reason=AgentKeyStop.PASSWORD_RESET,
        user_id=user.id,
    )
    await idempotency.purge_for_user(db, user_id=user.id)
    await db.commit()


@router.post(
    "/invitations/lookup",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def lookup_invitation(
    payload: AcceptInvitationRequest, db: DbSession
) -> InvitationLookupResponse:
    """Describe an invitation without accepting it, and without a session.

    The page an invitation link opens has to say who is asking and into what
    before it asks anybody to create an account. Everything it answers is
    already in the email the reader is holding, so the token buys no information
    it did not carry; an unusable token gets one refusal for every reason, so a
    guessed one cannot be told from a spent one.

    POST rather than GET, with the token in the body, for the reason the
    acceptance is a POST: a secret in a query string ends up in access logs,
    browser history and Referer headers.
    """
    described = await service.describe_invitation(db, token=payload.token)
    return InvitationLookupResponse(
        company_name=described.company_name,
        email=described.email,
        role=described.role.value,
        expires_at=described.expires_at,
        inviter_name=described.inviter_name,
        full_name=described.full_name,
    )


@router.post("/invitations/accept")
async def accept_invitation(
    payload: AcceptInvitationRequest, user: CurrentUser, db: DbSession, post: OutgoingMail
) -> SessionResponse:
    """Take up an invitation to one company's books.

    Requires being signed in: the invitation grants access *to an account of
    your own*, so that account has to exist first. A recipient without one
    registers (or signs in with Google) using the invited address, then comes
    back here.

    What it grants is the invited company and nothing else. The invitee does
    not join the sender's account, cannot see its other companies, and cannot
    add companies to it.
    """
    await service.accept_invitation(
        db,
        token=payload.token,
        user=user,
        require_verified_email=post.configured,
    )
    return await _session_response(db, user)
