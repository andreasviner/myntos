"""HTTP API routes for WebAuthn passkeys (FIDO2) and per-company 2FA policy.

- Account passkey management under ``/api/v1/account/passkeys/...`` (browser
  human sessions only; closed to API keys).
- Passwordless passkey sign-in under ``/api/v1/auth/passkeys/...`` (public,
  mints a normal revocable ``UserSession`` cookie/token; closed to API keys).
- Company 2FA policy under ``/api/v1/companies/{company_id}/sikkerhet/2fa-policy``
  (``GET`` readable with ``KEY_READ``; ``PUT`` human-only ``organization:manage``).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentSession,
    CurrentUser,
    DbSession,
    OutgoingMail,
    set_session_cookie,
)
from myntos.api.v1.account import notify_security_event
from myntos.auth import idempotency, passkeys, rate_limit
from myntos.auth.sessions import issue_session
from myntos.core.clock import as_utc, utc_now
from myntos.core.mail import Mailer
from myntos.domain.identity import service as identity_service
from myntos.domain.identity import totp_service
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import EmailVerificationRequiredError
from myntos.domain.identity.models import User

logger = logging.getLogger(__name__)

_PASSKEY_LOGIN_RATE_LIMIT = 30
_PASSKEY_LOGIN_WINDOW_SECONDS = 60.0
_PASSKEY_LOGIN_MAX_KEYS = 2048
_PASSKEY_LOGIN_LIMITER = rate_limit.SlidingWindowLimiter(
    window_seconds=_PASSKEY_LOGIN_WINDOW_SECONDS,
    max_keys=_PASSKEY_LOGIN_MAX_KEYS,
)


def reset_passkey_login_rate_limits() -> None:
    """Clear in-memory passkey login rate-limit state (for tests)."""
    _PASSKEY_LOGIN_LIMITER.reset()


def _check_passkey_login_rate_limit(request: Request) -> None:
    """Per-IP rolling-minute rate limit on unauthenticated passkey login endpoints (SEC-21)."""
    allowed, retry = _PASSKEY_LOGIN_LIMITER.allow(
        rate_limit.rate_limit_ip(request),
        limit=_PASSKEY_LOGIN_RATE_LIMIT,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="for mange innloggingsforsøk med passnøkkel. Vent et øyeblikk og prøv igjen.",
            headers={"Retry-After": str(max(1, retry))},
        )


def _notify_passkey_event(
    background: BackgroundTasks,
    post: Mailer,
    user: User,
    *,
    event_nb: str,
    event_en: str,
) -> None:
    notify_security_event(
        background, post, user, event_nb=event_nb, event_en=event_en, context="passkey"
    )


router = APIRouter()


# --- Schemas ------------------------------------------------------------------


class PasskeyInfo(BaseModel):
    """One active WebAuthn passkey registered on the signed-in user's account."""

    id: int
    device_name: str
    algorithm: int
    transports: list[str]
    sign_count: int
    created_at: datetime
    last_used_at: datetime | None


class PasskeyRegisterBeginRequest(BaseModel):
    """Re-authentication proof required before minting a passkey registration challenge (SEC-06)."""

    password: str | None = Field(default=None, max_length=1024)
    totp_code: str | None = Field(default=None, max_length=64)


class PasskeyRegisterBeginResponse(BaseModel):
    """WebAuthn ``PublicKeyCredentialCreationOptions`` JSON for ``navigator.credentials.create``."""

    challenge: str
    rp: dict[str, str]
    user: dict[str, str]
    pubKeyCredParams: list[dict[str, Any]]  # noqa: N815 - W3C WebAuthn spec key
    timeout: int
    attestation: str
    excludeCredentials: list[dict[str, str]]  # noqa: N815 - W3C WebAuthn spec key
    authenticatorSelection: dict[str, Any]  # noqa: N815 - W3C WebAuthn spec key


