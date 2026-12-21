"""Company-scoped third-party commerce connections and canonical synced events.

Every row belongs strictly to one ``company_id`` with ``ON DELETE CASCADE`` so
company deletion and tenancy boundaries remain airtight. Provider API keys,
OAuth tokens, and webhook signing secrets are encrypted transparently at rest
with AES-256-GCM column-bound AAD via :class:`~myntos.core.field_crypto.EncryptedText`.

Deduplication is guaranteed by ``uq_commerce_event_dedupe`` on
``(company_id, connection_id, external_event_id)`` so repeated polling windows
and retried provider webhooks never double-stage or double-book revenue.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.core.field_crypto import EncryptedText
from myntos.db.base import Base
from myntos.domain.ledger.models import Company

_JSON_DICT = JSON().with_variant(JSONB(), "postgresql")
_JSON_LIST = JSON().with_variant(JSONB(), "postgresql")


class CommerceConnection(Base):
    """One configured webshop, payment-provider, or POS integration for a company."""

    __tablename__ = "commerce_connection"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'paused', 'error', 'pending_oauth')",
            name="status_valid",
        ),
        CheckConstraint(
            "auth_mode IN ('api_key', 'oauth2', 'webhook')",
            name="auth_mode_valid",
        ),
        CheckConstraint(
            "sync_interval_minutes >= 0",
            name="sync_interval_nonneg",
        ),
        Index("ix_commerce_connection_company_provider", "company_id", "provider"),
        Index("ix_commerce_connection_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    # Opaque URL-safe identifier used in ``POST /api/v1/webhooks/koblinger/{public_id}``.
    public_id: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(40))
    display_name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(24), default="active")
    auth_mode: Mapped[str] = mapped_column(String(24), default="api_key")
    # AES-256-GCM encrypted JSON mapping of provider secrets/tokens (never returned via API).
    credentials_encrypted: Mapped[str | None] = mapped_column(
        EncryptedText(aad="commerce_connection.credentials_encrypted"), nullable=True
    )
    # AES-256-GCM encrypted inbound webhook signing secret (shown once at creation/rotation).
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(
        EncryptedText(aad="commerce_connection.webhook_secret_encrypted"), nullable=True
    )
    webhook_secret_prefix: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Non-secret configuration: store URL/domain, sync mode, default accounts & VAT code.
    config_json: Mapped[dict[str, Any]] = mapped_column(_JSON_DICT, default=dict)
    # Opt-in automatic booking of clean, unambiguous, balanced events (off by default).
    auto_post: Mapped[bool] = mapped_column(Boolean, default=False)
    # Polling cadence in minutes (0 = manual/webhook only; >= 60 aligned to UTC boundaries).
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=360)
    sync_cursor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    company: Mapped[Company] = relationship()
    events: Mapped[list[CommerceEvent]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )


class CommerceEvent(Base):
    """One canonical translated settlement or daily-sales batch awaiting or linked to booking."""

    __tablename__ = "commerce_event"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "connection_id",
            "external_event_id",
            name="uq_commerce_event_dedupe",
        ),
        CheckConstraint(
            "event_kind IN ('settlement', 'daily_sales')",
            name="kind_valid",
        ),
        CheckConstraint(
            "status IN ('pending', 'needs_review', 'booked', 'ignored', 'error')",
            name="status_valid",
        ),
        Index("ix_commerce_event_company_status_date", "company_id", "status", "event_date"),
        Index("ix_commerce_event_connection_date", "connection_id", "event_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("commerce_connection.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(40))
    external_event_id: Mapped[str] = mapped_column(String(160))
    event_kind: Mapped[str] = mapped_column(String(24))
    event_date: Mapped[date] = mapped_column(Date)
    reference: Mapped[str] = mapped_column(String(64), default="")
    description: Mapped[str] = mapped_column(String(255), default="")
    currency: Mapped[str] = mapped_column(String(8), default="NOK")
    gross_sales: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    refunds: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    fees: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    net_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"))
    transaction_count: Mapped[int] = mapped_column(Integer, default=0)
    # Serialized CanonicalCommerceEvent lines + non-PII metadata (Decimal values as strings).
    canonical_payload: Mapped[dict[str, Any]] = mapped_column(_JSON_DICT, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    warnings_json: Mapped[list[str]] = mapped_column(_JSON_LIST, default=list)
    booked_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL"), nullable=True
    )
    booked_voucher_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    booked_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    auto_booked: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    connection: Mapped[CommerceConnection] = relationship(back_populates="events")
    company: Mapped[Company] = relationship()


class CommerceOAuthAttempt(Base):
    """Single-use, browser-bound OAuth 2.0 authorization state for third-party connectors.

    Stored server-side as a SHA-256 digest (``state_hash``) and paired with the
    host-only ``myntos_flow_*`` cookie so a leaked or replayed callback URL can
    never attach an attacker-controlled store/account to another user's company.
    Expired rows are pruned daily by :mod:`myntos.domain.identity.pruning`.
    """

    __tablename__ = "commerce_oauth_attempt"
    __table_args__ = (
        UniqueConstraint("state_hash", name="uq_commerce_oauth_attempt_state_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_commerce_oauth_attempt_expires_at", "expires_at"),
        Index("ix_commerce_oauth_attempt_company_user", "company_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(40))
    state_hash: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(_JSON_DICT, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
