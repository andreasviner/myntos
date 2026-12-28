"""Pydantic request/response schemas for :mod:`myntos.api.v1.account`."""

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from myntos.core.i18n import Language
from myntos.domain.identity.favorites import (
    MAX_FAVORITE_NAV_PATHS,
    normalize_favorite_nav_paths,
)
from myntos.domain.identity.models import BiometricPlatform, IdentityProvider


class SessionInfo(BaseModel):
    """One place the caller is signed in, described just enough to recognise it."""

    id: int
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    # "Firefox på Linux", or None when the browser said nothing recognisable.
    # Never the raw user agent and never the IP address: see myntos.auth.devices.
    device: str | None
    # The session this request came in on. The page marks it rather than
    # offering to end it, because ending it is signing out.
    current: bool


class CompanyOutcomeResponse(BaseModel):
    company_id: int
    company_name: str
    # leaves | deleted | closed | blocks_members | blocks_books
    fate: str


class ErasurePlanResponse(BaseModel):
    """What deleting the account would do, for the page to say before it does."""

    companies: list[CompanyOutcomeResponse]
    # Whether the account stays as a tombstone with the name on it, because a
    # set of books names this person as the one who registered something.
    keeps_name: bool
    blocked: bool
    # How the person proves it is them: their password, or a login within the
    # last few minutes when there is no password to type.
    requires_password: bool
    # For an account without a password: until when the current login counts as
    # recent. None for an account with one.
    recent_login_until: datetime | None
    # True when confirmed TOTP 2FA is active and ``totp_code`` must be supplied
    # on ``POST /api/v1/account/erasure``.
    requires_totp: bool = False


class IdentityInfo(BaseModel):
    """One provider the caller can sign in with."""

    provider: IdentityProvider
    label: str
    linked_at: datetime
    last_login_at: datetime | None
    # Whether removing it would still leave a way in. Decided here, so the page
    # never offers a button the backend would refuse. Never true for BankID,
    # which is left only by switching to e-mail.
    removable: bool


class SwitchToEmailResponse(BaseModel):
    """Whether the link left, and for which address, so the page can say where."""

    sent: bool
    email: EmailStr


class UpdateUnconfirmedEmailRequest(BaseModel):
    """Replacement email address for a BankID account whose address is unconfirmed or released."""

    # Validated in domain/identity/service.py via validate_email_address() so
    # user typos return localized 422 invalid_email (WARNING) instead of raw
    # Pydantic 422s logged at ERROR on /drift/.
    email: str = Field(max_length=320, json_schema_extra={"format": "email"})


class UpdateAccountProfileRequest(BaseModel):
    """Updated self-service display name for the signed-in person's account."""

    # Validated in domain/identity/service via validate_full_name() so blank,
    # too-short, too-long, or newline-bearing inputs return localized 422
    # invalid_full_name (WARNING) instead of raw Pydantic 422s on /drift/.
    full_name: str = Field(max_length=255)


class EmailChangeRequest(BaseModel):
    """Request a single-use link to change the signed-in account's email address."""

    # Validated in domain/identity/email_tokens.py via validate_email_change_target()
    # so typos or unchanged addresses return localized 422 invalid_email.
    new_email: str = Field(max_length=320, json_schema_extra={"format": "email"})
    # Always required when the account has a password (even right after login);
    # ignored on passwordless federated accounts, which must have signed in
    # within the last 10 minutes.
    password: str | None = Field(default=None, max_length=1024)
    # Required when confirmed TOTP two-factor authentication is enabled
    # (accepts a 6-digit authenticator code or an unused recovery code).
    totp_code: str | None = Field(default=None, max_length=64)


class EmailChangeRequestResponse(BaseModel):
    """Acknowledgement that a self-service email-change request was processed."""

    email_sent: bool


class EraseRequest(BaseModel):
    # Required when the account has a password, ignored when it has none. Not
    # validated against the password policy: an old password set under a
    # different policy must still be accepted as proof.
    password: str | None = Field(default=None, max_length=1024)
    # Required when confirmed TOTP two-factor authentication is enabled on the
    # account (accepts a 6-digit TOTP code or an unused recovery code).
    totp_code: str | None = Field(default=None, max_length=64)


