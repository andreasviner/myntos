"""SQLAlchemy models for WebAuthn passkeys (FIDO2) and per-company 2FA policy.

- :class:`PasskeyCredential`: hardware-backed or synced passkey public keys
  registered to a :class:`~myntos.domain.identity.models.User`.
- :class:`PasskeyChallenge`: single-use 5-minute WebAuthn challenges for
  registration and passwordless sign-in.
- :class:`CompanySecurityPolicy`: per-company mandatory 2FA settings enforcing
  TOTP or passkeys for all members or privileged roles (``revisor``, ``admin``,
  ``owner``).

All constraint and index names obey PostgreSQL's 63-byte limit with unprefixed
``CheckConstraint`` names (``db/base.py`` adds ``ck_<table>_`` automatically).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class PasskeyCredential(Base):
    """Registered WebAuthn FIDO2 passkey public key for one Myntos user."""

    __tablename__ = "passkey_credential"
    __table_args__ = (
        UniqueConstraint("credential_id", name="uq_passkey_cred_credential_id"),
        CheckConstraint("algorithm IN (-7, -257)", name="alg"),
        CheckConstraint("sign_count >= 0", name="sign_count"),
        Index("ix_passkey_cred_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE", name="fk_passkey_cred_user"),
        nullable=False,
    )
    # Canonical base64url (unpadded) credential ID from WebAuthn authenticatorData.
    credential_id: Mapped[str] = mapped_column(String(512), nullable=False)
    # X.509 SubjectPublicKeyInfo PEM decoded from COSE_Key (ES256 or RS256).
    public_key_pem: Mapped[str] = mapped_column(Text, nullable=False)
    # COSE algorithm identifier: -7 (ES256 / P-256) or -257 (RS256).
    algorithm: Mapped[int] = mapped_column(Integer, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    device_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Comma-separated WebAuthn transports (e.g. "internal,hybrid").
    transports: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PasskeyChallenge(Base):
    """Short-lived single-use WebAuthn registration or login challenge."""

    __tablename__ = "passkey_challenge"
    __table_args__ = (
        UniqueConstraint("challenge", name="uq_passkey_chal_challenge"),
        CheckConstraint("purpose IN ('register', 'login')", name="purpose"),
        CheckConstraint("expires_at > created_at", name="exp_after_crt"),
        Index("ix_passkey_chal_user_exp", "user_id", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE", name="fk_passkey_chal_user"),
        nullable=True,
    )
    challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    rp_id: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CompanySecurityPolicy(Base):
    """Per-company mandatory 2FA policy (TOTP or passkey enforcement)."""

    __tablename__ = "company_security_policy"
    __table_args__ = (UniqueConstraint("company_id", name="uq_company_sec_policy_company"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_sec_policy_company"),
        nullable=False,
    )
    require_2fa_all: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Enforces TOTP or passkey for revisor, admin, and owner roles.
    require_2fa_accountants: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_sec_policy_updater"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
