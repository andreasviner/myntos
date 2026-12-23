"""Database models for purchase and expense approval flows (attestering).

Three strictly company-scoped tables:

- :class:`AttesteringRule` stores prioritized approval rules per company,
  matching by document kind, amount range, supplier party, and dimension value,
  with optional two-person approval (``require_two_approvers``) and optional
  payment blocking (``block_payment_until_approved``).
- :class:`AttesteringRequest` tracks the approval lifecycle of one supplier
  invoice or travel/expense claim inside the same company.
- :class:`AttesteringStep` stores each individual human approval or rejection
  decision with actor, comment, and timestamp for audit traceability.

Every foreign-key and check-constraint name stays well inside PostgreSQL's
63-byte identifier limit under :data:`~myntos.db.base.NAMING_CONVENTION`.
All actor FKs use ``ON DELETE SET NULL``; see ``domain/identity/erasure.py``
and ``docs/gdpr.md`` for which rows trigger a user tombstone vs. detachment.
"""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class RuleDocumentKind(enum.StrEnum):
    """Which document kinds an approval rule applies to."""

    ALLE = "alle"
    LEVERANDORFAKTURA = "leverandorfaktura"
    REISE = "reise"


class DocumentKind(enum.StrEnum):
    """Concrete document kinds supported by an approval request."""

    LEVERANDORFAKTURA = "leverandorfaktura"
    REISE = "reise"


class RequiredApproverRole(enum.StrEnum):
    """Minimum company role required to approve requests matching a rule."""

    OWNER = "owner"
    ADMIN = "admin"
    ACCOUNTANT = "accountant"
    MEMBER = "member"


class RequestStatus(enum.StrEnum):
    """Lifecycle status of an approval request."""

    VENTER = "venter"
    DELVIS_GODKJENT = "delvis_godkjent"
    GODKJENT = "godkjent"
    AVVIST = "avvist"
    TRUKKET = "trukket"


class StepAction(enum.StrEnum):
    """Decision recorded on one approval step."""

    GODKJENT = "godkjent"
    AVVIST = "avvist"


class AttesteringRule(Base):
    """One prioritized approval rule belonging to a single company."""

    __tablename__ = "attestering_rule"
    __table_args__ = (
        CheckConstraint("priority >= 0", name="priority_non_negative"),
        CheckConstraint(
            "document_kind IN ('alle', 'leverandorfaktura', 'reise')",
            name="valid_document_kind",
        ),
        CheckConstraint(
            "required_role IN ('owner', 'admin', 'accountant', 'member')",
            name="valid_required_role",
        ),
        CheckConstraint("min_amount IS NULL OR min_amount >= 0", name="min_amount_non_negative"),
        CheckConstraint("max_amount IS NULL OR max_amount >= 0", name="max_amount_non_negative"),
        CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR max_amount >= min_amount",
            name="max_gte_min_amount",
        ),
        Index("ix_attestering_rule_company_priority", "company_id", "priority", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    document_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default=RuleDocumentKind.ALLE.value
    )
    min_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    max_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL"), nullable=True
    )
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="SET NULL"), nullable=True
    )
    required_role: Mapped[str] = mapped_column(
        String(24), nullable=False, default=RequiredApproverRole.ADMIN.value
    )
    # Operational configuration: detached (SET NULL) on user erasure without
    # triggering a GDPR tombstone (see domain/identity/erasure.py).
    approver_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    require_two_approvers: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    block_payment_until_approved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AttesteringRequest(Base):
    """One approval request for a supplier invoice or travel/expense claim."""

    __tablename__ = "attestering_request"
    __table_args__ = (
        CheckConstraint(
            "document_kind IN ('leverandorfaktura', 'reise')",
            name="valid_doc_kind",
        ),
        CheckConstraint(
            "status IN ('venter', 'delvis_godkjent', 'godkjent', 'avvist', 'trukket')",
            name="valid_status",
        ),
        CheckConstraint("required_approvals IN (1, 2)", name="valid_req_approvals"),
        CheckConstraint(
            "approvals_count >= 0 AND approvals_count <= required_approvals",
            name="valid_approvals_cnt",
        ),
        CheckConstraint("amount >= 0", name="non_negative_amount"),
        Index("ix_attestering_req_company_status", "company_id", "status", "requested_at"),
        Index("ix_attestering_req_company_doc", "company_id", "document_kind", "document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    document_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    document_id: Mapped[int] = mapped_column(Integer, nullable=False)
    matched_rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("attestering_rule.id", ondelete="SET NULL"), nullable=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # Normalized creditor bank account (Norwegian 11-digit or IBAN) snapshotted when
    # a supplier-invoice approval request is created so payment execution rejects
    # account substitution after approval. NULL for non-invoice requests or legacy rows.
    approved_bank_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=RequestStatus.VENTER.value
    )
    required_approvals: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    approvals_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Audit trail: triggers a GDPR tombstone so financial approval history stays answerable.
    requested_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    matched_rule: Mapped[AttesteringRule | None] = relationship()
    steps: Mapped[list[AttesteringStep]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="AttesteringStep.step_no",
    )


class AttesteringStep(Base):
    """One human approval or rejection step recorded on an approval request."""

    __tablename__ = "attestering_step"
    __table_args__ = (
        UniqueConstraint("request_id", "step_no", name="uq_attestering_step_req_no"),
        CheckConstraint("step_no IN (1, 2)", name="valid_step_no"),
        CheckConstraint("action IN ('godkjent', 'avvist')", name="valid_action"),
        Index("ix_attestering_step_request", "request_id", "step_no"),
        Index("ix_attestering_step_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[int] = mapped_column(
        ForeignKey("attestering_request.id", ondelete="CASCADE"), nullable=False
    )
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    # Audit trail: triggers a GDPR tombstone so who approved or rejected stays answerable.
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    acted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    request: Mapped[AttesteringRequest] = relationship(back_populates="steps")
