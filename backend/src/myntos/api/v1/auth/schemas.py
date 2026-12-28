"""Pydantic request and response schemas for authentication endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from myntos import ext
from myntos.core.i18n import Language
from myntos.domain.identity.models import IdentityProvider


class UserResponse(BaseModel):
    id: int
    # Plain str rather than EmailStr: a live BankID account whose unconfirmed
    # address was released by the address's real owner holds a synthetic
    # ``@released.invalid`` placeholder until its owner sets a new address on
    # ``/konto/``, and Pydantic's EmailStr refuses RFC 2606 ``.invalid``.
    email: str
    full_name: str
    email_verified: bool
    # True when an unconfirmed BankID email address was released and replaced
    # with an ``@released.invalid`` placeholder until the user enters a real one.
    email_released: bool = False
    # Which ways this account can sign in. The frontend needs it to decide
    # whether to offer "change password" or "set a password".
    has_password: bool
    providers: list[IdentityProvider]
    # Whether confirmed TOTP two-factor authentication is active on this account.
    totp_enabled: bool = False
    # Preferred interface, email, and AI response language ('nb' or 'en').
    preferred_language: Language = "nb"
    # Whether the user chose "Don't show again" on the external-AI invite warning.
    # Never suppresses the separate PSD2 bank-data approval warning.
    hide_agent_invite_warning: bool = False
    # Whether the user chose "Don't show again" on the per-payment PSD2
    # transaction fee confirmation popup (never bypasses the fee agreement gate).
    hide_psd2_payment_fee_confirm: bool = False
    # Whether the user prefers selecting a ledger account number directly when
    # booking incoming documents under Mottatt (/innkommende/) or Bank (/bank/).
    mottak_direct_account: bool = False
    # Allowlisted in-app paths pinned in the user's cross-device Favorites bar.
    favorite_nav_paths: list[str] = Field(default_factory=list)


class MembershipResponse(BaseModel):
    """The caller's standing on one account.

    Deliberately thin, and it used to be the centre of everything. The account
    is not shown to anybody any more: what a person may do with a set of books
    comes back with the books (``role`` and ``permissions`` on
    :class:`~myntos.api.v1.companies.CompanyResponse`), and what those books
    cost is on them too.

    What is left is the pair the frontend genuinely needs: which account new
    companies would be added to, and whether this caller may add them. The
    name is not here on purpose. An account is routinely called after the first
    company set up under it, and a name like that printed anywhere near a
    different company reads as that company's data having crossed over.
    """

    organization_id: int
    role: str
    permissions: list[str]


class SessionResponse(BaseModel):
    """What the frontend needs after a successful sign-in."""

    user: UserResponse
    memberships: list[MembershipResponse]
    # Populated only when the caller asked for a bearer token. Browser clients
    # get the httpOnly cookie instead and must never see the token in a body
    # their own scripts can read.
    session_token: str | None = None
    # Optional capabilities provided by installed in-process plugins (e.g. ``{"ki": true}``).
    # Mirrors ``GET /api/v1/health`` so signed-in frontends know what is mounted
    # without an extra round trip.
    features: dict[str, bool] = Field(default_factory=ext.health_features)


class RegisterRequest(BaseModel):
    # Email syntax and non-blank full_name are validated in
    # domain/identity/service.py (like password below), so user input mistakes
    # on our novalidate registration form return localized 422 domain refusals
    # (WARNING) instead of English Pydantic 422s logged at ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    # Hard ceiling at 1024 chars before NFKC/Argon2 (SEC-38); finer 256-char
    # policy and localized messages still live in validate_password.
    password: str = Field(max_length=1024)
    full_name: str = Field(max_length=255)
    # Optional: signup creates an organization either way, and most users have
    # no name in mind for it yet.
    organization_name: str | None = Field(default=None, max_length=255)
    preferred_language: Language | None = Field(
        default=None,
        description="Optional preferred language (`nb` or `en`); defaults to request language.",
    )
    issue_bearer_token: bool = False
    invitation_token: str | None = Field(
        default=None,
        max_length=256,
        description=(
            "Optional live company invitation token matching `email`; exempts the "
            "invited signup from Cloudflare Turnstile without consuming the invitation."
        ),
    )
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description=(
            "Optional Cloudflare Turnstile token, required for open signups when "
            "Turnstile is configured."
        ),
    )


class LoginRequest(BaseModel):
    # Email syntax is validated in domain/identity/service.py so user input
    # mistakes on novalidate login forms return localized 422 domain refusals
    # (WARNING) instead of English Pydantic 422s logged at ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    password: str = Field(max_length=1024)
    issue_bearer_token: bool = False


class TotpChallengeResponse(BaseModel):
    """Returned by ``POST /auth/login`` when the account requires a second factor.

    No session cookie is issued yet. The caller submits ``challenge_token`` and
    a 6-digit code (from an authenticator app when ``method == "totp"``, or
    from the sign-in email when ``method == "email"``) to
    ``POST /api/v1/auth/login/totp`` before ``expires_at``.
    """

    totp_required: Literal[True] = True
    challenge_token: str
    expires_at: datetime
    method: Literal["totp", "email"] = "totp"


class TotpLoginRequest(BaseModel):
    """Step 2 of password login for accounts with two-factor authentication."""

    challenge_token: str = Field(min_length=1, max_length=256)
    # 6-digit authenticator code or one of the 10-character recovery codes.
    code: str = Field(min_length=1, max_length=64)
    # Optional override; defaults to whatever ``POST /auth/login`` requested.
    issue_bearer_token: bool | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class InvitationLookupResponse(BaseModel):
    """What a live invitation says about itself, for the welcome page."""

    # The books being shared, which is what an invitation is for. Never the
    # account: the invitee gets access to this company and to nothing else on
    # it.
    company_name: str
    # The address the invitation was sent to. Shown so the recipient knows which
    # account to sign in with; the acceptance is refused for any other.
    email: EmailStr
    role: str
    expires_at: datetime
    # None when the person who sent it has since deleted their account.
    inviter_name: str | None = None
    # Who the inviter addressed it to, when they named somebody. Offered as the
    # name on the account being created, so a person invited by name does not
    # retype what the invitation already says.
    full_name: str | None = None


class ProviderResponse(BaseModel):
    """One federated sign-in method the interface may offer."""

    # Matches the path segment in /auth/{code}/start.
    code: str
    label: str


class ProvidersResponse(BaseModel):
    """Which sign-in methods this deployment offers."""

    password: bool
    # The policy's own number, so the sign-up form can state the rule instead of
    # repeating a literal that drifts the day the setting changes.
    password_min_length: int
    providers: list[ProviderResponse]
    # Whether this deployment sends mail at all. Address confirmation and
    # "forgot your password" are both a link only an inbox can carry, so the
    # interface offers neither when this is false, rather than offering a
    # button that can only fail.
    email_delivery: bool = False
    # Cloudflare Turnstile public site key when bot protection is enabled on
    # this deployment; None when inactive.
    turnstile_site_key: str | None = None


class EmailTokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)


class EmailChangeConfirmResponse(BaseModel):
    """Confirmed new email address after redeeming a single-use change link."""

    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    # Email syntax is validated in domain/identity/email_tokens.py so user
    # input mistakes on the novalidate password-reset form return localized
    # 422 domain refusals (WARNING) instead of English Pydantic 422s logged at
    # ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description="Optional Cloudflare Turnstile token, required when Turnstile is configured.",
    )


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(max_length=1024)


class MailSentResponse(BaseModel):
    """Whether a message the caller asked for actually left."""

    sent: bool


class BiometricChallengeRequest(BaseModel):
    """Request a single-use cryptographic challenge for an enrolled mobile device."""

    device_key_id: str = Field(min_length=16, max_length=256)


class BiometricChallengeResponse(BaseModel):
    """Short-lived challenge the mobile app signs after Face ID / Biometrics succeeds."""

    challenge_token: str
    nonce: str
    expires_at: datetime


class BiometricVerifyRequest(BaseModel):
    """Signed biometric challenge proving possession of the enrolled device key."""

    device_key_id: str = Field(min_length=16, max_length=256)
    challenge_token: str = Field(min_length=16, max_length=256)
    signature: str = Field(
        min_length=32,
        max_length=256,
        description=(
            "Base64-encoded ECDSA-SHA256 signature (ASN.1 DER or 64-byte raw r||s) over "
            "'myntos-biometric-login-v1\\n{device_key_id}\\n{nonce}'."
        ),
    )
    issue_bearer_token: bool = Field(
        default=True,
        description="Return ``session_token`` in the response body for Authorization: Bearer use.",
    )


class BankidLinkRequest(BaseModel):
    # Required when the account has a password, ignored when it has none, as
    # for deleting the account: see myntos.domain.identity.service.confirm_identity.
    password: str | None = Field(default=None, max_length=1024)
    # Required when confirmed TOTP is enabled on the account (SEC-06).
    totp_code: str | None = Field(default=None, max_length=64)
    # Where the browser goes once the switch is done. Kept only if site-relative.
    redirect_to: str | None = Field(default=None, max_length=512)


class AuthorizationUrlResponse(BaseModel):
    """Where to send the browser next: the provider's own page."""

    authorization_url: str