class PasskeyRegisterFinishRequest(BaseModel):
    """Browser attestation payload returned by ``navigator.credentials.create()``."""

    credential_id: str = Field(min_length=1, max_length=1024)
    client_data_json: str = Field(min_length=1, max_length=16384)
    attestation_object: str = Field(min_length=1, max_length=65536)
    device_name: str = Field(min_length=1, max_length=120)
    transports: list[str] = Field(default_factory=list, max_length=10)


class PasskeyLoginBeginRequest(BaseModel):
    """Optional email hint to narrow ``allowCredentials`` during passkey sign-in."""

    email: str | None = Field(default=None, max_length=320)


class PasskeyLoginBeginResponse(BaseModel):
    """WebAuthn ``PublicKeyCredentialRequestOptions`` JSON for ``navigator.credentials.get``."""

    challenge: str
    rpId: str  # noqa: N815 - W3C WebAuthn spec key
    timeout: int
    userVerification: str  # noqa: N815 - W3C WebAuthn spec key
    allowCredentials: list[dict[str, str]]  # noqa: N815 - W3C WebAuthn spec key


class PasskeyLoginFinishRequest(BaseModel):
    """Browser assertion payload returned by ``navigator.credentials.get()``."""

    credential_id: str = Field(min_length=1, max_length=1024)
    client_data_json: str = Field(min_length=1, max_length=16384)
    authenticator_data: str = Field(min_length=1, max_length=16384)
    signature: str = Field(min_length=1, max_length=4096)
    issue_bearer_token: bool = False


class PasskeyLoginResponse(BaseModel):
    """Authenticated user session returned after verifying a WebAuthn passkey assertion."""

    user_id: int
    email: str
    full_name: str
    bearer_token: str | None = None


class TwoFactorComplianceResponse(BaseModel):
    """Current caller's compliance with the company's mandatory 2FA policy."""

    role: str | None
    required: bool
    compliant: bool
    has_totp: bool
    has_passkey: bool
    is_bankid: bool


class CompanyTwoFactorSummaryResponse(BaseModel):
    """Member-wide 2FA compliance summary for the company."""

    total_members: int
    required_members: int
    compliant_required_members: int
    non_compliant_required_members: int


class CompanyTwoFactorPolicyResponse(BaseModel):
    """Company mandatory 2FA policy plus current compliance status."""

    company_id: int
    require_2fa_all: bool
    require_2fa_accountants: bool
    updated_at: datetime | None
    caller_compliance: TwoFactorComplianceResponse
    members_summary: CompanyTwoFactorSummaryResponse


class UpdateTwoFactorPolicyRequest(BaseModel):
    """Update the company's mandatory 2FA settings."""

    require_2fa_all: bool
    require_2fa_accountants: bool


# --- Account passkey routes (browser sessions only; closed to agent keys) -----


@router.get("/account/passkeys", tags=["account"], summary="List registered WebAuthn passkeys")
async def passkeys_list_own(user: CurrentUser, db: DbSession) -> list[PasskeyInfo]:
    """List every active WebAuthn passkey (Face ID, Touch ID, Windows Hello, security key)
    registered on the caller's Myntos account.

    Browser sessions only; closed to API keys (403 ``not_for_agent_keys``).
    """
    rows = await passkeys.list_user_passkeys(db, user.id)
    return [
        PasskeyInfo(
            id=row.id,
            device_name=row.device_name,
            algorithm=row.algorithm,
            transports=[t for t in row.transports.split(",") if t],
            sign_count=row.sign_count,
            created_at=as_utc(row.created_at),
            last_used_at=as_utc(row.last_used_at) if row.last_used_at is not None else None,
        )
        for row in rows
    ]


