"""Self-service account profile and verified email-change request endpoints.

Kept alongside :mod:`myntos.api.v1.account` to stay within the FastAPI router
size budget while mounting cleanly under ``/api/v1/account``. Every route here
is human-only (closed to agent and integration keys).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, status

from myntos.api.deps import CurrentSession, CurrentUser, DbSession, OutgoingMail
from myntos.api.v1.account_schemas import (
    EmailChangeRequest,
    EmailChangeRequestResponse,
    UpdateAccountProfileRequest,
)
from myntos.api.v1.auth import UserResponse, build_user_response
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.i18n import current_language, normalize_language
from myntos.core.mail import Mail, Mailer
from myntos.domain.identity import email_tokens, service, totp_service
from myntos.domain.identity.account_mail import (
    email_change_confirm_mail,
    email_change_requested_alert_mail,
)

logger = logging.getLogger(__name__)

router = APIRouter()


async def _send_quietly(post: Mailer, message: Mail, *, context: str) -> None:
    try:
        await post.send(message)
    except Exception:
        logger.exception("failed to send %s mail", context)


@router.put(
    "/profile",
    status_code=status.HTTP_200_OK,
    summary="Update signed-in account display name",
)
async def update_profile(
    payload: UpdateAccountProfileRequest,
    user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Update the signed-in person's display name («Navn» under «Din konto»).

    Trims surrounding whitespace, collapses internal spaces, requires 2 to 120
    characters, and rejects control characters or line breaks. Updates only
    ``app_user.full_name``; never renames any ``Organization`` and never touches
    historical audit tombstones of erased users. Human sessions only; closed to
    API keys (403 ``not_for_agent_keys``).

    Refusals:

    - 422 ``invalid_full_name``: name is empty, shorter than 2 characters,
      longer than 120 characters, or contains line breaks/control characters.
    - 403 ``not_for_agent_keys``: called with an agent or integration key.
    """
    updated = await service.update_full_name(db, user, full_name=payload.full_name)
    body = await build_user_response(db, updated)
    await db.commit()
    return body


@router.post(
    "/email-change/request",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a two-step verified email address change",
)
async def request_email_change(
    payload: EmailChangeRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> EmailChangeRequestResponse:
    """Start changing the signed-in account's email address («Endre e-postadresse»).

    Step 1 of two-step verified self-service email change. Validates
    ``new_email`` (refusing invalid syntax or the current email address with
    422 ``invalid_email``), then requires proving identity via the current
    password every time on password accounts (even right after sign-in), or a
    fresh login within the last 10 minutes on passwordless federated accounts
    (``confirm_identity(...)``), plus a valid 6-digit TOTP or recovery code in
    ``totp_code`` when two-factor authentication is active.

    Mints a single-use 24-hour hashed confirmation token and mails a fragment
    link (``/bekreft-epostbytte/#token=...``) to ``new_email``. When the
    current address was already verified, also mails a security notice to the
    current address; unverified addresses (for example a typo at signup) are
    not emailed. If ``new_email`` already belongs to another account, no
    confirmation email is sent to that address and the response stays identical
    (202) to prevent account enumeration while enforcing the rolling-hour rate
    limit. When outgoing mail is unconfigured, returns 202 with
    ``email_sent: false``. Human sessions only; closed to API keys (403
    ``not_for_agent_keys``).

    Refusals:

    - 422 ``invalid_email``: ``new_email`` is invalid or identical to the
      account's current email address.
    - 403 ``reauthentication_required`` / ``reauthentication_failed``: password
      is missing or wrong (or recent login within 10 minutes is missing on a
      passwordless federated account).
    - 401 ``invalid_totp_code``: two-factor authentication is enabled and
      ``totp_code`` is missing or wrong.
    - 429 ``account_locked``: too many failed password or 2FA attempts.
    - 429 ``account_mail_rate_limited``: rolling-hour limit reached.
    - 403 ``not_for_agent_keys``: called with an agent or integration key.
    """
    # Validate email syntax and reject same-as-current before checking password
    # or consuming a TOTP step so a simple typo never counts toward lockout.
    email_tokens.validate_email_change_target(user, payload.new_email)
    await service.confirm_identity(
        db,
        user,
        password=payload.password,
        session=session,
        action="endre e-postadressen",
    )
    await totp_service.verify_second_factor(db, user, code=payload.totp_code)

    old_email = user.email
    old_email_verified = user.email_verified
    full_name = user.full_name
    mail_lang = normalize_language(user.preferred_language)
    if current_language() == "en":
        mail_lang = "en"

    link = await email_tokens.request_email_change(db, user, new_email=payload.new_email)
    await db.commit()

    if post.configured:
        base = get_settings().frontend_base_url.rstrip("/")
        if link is not None and link.row.new_email is not None:
            background.add_task(
                _send_quietly,
                post,
                email_change_confirm_mail(
                    to=link.row.new_email,
                    full_name=full_name,
                    url=f"{base}/bekreft-epostbytte/#token={link.token}",
                    expires_at=as_utc(link.row.expires_at),
                    language=mail_lang,
                ),
                context="email_change_confirm",
            )
        if old_email_verified and not email_tokens.is_released_placeholder_email(old_email):
            background.add_task(
                _send_quietly,
                post,
                email_change_requested_alert_mail(
                    to=old_email,
                    full_name=full_name,
                    url=f"{base}/konto/",
                    language=mail_lang,
                ),
                context="email_change_alert",
            )

    return EmailChangeRequestResponse(email_sent=post.configured)
