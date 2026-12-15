"""The document archive: files a company keeps beside its books.

A loan agreement, a signed contract, a lease, a shareholder resolution, an
insurance policy. Papers that document something the books refer to, but that
are not themselves the bilag of an entry. The first request came from a person
registering a shareholder loan (aksjonærlån) who had nowhere to put the loan
agreement.

Two decisions set this apart from the bilag archive (:mod:`myntos.domain.bilag`):

**A document here can be deleted.** The bilag archive is append-only because
bokføringsloven § 13 makes primary documentation of an entry the company's to
keep for five years, and a delete button is how that quietly stops being true.
What lands here is the company's own filing cabinet. Some of it may also be
material § 13 asks the company to keep (an agreement, for three and a half
years), but keeping it is the company's decision about its own papers, not a
record of an entry Myntos posted. A document that does document an entry
belongs on the voucher, where it cannot be removed. So the person who uploaded
the wrong file can take it away again, and the page says plainly that deleting
is final.

**A document outlives what it is filed under.** It may name a customer or
supplier, a loan and a contract, each optional and each ``ON DELETE SET
NULL``. Deleting the loan leaves the agreement in the archive, unfiled, rather
than taking it along unseen: a cascade would delete the row and leave the
stored file behind with nothing naming it.

The file lives in :mod:`myntos.storage` exactly as a bilag does (R2 in the EU,
or local disk in development) under a generated key, with its SHA-256 beside
it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base

#: The same ceiling as a bilag. A scanned agreement of forty pages fits with room
#: to spare; anything larger is almost always a scan at a resolution nobody
#: needs, and the archive is not a backup service.
MAX_DOCUMENT_BYTES = 25 * 1024 * 1024

TITLE_MAX_LENGTH = 200


class CompanyDocument(Base):
    """One file in a company's document archive."""

    __tablename__ = "company_document"
    __table_args__ = (
        CheckConstraint("byte_size > 0", name="byte_size_pos"),
        Index("ix_co_doc_company_uploaded", "company_id", "uploaded_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_co_doc_company"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH), nullable=False)

    # What the document is filed under. Each optional, each looked up with the
    # company before it is stored (service._check_links), and each SET NULL so
    # deleting the thing does not delete the paper (module docstring).
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_co_doc_party"),
        nullable=True,
        index=True,
    )
    loan_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_loan.id", ondelete="SET NULL", name="fk_co_doc_loan"),
        nullable=True,
        index=True,
    )
    contract_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_contract.id", ondelete="SET NULL", name="fk_co_doc_contract"),
        nullable=True,
        index=True,
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)

    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    # SET NULL, and detached on erasure without a tombstone (docs/gdpr.md): who
    # filed a paper is not a record the books must keep, unlike who posted an
    # entry.
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_co_doc_uploaded_by"),
        nullable=True,
    )