@router.post(
    "/account/passkeys/register/begin",
    tags=["account"],
    summary="Begin WebAuthn passkey registration",
)
async def passkeys_register_begin(
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    payload: Annotated[PasskeyRegisterBeginRequest | None, Body()] = None,
) -> PasskeyRegisterBeginResponse:
    """Start WebAuthn passkey registration by issuing a single-use 5-minute challenge.

    Requires re-authentication (password or fresh login within 10 minutes, plus a
    TOTP/recovery code if TOTP is active) and a verified email address when mail
    delivery is configured (SEC-06, SEC-08). Refused with 409 ``bankid_account``
    for BankID-only accounts. Browser sessions only; closed to API keys.
    """
    if await identity_service.is_bankid_account(db, user.id):
        from myntos.domain.identity.errors import BankidAccountError

        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke legge til passnøkler. "
            "BankIDs vilkår forbyr å koble andre innloggingsmetoder til en BankID-konto."
        )
    if post.configured and user.email_verified_at is None:
        raise EmailVerificationRequiredError(
            "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du registrerer "
            "en passnøkkel"
        )
    if len(await passkeys.list_user_passkeys(db, user.id)) >= passkeys.MAX_PASSKEYS_PER_USER:
        raise passkeys.PasskeyLimitError(
            f"kontoen har allerede maks antall passnøkler ({passkeys.MAX_PASSKEYS_PER_USER}). "
            "Fjern en gammel passnøkkel før du legger til en ny."
        )
    req = payload or PasskeyRegisterBeginRequest()
    await identity_service.confirm_identity(
        db,
        user,
        password=req.password,
        session=session,
        action="registrere en passnøkkel",
    )
    if await totp_service.verify_second_factor(db, user, code=req.totp_code):
        await db.commit()
    rp_id = passkeys.resolve_rp_id(request.headers.get("Origin"))
    opts = await passkeys.begin_registration(db, user, rp_id=rp_id)
    return PasskeyRegisterBeginResponse(
        challenge=opts.challenge,
        rp={"id": opts.rp_id, "name": opts.rp_name},
        user={
            "id": opts.user_id_b64,
            "name": opts.user_email,
            "displayName": opts.user_full_name,
        },
        pubKeyCredParams=[
            {"type": "public-key", "alg": passkeys.COSE_ALG_ES256},
            {"type": "public-key", "alg": passkeys.COSE_ALG_RS256},
        ],
        timeout=opts.timeout_ms,
        attestation="none",
        excludeCredentials=[
            {"type": "public-key", "id": cid} for cid in opts.exclude_credential_ids
        ],
        authenticatorSelection={
            "residentKey": "preferred",
            "userVerification": "required",
        },
    )


