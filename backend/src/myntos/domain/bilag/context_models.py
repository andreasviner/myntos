"""Internal booking context for posted vouchers and sales documents.

Two 1:1 tables: :class:`VoucherContext` (on ``gl_transaction``) and
:class:`SalesDocumentContext` (on ``sales_document``).

Why separate from :class:`~myntos.domain.bilag.models.VoucherExplanation` and
:attr:`~myntos.domain.faktura.models.SalesDocument.note`:

- ``VoucherExplanation`` is statutory disposition documentation under
  bokføringsforskriften § 5-12 and satisfies documentation checks for internal
  entries without receipts. Saving AI Q&A or an internal memo there would
  falsely silence missing-receipt checks on ordinary purchases.
- ``SalesDocument.note`` is printed on the customer's PDF and embedded in EHF
  XML. Internal notes and booking provenance must never reach the customer.
- Splitting human-written notes (``human_note``, ``user_prompt``) from
  AI-written notes (``ki_note``) and explicit user choices/overrides preserves
  clear provenance for downstream analysis and review without circular
  self-confirmation.

Neither table holds an ``app_user`` foreign key: the parent voucher or sales
document already records authorship, so deleting an account triggers no extra
tombstone work, and purging a company cascades cleanly from both ``company``
and the parent record.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.ledger.models import Transaction

JSON_CONTEXT = JSON().with_variant(JSONB(), "postgresql")


class EntryContextSource(enum.StrEnum):
    """How a voucher or sales document draft was created."""

    MANUAL = "manual"
    KI_PREFILL = "ki_prefill"
    KI_CHAT = "ki_chat"
    MOTTAK_AI = "mottak_ai"
    LEVERANDOR_AI = "leverandor_ai"
    FAKTURA_AI = "faktura_ai"
    IMPORT = "import"
    RECURRING = "recurring"


class ChoiceKind(enum.StrEnum):
    """How a user responded to a clarifying prompt during entry creation."""

    OPTION = "option"
    FREE_TEXT = "free_text"
    SKIPPED = "skipped"
    BYPASS = "bypass"


class VoucherContext(Base):
    """Append-only internal context captured when a ledger voucher is posted."""

    __tablename__ = "voucher_context"
    __table_args__ = (Index("ix_voucher_context_company_id", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_voucher_context_company"),
        nullable=False,
    )
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="CASCADE", name="fk_voucher_context_transaction"),
        nullable=False,
        unique=True,
    )
    entry_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default=EntryContextSource.MANUAL.value
    )
    ki_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Concrete model ID and checkpoint revision that actually answered (matches
    # ki_voucher_analysis / ki_document so tier swaps never erase provenance).
    ki_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ki_model_revision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Strictly human-written internal memo («Internt notat»).
    human_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Human-written prompt/explanation text used before KI rewrote the description.
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Strictly KI-written summary and booking-time warnings/notes.
    ki_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Ordered structured choices/answers/skips taken during entry creation.
    choices_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=list
    )
    # Whether the user manually modified any KI-proposed field before saving.
    was_manually_edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited_fields_json: Mapped[list[str]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=list
    )
    # Field-level diff where final value differed from KI's proposal.
    ki_overrides_json: Mapped[dict[str, dict[str, str | None]]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    transaction: Mapped[Transaction] = relationship()


class SalesDocumentContext(Base):
    """Internal context on a sales document (editable on drafts, frozen at issue).

    Never rendered on invoice PDFs or embedded in EHF XML. Once the invoice is
    issued, downstream analysis joins through ``sales_document.transaction_pk``.
    """

    __tablename__ = "sales_document_context"
    __table_args__ = (Index("ix_sales_document_context_company_id", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_sales_doc_ctx_company"),
        nullable=False,
    )
    sales_document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_document.id", ondelete="CASCADE", name="fk_sales_doc_ctx_sales_document"),
        nullable=False,
        unique=True,
    )
    entry_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default=EntryContextSource.MANUAL.value
    )
    ki_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ki_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ki_model_revision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    human_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    ki_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    choices_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=list
    )
    was_manually_edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited_fields_json: Mapped[list[str]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=list
    )
    ki_overrides_json: Mapped[dict[str, dict[str, str | None]]] = mapped_column(
        JSON_CONTEXT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    sales_document: Mapped[SalesDocument] = relationship()
