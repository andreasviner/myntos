"""Mobile OAuth PKCE code exchange and native Sign in with Apple routes."""

from __future__ import annotations

import hmac
from typing import Any, cast

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import CursorResult, select, update
from sqlalchemy.exc import IntegrityError

from myntos.api.deps import DbSession
from myntos.auth import agent_keys, idempotency, rate_limit
from myntos.auth.oidc import OidcError
from myntos.auth.sessions import revoke_all_sessions
from myntos.auth.tokens import hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity import biometric_service, service, totp_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    InvalidCredentialsError,
)
from myntos.domain.identity.models import (
    AgentKeyStop,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    User,
    UserIdentity,
)

from .helpers import (
    _APPLE_NATIVE_REPLAY_LIFETIME,
    _APPLE_NATIVE_REPLAY_NONCE,
    _MOBILE_EXCHANGE_NONCE,
    _PKCE_PATTERN,
    AppleVerifier,
    _pkce_s256,
    _sign_in,
    logger,
)
from .schemas import (
    AppleNativeLoginRequest,
    MobileOAuthExchangeRequest,
    SessionResponse,
    TotpChallengeResponse,
)

router = APIRouter(tags=["auth"])


@router.post(
    "/mobile/exchange",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def exchange_mobile_oauth(
    payload: MobileOAuthExchangeRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> SessionResponse:
    """Exchange a one-time mobile Google/Microsoft OAuth code for a Myntos session.

    Verifies the RFC 7636 S256 PKCE verifier against the challenge submitted at
    ``GET /api/v1/auth/{provider}/start?mobile_challenge=...``, atomically
    consumes the 2-minute handoff record, and mints a revocable session carrying
    the mobile client's User-Agent. Closed to API keys.
    """
    if not _PKCE_PATTERN.match(payload.code_verifier):
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    now = utc_now()
    code_hash = hash_token(payload.code.strip())
    row = await db.scalar(
        select(OAuthLoginAttempt).where(
            OAuthLoginAttempt.state == code_hash,
            OAuthLoginAttempt.nonce == _MOBILE_EXCHANGE_NONCE,
        )
    )
    if (
        row is None
        or row.user_id is None
        or row.consumed_at is not None
        or as_utc(row.expires_at) <= now
    ):
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    claimed = await db.execute(
        update(OAuthLoginAttempt)
        .where(
            OAuthLoginAttempt.id == row.id,
            OAuthLoginAttempt.consumed_at.is_(None),
            OAuthLoginAttempt.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    expected_challenge = _pkce_s256(payload.code_verifier)
    if not hmac.compare_digest(row.code_verifier, expected_challenge):
        # Burn the stolen code permanently even though the request fails.
        await db.commit()
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    user = await db.get(User, row.user_id)
    if user is None or user.deleted_at is not None:
        await db.commit()
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")
    if not user.is_active:
        await db.commit()
        raise AccountDisabledError("kontoen er deaktivert")
    if await service.is_bankid_account(db, user.id):
        await db.commit()
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")
    # Re-check that the federated identity is still linked and TOTP was not
    # enabled between the OAuth callback and mobile PKCE redemption (TOCTOU).
    linked_id = await db.scalar(
        select(UserIdentity.id).where(
            UserIdentity.user_id == user.id,
            UserIdentity.provider == row.provider,
        )
    )
    if linked_id is None:
        await db.commit()
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")
    if row.provider is not IdentityProvider.BANKID and await totp_service.has_confirmed_totp(
        db, user.id
    ):
        await db.commit()
        raise InvalidCredentialsError("ugyldig eller utløpt innloggingskode")

    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method=row.provider.value,
        mfa_verified=row.provider is IdentityProvider.BANKID,
    )


@router.post(
    "/apple/native",
    dependencies=[Depends(rate_limit.check_login_rate_limit)],
)
async def login_apple_native(
    payload: AppleNativeLoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    verifier: AppleVerifier,
) -> SessionResponse | TotpChallengeResponse:
    """Verify a native iOS Sign in with Apple token and mint a Myntos session.

    Validates the RS256 signature against Apple's published JWKS, checks
    ``iss``, ``aud``, ``exp``, and ``sha256(raw_nonce) == nonce``, enforces all
    Myntos identity rules (existing-account-only login without mobile
    registration, verified email linking, BankID-only protection, reclamation
    of unconfirmed accounts, and confirmed TOTP 2FA), and returns a revocable
    Bearer session token. Closed to API keys.
    """
    try:
        profile = await verifier.verify(
            identity_token=payload.identity_token,
            raw_nonce=payload.raw_nonce,
            full_name=payload.full_name,
        )
    except OidcError:
        rate_limit.record_failed_login_attempt(request)
        logger.warning("Native Apple sign-in token verification failed", exc_info=True)
        raise InvalidCredentialsError(
            "vi fikk ikke bekreftet innloggingen med Apple. Prøv igjen."
        ) from None

    # Enforce single-use replay protection for the verified Apple identity JWT so
    # an intercepted token cannot mint additional sessions within Apple's exp window.
    # Hash the cryptographically signed JWS signing input (header.payload) rather
    # than the full string: PyJWT accepts padded base64url on the signature segment,
    # which would otherwise bypass replay detection with a different full-token hash.
    replay_now = utc_now()
    raw_jwt = payload.identity_token.strip()
    signing_input = raw_jwt.rsplit(".", 1)[0] if raw_jwt.count(".") == 2 else raw_jwt
    replay_marker = hash_token(f"apple_native_v1:{signing_input}")
    try:
        async with db.begin_nested():
            db.add(
                OAuthLoginAttempt(
                    provider=IdentityProvider.APPLE,
                    state=replay_marker,
                    nonce=_APPLE_NATIVE_REPLAY_NONCE,
                    code_verifier="consumed",
                    redirect_to=None,
                    created_at=replay_now,
                    expires_at=replay_now + _APPLE_NATIVE_REPLAY_LIFETIME,
                    consumed_at=replay_now,
                    intent=OAuthIntent.LOGIN,
                    user_id=None,
                )
            )
            await db.flush()
    except IntegrityError:
        raise InvalidCredentialsError(
            "innloggingen med Apple er allerede brukt. Prøv igjen."
        ) from None

    try:
        # Mobile companion sign-in never registers new accounts or organizations
        # on-device; unknown Apple identities are refused with 403 no_linked_account.
        signed = await service.sign_in_with_provider(
            db, IdentityProvider.APPLE, profile, allow_create=False
        )
    except ValueError:
        raise InvalidCredentialsError(
            "Apple delte ikke e-postadressen din. Prøv igjen og tillat deling av e-post."
        ) from None

    user = signed.user
    if not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if signed.reclaimed:
        await revoke_all_sessions(db, user.id)
        await biometric_service.revoke_all_devices(db, user.id)
        await agent_keys.stop_keys(db, reason=AgentKeyStop.RECLAIMED, user_id=user.id)
        await idempotency.purge_for_user(db, user_id=user.id)

    if not signed.reclaimed and await totp_service.has_confirmed_totp(db, user.id):
        challenge = await totp_service.issue_login_challenge(
            db, user, issue_bearer_token=payload.issue_bearer_token
        )
        await db.commit()
        return TotpChallengeResponse(
            totp_required=True,
            challenge_token=challenge.token,
            expires_at=challenge.expires_at,
        )

    return await _sign_in(
        db,
        request,
        response,
        user,
        want_token=payload.issue_bearer_token,
        auth_method=IdentityProvider.APPLE.value,
        mfa_verified=False,
    )