@router.post(
    "/account/passkeys/register/finish",
    status_code=status.HTTP_201_CREATED,
    tags=["account"],
    summary="Complete WebAuthn passkey registration",
)
async def passkeys_register_finish(
    payload: PasskeyRegisterFinishRequest,
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> PasskeyInfo:
    """Verify the browser's WebAuthn attestation object and store the passkey public key.

    Decodes CBOR ``attestationObject``, verifies ``clientDataJSON`` challenge,
    origin, ``rpIdHash``, user presence, and user verification, extracts the COSE
    ES256 (``-7``) or RS256 (``-257``) public key as PEM, and consumes the
    challenge atomically. Browser sessions only; closed to API keys.
    """
    origins = passkeys.allowed_webauthn_origins(request.headers.get("Origin"))
    cred = await passkeys.finish_registration(
        db,
        user,
        credential_id=payload.credential_id,
        client_data_json_b64=payload.client_data_json,
        attestation_object_b64=payload.attestation_object,
        device_name=payload.device_name,
        transports=payload.transports,
        allowed_origins=origins,
    )
    session.mfa_verified_at = utc_now()
    _notify_passkey_event(
        background,
        post,
        user,
        event_nb=f"ny passnøkkel («{cred.device_name}») ble registrert",
        event_en=f"a new passkey ('{cred.device_name}') was registered",
    )
    return PasskeyInfo(
        id=cred.id,
        device_name=cred.device_name,
        algorithm=cred.algorithm,
        transports=[t for t in cred.transports.split(",") if t],
        sign_count=cred.sign_count,
        created_at=as_utc(cred.created_at),
        last_used_at=as_utc(cred.last_used_at) if cred.last_used_at is not None else None,
    )


@router.delete(
    "/account/passkeys/{passkey_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["account"],
    summary="Revoke a registered WebAuthn passkey",
)
async def passkeys_revoke_own(
    passkey_id: int,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> None:
    """Revoke one registered passkey on the caller's account immediately.

    Purges pending passkey registration challenges for the account, clears
    passkey-derived ``mfa_verified_at`` markers on live sessions so a revoked
    passkey cannot keep satisfying mandatory company 2FA, and clears cached
    idempotency responses. Returns 404 ``passkey_not_found`` for an unknown,
    already-revoked, or another user's passkey id. Browser sessions only;
    closed to API keys.
    """
    del session
    await passkeys.revoke_passkey(db, user_id=user.id, passkey_id=passkey_id)
    await idempotency.purge_for_user(db, user_id=user.id)
    _notify_passkey_event(
        background,
        post,
        user,
        event_nb="en passnøkkel ble fjernet",
        event_en="a passkey was revoked",
    )
    await db.commit()


# --- Public passkey sign-in routes (closed to agent keys) ---------------------


@router.post(
    "/auth/passkeys/login/begin",
    tags=["auth"],
    summary="Begin WebAuthn passkey sign-in",
    dependencies=[Depends(_check_passkey_login_rate_limit)],
)
async def passkeys_login_begin(
    payload: PasskeyLoginBeginRequest,
    request: Request,
    db: DbSession,
) -> PasskeyLoginBeginResponse:
    """Issue a single-use 5-minute WebAuthn authentication challenge for passkey sign-in.

    Never populates ``allowCredentials`` for unauthenticated callers so the route
    cannot be used to enumerate accounts or credential IDs (SEC-21).
    """
    rp_id = passkeys.resolve_rp_id(request.headers.get("Origin"))
    opts = await passkeys.begin_login(db, rp_id=rp_id, email=payload.email)
    await db.commit()
    return PasskeyLoginBeginResponse(
        challenge=opts.challenge,
        rpId=opts.rp_id,
        timeout=opts.timeout_ms,
        userVerification="required",
        allowCredentials=[{"type": "public-key", "id": cid} for cid in opts.allow_credential_ids],
    )


@router.post(
    "/auth/passkeys/login/finish",
    tags=["auth"],
    summary="Complete WebAuthn passkey sign-in",
    dependencies=[Depends(_check_passkey_login_rate_limit)],
)
async def passkeys_login_finish(
    payload: PasskeyLoginFinishRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> PasskeyLoginResponse:
    """Verify a WebAuthn passkey assertion and open a normal revocable ``UserSession``.

    Verifies the ECDSA-P256 or RS256 signature over
    ``authenticatorData || SHA256(clientDataJSON)``, checks origin, ``rpIdHash``,
    user presence, user verification, and monotonic sign counter, consumes the
    challenge atomically, and sets the HttpOnly ``myntos_session`` cookie.
    """
    origins = passkeys.allowed_webauthn_origins(request.headers.get("Origin"))
    user = await passkeys.finish_login(
        db,
        credential_id=payload.credential_id,
        client_data_json_b64=payload.client_data_json,
        authenticator_data_b64=payload.authenticator_data,
        signature_b64=payload.signature,
        allowed_origins=origins,
    )
    issued = await issue_session(
        db,
        user,
        user_agent=request.headers.get("User-Agent"),
        ip_address=request.client.host if request.client else None,
        auth_method="passkey",
        mfa_verified_at=utc_now(),
    )
    set_session_cookie(response, issued.token)
    body = PasskeyLoginResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        bearer_token=issued.token if payload.issue_bearer_token else None,
    )
    await db.commit()
    return body


# --- Per-company mandatory 2FA policy -----------------------------------------


@router.get(
    "/companies/{company_id}/sikkerhet/2fa-policy",
    tags=["byraa"],
    summary="Get company mandatory 2FA policy and compliance",
    openapi_extra=KEY_READ,
)
async def security_get_2fa_policy(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CompanyTwoFactorPolicyResponse:
    """Read the company's mandatory 2FA policy and member compliance status.

    Reports whether two-factor authentication (TOTP authenticator app, WebAuthn
    passkey, or BankID) is required for all members (``require_2fa_all``) or for
    accountants/auditors and administrators (``require_2fa_accountants``:
    ``revisor``, ``admin``, ``owner``), along with the caller's own compliance
    and aggregate member compliance counts.
    """
    # Allow any active company member (including EMPLOYEE blocked by require_2fa_all)
    # to read the policy and their own compliance state; only roles with ledger:read
    # see aggregate member counts across the company.
    policy = await passkeys.get_company_security_policy(db, company=context.company)
    caller_comp = await passkeys.evaluate_company_2fa_compliance(
        db, context.company, user, session=context.session
    )
    if has_permission(context.membership.role, Permission.LEDGER_READ):
        summary = await passkeys.summarize_company_2fa_compliance(db, context.company)
    else:
        summary = passkeys.CompanyTwoFactorSummary(0, 0, 0, 0)
    return CompanyTwoFactorPolicyResponse(
        company_id=context.company.id,
        require_2fa_all=policy.require_2fa_all if policy is not None else False,
        require_2fa_accountants=policy.require_2fa_accountants if policy is not None else False,
        updated_at=as_utc(policy.updated_at) if policy is not None else None,
        caller_compliance=TwoFactorComplianceResponse(
            role=caller_comp.role,
            required=caller_comp.required,
            compliant=caller_comp.compliant,
            has_totp=caller_comp.has_totp,
            has_passkey=caller_comp.has_passkey,
            is_bankid=caller_comp.is_bankid,
        ),
        members_summary=CompanyTwoFactorSummaryResponse(
            total_members=summary.total_members,
            required_members=summary.required_members,
            compliant_required_members=summary.compliant_required_members,
            non_compliant_required_members=summary.non_compliant_required_members,
        ),
    )


@router.put(
    "/companies/{company_id}/sikkerhet/2fa-policy",
    tags=["byraa"],
    summary="Update company mandatory 2FA policy (human-only)",
)
async def security_update_2fa_policy(
    payload: UpdateTwoFactorPolicyRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CompanyTwoFactorPolicyResponse:
    """Configure mandatory 2FA requirements for the company.

    Requires ``organization:manage`` (Administrator or Owner) and a human browser
    session; closed to API keys (rule 5: access & security management is human-only).
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    policy = await passkeys.upsert_company_security_policy(
        db,
        company=context.company,
        require_2fa_all=payload.require_2fa_all,
        require_2fa_accountants=payload.require_2fa_accountants,
        updated_by_user_id=user.id,
    )
    if payload.require_2fa_all or payload.require_2fa_accountants:
        # Clear cached company idempotency responses so newly non-compliant
        # members cannot replay prior 2xx payloads after policy tightening.
        await idempotency.purge_for_company(db, context.company.id)
    caller_comp = await passkeys.evaluate_company_2fa_compliance(
        db, context.company, user, session=context.session
    )
    summary = await passkeys.summarize_company_2fa_compliance(db, context.company)
    return CompanyTwoFactorPolicyResponse(
        company_id=context.company.id,
        require_2fa_all=policy.require_2fa_all,
        require_2fa_accountants=policy.require_2fa_accountants,
        updated_at=as_utc(policy.updated_at),
        caller_compliance=TwoFactorComplianceResponse(
            role=caller_comp.role,
            required=caller_comp.required,
            compliant=caller_comp.compliant,
            has_totp=caller_comp.has_totp,
            has_passkey=caller_comp.has_passkey,
            is_bankid=caller_comp.is_bankid,
        ),
        members_summary=CompanyTwoFactorSummaryResponse(
            total_members=summary.total_members,
            required_members=summary.required_members,
            compliant_required_members=summary.compliant_required_members,
            non_compliant_required_members=summary.non_compliant_required_members,
        ),
    )