class TotpStatusResponse(BaseModel):
    """Whether TOTP two-factor authentication is available and enabled on this account."""

    available: bool
    enabled: bool
    pending: bool
    confirmed_at: datetime | None
    recovery_codes_remaining: int
    can_enable: bool


class TotpPasswordRequest(BaseModel):
    """Current password (plus 2FA code when active) required for TOTP security changes."""

    password: str | None = Field(default=None, max_length=1024)
    # Required when disabling TOTP or rotating recovery codes (SEC-19).
    code: str | None = Field(default=None, max_length=64)


class TotpSetupResponse(BaseModel):
    """Freshly minted TOTP seed and provisioning URI, returned once during setup."""

    secret: str
    otpauth_uri: str
    issuer: str
    account_name: str
    digits: int
    period: int


class TotpConfirmRequest(BaseModel):
    """First 6-digit code from the authenticator app to activate TOTP."""

    code: str = Field(min_length=1, max_length=32)


class TotpRecoveryCodesResponse(BaseModel):
    """Eight single-use recovery codes, shown once and stored only as SHA-256 hashes."""

    recovery_codes: list[str]


class BiometricDeviceEnrollRequest(BaseModel):
    """Register an iOS or Android device public key for Face ID / Biometric sign-in."""

    device_name: str = Field(
        min_length=1,
        max_length=120,
        description="Human-readable device label shown on /konto/, e.g. 'iPhone 16 Pro'.",
    )
    platform: BiometricPlatform = Field(description="Mobile platform: `ios` or `android`.")
    public_key_spki: str = Field(
        min_length=32,
        max_length=512,
        description="Base64-encoded X.509 SPKI DER (or PEM) NIST P-256 public key.",
    )
    password: str | None = Field(default=None, max_length=1024)
    totp_code: str | None = Field(default=None, max_length=64)


class BiometricDeviceInfo(BaseModel):
    """One enrolled mobile device allowed to sign in with Face ID / Biometrics."""

    id: int
    device_name: str
    platform: BiometricPlatform
    created_at: datetime
    last_used_at: datetime | None


class BiometricDeviceEnrollResponse(BiometricDeviceInfo):
    """Enrolled biometric device plus its one-time ``device_key_id`` identifier."""

    device_key_id: str = Field(
        description=(
            "Opaque 256-bit device identifier stored in platform secure storage alongside the "
            "biometric private key. Returned once at enrollment; only its SHA-256 digest is stored."
        )
    )


class AccountPreferencesRequest(BaseModel):
    """Account-level user preferences persisted across browsers and portals."""

    preferred_language: Language | None = Field(
        default=None,
        description=(
            "Preferred interface, email, and AI response language: "
            "`nb` (Norwegian Bokmål) or `en` (English)."
        ),
    )
    hide_agent_invite_warning: bool | None = Field(
        default=None,
        description=(
            "Whether to skip the external-AI data-training warning when inviting a new AI agent. "
            "Does not suppress the PSD2 bank-data warning on /godkjenning/."
        ),
    )
    hide_psd2_payment_fee_confirm: bool | None = Field(
        default=None,
        description=(
            "Whether to skip the per-payment PSD2 transaction fee confirmation popup after "
            "the company has accepted the PSD2 fee agreement. Never bypasses the fee agreement "
            "gate or BankID approval."
        ),
    )
    mottak_direct_account: bool | None = Field(
        default=None,
        description=(
            "Whether to show a direct NS 4102 ledger account picker instead of the simplified "
            "cash-flow category dropdown when booking incoming documents under Mottatt "
            "(`/innkommende/`) or bank reconciliation (`/bank/`)."
        ),
    )
    favorite_nav_paths: list[str] | None = Field(
        default=None,
        max_length=MAX_FAVORITE_NAV_PATHS,
        description=(
            "Ordered list of allowlisted in-app navigation paths pinned in the user's "
            "Favorites bar across browsers and devices (at most 12). Send `[]` to clear."
        ),
    )

    @field_validator("favorite_nav_paths")
    @classmethod
    def _validate_favorites(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return normalize_favorite_nav_paths(value)


class AccountPreferencesResponse(BaseModel):
    """Saved account-level user preferences."""

    preferred_language: Language
    hide_agent_invite_warning: bool = False
    hide_psd2_payment_fee_confirm: bool = False
    mottak_direct_account: bool = False
    favorite_nav_paths: list[str] = Field(default_factory=list)
