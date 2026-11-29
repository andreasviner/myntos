"""Outbound webhook endpoint and delivery history models.

Both tables are strictly scoped to ``company_id`` with ``ON DELETE CASCADE``.
Signing secrets are stored only as Fernet ciphertext in ``secret_encrypted``
plus a short non-secret ``secret_prefix`` (first 10 characters) for operator
identification. Delivery records carry strictly non-PII event metadata in
``payload_json`` (event id, event type, company id, timestamp, resource type
and id) so no accounting prose or personal data is duplicated in delivery logs
or sent over the wire.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import Company

_JSON_LIST = JSON().with_variant(JSONB(), "postgresql")


class WebhookEndpoint(Base):
    """One company-owned HTTPS webhook receiver."""

    __tablename__ = "webhook_endpoint"
    __table_args__ = (Index("ix_webhook_endpoint_company_active", "company_id", "active"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(500))
    # Closed-set list of subscribed event names (e.g. ["faktura.utstedt"]).
    events: Mapped[list[str]] = mapped_column(_JSON_LIST, default=list)
    # Fernet-encrypted ``whsec_...`` HMAC-SHA256 signing secret.
    secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    # First 10 characters of the raw signing secret for display identification.
    secret_prefix: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    company: Mapped[Company] = relationship()


class WebhookDelivery(Base):
    """One recorded outbound webhook delivery attempt or queued event."""

    __tablename__ = "webhook_delivery"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'delivered', 'failed')", name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index("ix_webhook_delivery_endpoint_created", "endpoint_id", "created_at"),
        Index("ix_webhook_delivery_company_created", "company_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("webhook_endpoint.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(64))
    event_id: Mapped[str] = mapped_column(String(36))
    # Exact canonical JSON payload signed with HMAC-SHA256 (non-PII metadata only).
    payload_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    http_status: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    endpoint: Mapped[WebhookEndpoint] = relationship()
