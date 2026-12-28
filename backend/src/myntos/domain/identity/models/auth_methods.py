"""TOTP two-factor authentication, recovery codes, and mobile biometric device models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.identity.models.enums import (
    TOKEN_HASH_LENGTH,
    BiometricPlatform,
    _biometric_platform_type,
)

if TYPE_CHECKING:
    from myntos.domain.identity.models.users import User


class UserTotp(Base):
    """Time-based one-time password (RFC 6238) enrollment for a password account.

    Only password accounts may hold a row here: BankID accounts sign in with
    BankID alone (docs/integrations/bankid.md), and Google/Microsoft-only
    accounts without a password rely on their provider's 2FA. Switching an
    account to BankID or deleting the account removes this row explicitly (not
    only via CASCADE, because a GDPR tombstone keeps the ``app_user`` row).

    ``confirmed_at`` stays NULL until the person proves their authenticator app
    is generating valid codes, so abandoning setup halfway never locks anyone
    out. ``last_used_step`` records the highest 30-second time step accepted so
    a captured 6-digit code cannot be replayed inside its validity window.
    """

    __tablename__ = "user_totp"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_totp_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # Fernet ciphertext under TOTP_ENCRYPTION_KEY. Never stored in plaintext.
    secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    user: Mapped[User] = relationship(back_populates="totp")

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed_at is not None


class UserRecoveryCode(Base):
    """A single-use backup code for a TOTP-protected account.

    Eight codes are issued when TOTP is confirmed (or when regenerated), shown
    once, and stored here only as SHA-256 digests. Redeeming uses a conditional
    ``UPDATE ... WHERE consumed_at IS NULL`` so concurrent requests cannot spend
    the same code twice.
    """

    __tablename__ = "user_recovery_code"
    __table_args__ = (
        UniqueConstraint("user_id", "code_hash", name="uq_user_recovery_code_user_code"),
        Index("ix_user_recovery_code_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    code_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TotpLoginChallenge(Base):
    """Short-lived second-factor login challenge created after a valid password.

    ``POST /api/v1/auth/login`` never issues a session cookie for an account
    with confirmed TOTP. Instead it stores this row and returns an opaque
    256-bit challenge token (stored only as its SHA-256 digest here), valid for
    five minutes and capped at five failed guesses. Completing
    ``POST /api/v1/auth/login/totp`` consumes this row atomically and issues
    the real session.
    """

    __tablename__ = "totp_login_challenge"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_totp_login_challenge_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_totp_login_challenge_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    # SHA-256(f"email-otp:{challenge_token}:{digits}") for default email-code
    # 2FA on verified password accounts; NULL for authenticator-app (TOTP) challenges.
    email_code_hash: Mapped[str | None] = mapped_column(String(TOKEN_HASH_LENGTH), nullable=True)
    # Preserves the caller's ``issue_bearer_token`` choice from step 1.
    issue_bearer_token: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BiometricDevice(Base):
    """An enrolled iOS or Android device allowed to sign in with Face ID / Biometrics.

    After signing in normally (password + TOTP or Google/Microsoft), the mobile
    app generates a NIST P-256 key pair inside platform secure storage gated by
    Face ID / Touch ID / Android BiometricPrompt and registers only the public
    key here. The server returns a random 256-bit ``device_key_id`` once and
    stores only its SHA-256 hash in ``key_id_hash``.

    BankID accounts cannot enroll biometric devices (BankID's merchant terms
    forbid ID-veksling). Revoking a device from ``/konto/`` or inside the app
    stamps ``revoked_at`` and deletes its pending challenges; GDPR account
    erasure deletes the rows outright (even when a user tombstone stays behind).
    """

    __tablename__ = "biometric_device"
    __table_args__ = (
        UniqueConstraint("key_id_hash", name="uq_biometric_device_key_id_hash"),
        Index("ix_biometric_device_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # SHA-256 hex digest of the opaque 256-bit device_key_id handed to the app once.
    key_id_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    # Human-readable label shown on /konto/, e.g. "iPhone 16 Pro" or "Pixel 9".
    device_name: Mapped[str] = mapped_column(String(120))
    platform: Mapped[BiometricPlatform] = mapped_column(_biometric_platform_type())
    # Canonical base64-encoded X.509 SPKI DER NIST P-256 public key.
    public_key_spki: Mapped[str] = mapped_column(Text)
    # SHA-256 hex digest of the canonical SPKI DER bytes.
    public_key_fingerprint: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="biometric_devices")


class BiometricLoginChallenge(Base):
    """Short-lived single-use challenge for hardware-backed biometric sign-in.

    Issued by ``POST /api/v1/auth/biometric/challenge`` for two minutes. The
    mobile app signs ``myntos-biometric-login-v1\\n{device_key_id}\\n{nonce}``
    after Face ID / BiometricPrompt succeeds, and ``POST /api/v1/auth/biometric/
    verify`` consumes this row atomically (``WHERE consumed_at IS NULL``) before
    minting a regular revocable :class:`UserSession`.
    """

    __tablename__ = "biometric_login_challenge"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_biometric_login_challenge_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_biometric_login_challenge_device_id", "device_id"),
        Index("ix_biometric_login_challenge_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("biometric_device.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    nonce: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