class MobileOAuthExchangeRequest(BaseModel):
    """Redeem a single-use mobile OAuth handoff code with its PKCE verifier."""

    code: str = Field(min_length=16, max_length=256)
    code_verifier: str = Field(min_length=43, max_length=128)
    issue_bearer_token: bool = True


class AppleNativeLoginRequest(BaseModel):
    """Native Sign in with Apple credential from the Myntos iOS app."""

    identity_token: str = Field(min_length=32, max_length=8192)
    raw_nonce: str = Field(min_length=16, max_length=256)
    full_name: str | None = Field(default=None, max_length=255)
    issue_bearer_token: bool = True


class ProviderSignupLookupResponse(BaseModel):
    """What the page asking for an address says before it asks."""

    provider: IdentityProvider
    provider_label: str
    # The name the account will have, from BankID. Shown, not offered for
    # editing: that BankID vouched for it is the point.
    full_name: str
    expires_at: datetime
    # Where to go once the account exists: an invitation, typically.
    redirect_to: str | None


class CompleteProviderSignupRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    # Email syntax is validated in domain/identity/provider_signup.py so user
    # input mistakes on the novalidate provider-signup form return localized
    # 422 domain refusals (WARNING) instead of English Pydantic 422s logged at
    # ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    organization_name: str | None = Field(default=None, max_length=255)
    preferred_language: Language | None = Field(
        default=None,
        description="Optional preferred language (`nb` or `en`); defaults to request language.",
    )
    issue_bearer_token: bool = False
    turnstile_token: str | None = Field(
        default=None,
        max_length=4096,
        description=(
            "Optional legacy field accepted for backwards compatibility; ignored "
            "because the single-use BankID-backed signup token already proves a "
            "verified human without loading third-party scripts onto `/fullfor-registrering/`."
        ),
    )
