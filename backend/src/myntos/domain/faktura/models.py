"""Salgsdokument: the invoice as bokføringsforskriften § 5-1 defines it.

Three tables: the document, its lines, and the number series that feeds it.

Four decisions shape the schema, and each of them is expensive to reverse:

1. **The counterparty is snapshotted onto the document.** ``buyer_name`` and the
   seller columns are copies taken at issue, not joins through :class:`Party` and
   :class:`~myntos.domain.ledger.models.Company`. Both of those are editable
   (:func:`~myntos.domain.ledger.parties.update_party` exists precisely so a
   customer who moves can be corrected), and an issued invoice must keep saying
   what it said when the customer received it. This is the same reasoning that
   snapshots ``tax_rate`` onto a posted ledger line.

2. **Totals are derived, never stored.** Line amounts are stored because rounding
   makes them a decision rather than a recomputation; the document totals are
   plain sums over frozen lines and would only be a second source of truth. See
   :mod:`myntos.domain.faktura.totals`.

3. **The number is assigned at issue, from a counter, and only once.** § 5-1-3
   requires salgsdokumentasjon to be pre-numbered or machine-numbered in a way
   that can be checked for completeness. A draft therefore has no number at all:
   numbering drafts is how a series acquires gaps, and a gap is exactly what an
   auditor reads as a deleted invoice.

4. **The XML that was sent is kept.** ``ehf_xml`` holds the e-invoice as it was
   generated at issue. Regenerating it later from the row would produce today's
   answer to a question that was settled then, and from 2027 the XML *is* the
   sales document for a business customer, not a rendering of it.
"""

from __future__ import annotations

import enum
import json
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, RATE, Company, Party, Transaction

if TYPE_CHECKING:
    from myntos.domain.timer.models import Project


def _parse_dimension_id_list(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    seen: set[int] = set()
    result: list[int] = []
    for item in parsed:
        if isinstance(item, int) and not isinstance(item, bool) and item > 0 and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _serialize_dimension_id_list(ids: Sequence[int] | None) -> str | None:
    if not ids:
        return None
    seen: set[int] = set()
    ordered: list[int] = []
    for item in ids:
        if isinstance(item, bool):
            continue
        val = int(item)
        if val > 0 and val not in seen:
            seen.add(val)
            ordered.append(val)
    return json.dumps(ordered) if ordered else None


# Unit prices carry more precision than øre: an hourly rate of 1 234.5625 is a
# legitimate thing to invoice. The *line amount* it produces is still rounded to
# øre; this is the input to that rounding, not a second currency scale.
PRICE = Numeric(38, 4)

# Quantities are fractional (7.5 hours, 0.25 tonnes) and are not money.
QUANTITY = Numeric(24, 6)

# Exchange rates carry 8 decimal places so currencies quoted per 100 units by
# Norges Bank (such as JPY and ISK) keep full published precision.
EXCHANGE_RATE = Numeric(18, 8)

# UN/ECE Recommendation 20, which EN 16931 requires for the unit of measure.
# "EA" (each) is the honest default for "one of something".
DEFAULT_UNIT_CODE = "EA"

# Payment terms default. Not a legal figure -- § 5-1-1 nr. 5 only requires that a
# forfallsdato be stated, not what it is -- but a default has to be something, and
# 14 days is the ordinary Norwegian business term.
DEFAULT_PAYMENT_TERM_DAYS = 14

# Supported invoice PDF/document languages. Norwegian § 5-1 legal markings
# (orgnr MVA, Foretaksregisteret, reverse-charge wording) stay intact in all.
SUPPORTED_LANGUAGES: frozenset[str] = frozenset({"nb", "en"})
DEFAULT_LANGUAGE = "nb"


class PdfStyle(enum.StrEnum):
    """Visual layout preset for rendered invoice and credit note PDFs.

    Every preset preserves all bokføringsforskriften § 5-1 disclosures verbatim:
    ``standard`` is the classic monochrome Myntos layout, ``moderne`` adds a
    Nordic green accent header and structured payment card, ``klassisk`` uses
    Times serif typography with traditional double ledger rules,
    ``minimalistisk`` uses airy spacing and muted labels, and ``kontrast`` uses
    a deep navy table header bar with tinted zebra rows and a bold total bar.
    """

    STANDARD = "standard"
    MODERNE = "moderne"
    KLASSISK = "klassisk"
    MINIMALISTISK = "minimalistisk"
    KONTRAST = "kontrast"


DEFAULT_PDF_STYLE = PdfStyle.STANDARD.value
SUPPORTED_PDF_STYLES: frozenset[str] = frozenset(style.value for style in PdfStyle)

# Upper bound for free-text invoice notes (supports multi-line monthly work logs
# and specifications that automatically flow onto page 2+ of the PDF when needed).
MAX_INVOICE_NOTE_LENGTH = 20_000

# ISO 4217 currencies accepted on sales documents: NOK plus the currencies
# published by Norges Bank and major international billing currencies.
SUPPORTED_CURRENCIES: frozenset[str] = frozenset(
    {
        "NOK",
        "EUR",
        "USD",
        "GBP",
        "SEK",
        "DKK",
        "CHF",
        "CAD",
        "AUD",
        "JPY",
        "PLN",
        "ISK",
        "CZK",
        "HUF",
        "NZD",
        "SGD",
        "HKD",
        "CNY",
        "INR",
        "KRW",
        "MXN",
        "BRL",
        "ZAR",
        "TRY",
        "RON",
        "BGN",
        "THB",
        "MYR",
        "IDR",
        "PHP",
        "TWD",
        "ILS",
        "AED",
        "SAR",
    }
)


class DocumentType(enum.StrEnum):
    """Faktura or the kreditnota that reverses one.

    Both live in one table and one number series. § 5-2-7 makes a kreditnota the
    mirror of an invoice rather than a different kind of object, and a shared
    series is what makes completeness provable by counting.
    """

    FAKTURA = "faktura"
    KREDITNOTA = "kreditnota"

    @property
    def ubl_type_code(self) -> str:
        """UNCL 1001 document type code, as EN 16931 requires it."""
        return "380" if self is DocumentType.FAKTURA else "381"


class InvoiceStatus(enum.StrEnum):
    """Whether the document has left the building."""

    UTKAST = "utkast"
    UTSTEDT = "utstedt"


class SalesDocument(Base):
    """One faktura or kreditnota."""

    __tablename__ = "sales_document"
    __table_args__ = (
        # Per company, not globally: two organizations' books are unrelated, and
        # the series has to be complete within one set of books.
        UniqueConstraint("company_id", "document_number", name="uq_sales_document_company_id"),
        # A number belongs to an issued document and to nothing else. Stated as a
        # constraint because the alternative (trusting every code path that
        # writes a status) is how a numbered draft eventually appears.
        CheckConstraint(
            "(status = 'utkast' AND document_number IS NULL AND issued_at IS NULL) "
            "OR (status = 'utstedt' AND document_number IS NOT NULL AND issued_at IS NOT NULL)",
            name="number_iff_issued",
        ),
        # There is deliberately no constraint tying due_date to issue_date. A
        # forfallsdato in the past is unusual but lawful: an invoice issued late
        # for a March delivery, with terms counted from the delivery, is exactly
        # the case § 5-2-2 already treats as a missed deadline rather than an
        # impossibility. A constraint here would turn that warning into a crash
        # and leave the sale undocumented, which is the worse breach.
        # myntos.domain.faktura.compliance warns about it instead.
        # Multiple partial credit notes may reference the same invoice, bounded
        # in the domain service so cumulative credited gross never exceeds the
        # original invoice's payable total. Indexed non-uniquely for fast lookup.
        Index("ix_sales_document_credits", "credits_document_pk"),
        Index("ix_sales_document_supplements", "supplements_document_pk"),
        Index("ix_sales_document_project_id", "project_id"),
        CheckConstraint(
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
            name="document_discount_rate_range",
        ),
        CheckConstraint(
            "document_discount_amount >= 0",
            name="document_discount_amount_non_negative",
        ),
        CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
        CheckConstraint(
            "exchange_rate IS NULL OR exchange_rate > 0",
            name="exchange_rate_positive",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    document_type: Mapped[DocumentType] = mapped_column(
        Enum(
            DocumentType,
            name="sales_document_type",
            values_callable=lambda e: [m.value for m in e],
        )
    )
    status: Mapped[InvoiceStatus] = mapped_column(
        Enum(
            InvoiceStatus,
            name="sales_document_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        default=InvoiceStatus.UTKAST,
    )
    # § 5-1-1 nr. 1. NULL until issued; see the check constraint above.
    document_number: Mapped[str | None] = mapped_column(String(32))

    # --- Who ------------------------------------------------------------------
    # The customer this was written for. Kept as a foreign key *as well as* the
    # snapshot below, so the invoice still shows up under the right customer when
    # they change their name; the snapshot is what the document says, the key is
    # who it belongs to.
    party_id: Mapped[int | None] = mapped_column(ForeignKey("party.id", ondelete="RESTRICT"))

    # § 5-1-2 first paragraph: the buyer, by name and address or orgnr.
    buyer_name: Mapped[str] = mapped_column(String(255))
    buyer_orgnr: Mapped[str | None] = mapped_column(String(9))
    buyer_address_line: Mapped[str | None] = mapped_column(String(255))
    buyer_postal_code: Mapped[str | None] = mapped_column(String(16))
    buyer_city: Mapped[str | None] = mapped_column(String(128))
    buyer_country: Mapped[str] = mapped_column(String(2), default="NO")
    # True when the buyer is bokføringspliktig. This is what decides whether the
    # e-invoice requirement in bokføringsloven applies to this document at all;
    # a sale to a consumer is outside it. Asked rather than inferred: an orgnr is
    # evidence of a business, but its absence is not evidence of a consumer.
    buyer_is_business: Mapped[bool] = mapped_column(Boolean, default=True)

    # § 5-1-2 second paragraph: the seller. Snapshotted for the same reason.
    # ``seller_orgnr`` is NULL for a private individual invoicing without an
    # organisasjonsnummer (``seller_organisation_form == "PRIVAT"``).
    seller_name: Mapped[str] = mapped_column(String(255))
    seller_orgnr: Mapped[str | None] = mapped_column(String(9), nullable=True)
    seller_address_line: Mapped[str | None] = mapped_column(String(255))
    seller_postal_code: Mapped[str | None] = mapped_column(String(16))
    seller_city: Mapped[str | None] = mapped_column(String(128))
    seller_country: Mapped[str] = mapped_column(String(2), default="NO")
    # Decides the "MVA" suffix after the orgnr (§ 5-1-2 second paragraph) and
    # whether output VAT may be charged at all.
    seller_vat_registered: Mapped[bool] = mapped_column(Boolean, default=False)
    # Decides the "Foretaksregisteret" marking, which aksjeselskap and NUF must
    # carry (§ 5-1-2 second paragraph, third sentence).
    seller_in_foretaksregisteret: Mapped[bool] = mapped_column(Boolean, default=False)
    # Snapshotted alongside the flag above so the marking can be *checked* rather
    # than trusted: an AS whose flag was never set would otherwise issue a
    # document silently missing a mandatory word. See
    # myntos.domain.faktura.compliance.FORETAKSREGISTERET_FORMS.
    seller_organisation_form: Mapped[str | None] = mapped_column(String(16))
    # What the document *says* the account is: eleven digits, copied from the
    # company at issue and never read back through the key below. A closed
    # account, or one corrected after the fact, must not change what an issued
    # invoice claimed; that is the same rule the seller's name and address
    # follow.
    seller_bank_account: Mapped[str | None] = mapped_column(String(34))
    # Snapshotted IBAN and BIC/SWIFT from the selected bank account at issue,
    # kept beside seller_bank_account so international EHF/PDF rendering stays
    # immutable even if the company edits or deletes its bank account later.
    seller_iban: Mapped[str | None] = mapped_column(String(34))
    seller_bic: Mapped[str | None] = mapped_column(String(11))
    # Which of the company's accounts this document is paid into: the *choice*,
    # as opposed to the snapshot above. NULL means "whichever is primary", which
    # is what a draft nobody picked for follows, and what an invoice issued
    # before the company had a second account will always have said.
    #
    # SET NULL and not RESTRICT: closing a bank account is an ordinary thing to
    # do, and it must not be blocked by a draft from March. The draft falls back
    # to the primary the next time it is saved; the issued document beside it
    # keeps its snapshot and notices nothing.
    bank_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="SET NULL")
    )

    # --- When and what for ------------------------------------------------------
    # § 5-1-1 nr. 1. NULL until issued, then the dokumentasjonsdato.
    issue_date: Mapped[date | None] = mapped_column(Date)
    # § 5-1-1 nr. 4: leveringstidspunkt and leveringssted.
    delivery_date: Mapped[date | None] = mapped_column(Date)
    delivery_place: Mapped[str | None] = mapped_column(String(255))
    # § 5-1-1 nr. 5: forfallsdato.
    due_date: Mapped[date | None] = mapped_column(Date)

    currency_code: Mapped[str] = mapped_column(String(3), default="NOK")
    # NOK per 1 unit of currency_code, locked at issue for bokføringsforskriften
    # § 5-1-1 nr. 6 NOK VAT restatement and GL posting. Left NULL on a foreign
    # draft until the user supplies a rate or issue() fetches Norges Bank midkurs.
    exchange_rate: Mapped[Decimal | None] = mapped_column(EXCHANGE_RATE)
    # Date the exchange rate was quoted (e.g. Norges Bank business day on or
    # before issue_date). NULL for NOK documents or user-supplied rates without date.
    exchange_rate_date: Mapped[date | None] = mapped_column(Date)
    # KID, when the seller uses one. Carried into the e-invoice as PaymentID so
    # the payment reconciles automatically at the other end.
    #
    # NULL on a draft even when one is coming: a KID carries the invoice number
    # (myntos.domain.faktura.kid), and a draft has none. Issue fills it in.
    payment_reference: Mapped[str | None] = mapped_column(String(32))
    # Whether issue should assign a KID itself. Defaults to false on the model
    # and resolves from the chosen seller bank account's ``ocr_enabled`` flag
    # when omitted on draft creation: Norwegian banks reject KID payments to
    # accounts without an active Nets OCR agreement.
    payment_reference_auto: Mapped[bool] = mapped_column(Boolean, default=False)
    # "Deres referanse" (EN 16931 BT-10). Norwegian public-sector buyers reject an
    # EHF invoice without it, which is the main reason it is a column and not a
    # line in the free-text note.
    buyer_reference: Mapped[str | None] = mapped_column(String(128))
    # The *buyer's* purchase order number (BT-13, «Bestillingsnummer»), and
    # nothing else. A buyer whose accounts payable matches invoices to orders
    # reads it as one of their own POs, so our quote number or project code in
    # here is an invoice that matches nothing and comes back. Those have their
    # own columns below.
    order_reference: Mapped[str | None] = mapped_column(String(128))
    # Our own quote or order number (BT-14, ``SalesOrderID``), set when the
    # invoice was made from a tilbud or ordrebekreftelse.
    sales_order_reference: Mapped[str | None] = mapped_column(String(128))
    # The project the invoice is for (BT-11, ``ProjectReference``), set when it
    # was made from hours on a project or linked explicitly to a project.
    # Invoice only: UBL's CreditNote has no such element, so a credit note
    # carries it on the PDF and not in the EHF.
    project_reference: Mapped[str | None] = mapped_column(String(128))
    # Optional direct link to a company Project (``time_project.id``) so sales
    # invoices and credit notes roll cleanly into project profitability and
    # stamp the project's SAF-T ``PROSJEKT`` dimension onto 3xxx revenue lines.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="SET NULL", name="fk_sales_document_project_id"),
        nullable=True,
    )
    # Optional JSON list of ``dimension_value.id`` integers allocated onto the
    # posted revenue lines when issued (supporting AVDELING, PROSJEKT, DRIFTSGR, etc.).
    dimension_value_ids_json: Mapped[str | None] = mapped_column(
        "dimension_value_ids", Text, nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text)

    # § 5-1-1 nr. 7. Document-level rather than per line: the marking applies to
    # the supply, and a document that mixed reverse-charged and ordinary lines
    # could not carry the prescribed marking unambiguously.
    reverse_charge: Mapped[bool] = mapped_column(Boolean, default=False)

    # Optional document-level discount (mutually exclusive: percentage fraction
    # 0..1 applied uniformly across VAT buckets, or fixed net NOK amount ex VAT
    # allocated proportionally across VAT buckets).
    document_discount_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("0.000000"))
    document_discount_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    # Presentation language for PDF rendering ("nb" Bokmal or "en" English).
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_LANGUAGE)
    # Visual style preset snapshotted on the document so previously issued PDFs
    # keep the look they were issued with even if the company default changes.
    pdf_style: Mapped[str] = mapped_column(String(32), default=DEFAULT_PDF_STYLE)

    # --- Links out --------------------------------------------------------------
    # The posted voucher. Set at issue: an invoice is revenue and a receivable at
    # the moment it is issued, not when it is paid.
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT")
    )
    # Set on a kreditnota, naming the faktura it reverses (§ 5-2-7).
    credits_document_pk: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="RESTRICT")
    )
    # Set on a replacement/supplemental VAT invoice issued via etterfakturering
    # after MVA registration, pointing back to the original 0 % invoice it
    # replaces so the MVA registration checklist knows the sale is handled.
    supplements_document_pk: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL")
    )
    # The e-invoice exactly as it was generated at issue. Deferred so listing
    # invoices does not pull multi-megabyte base64-embedded attachment payloads
    # out of PostgreSQL; callers that serve or transmit the XML pass
    # ``undefer(SalesDocument.ehf_xml)``.
    ehf_xml: Mapped[str | None] = mapped_column(Text, deferred=True)
    # Computed in SQL (``ehf_xml IS NOT NULL``) so listings know whether an EHF
    # exists without loading the XML body.
    _ehf_xml_present: Mapped[bool] = column_property(ehf_xml.is_not(None))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    company: Mapped[Company] = relationship()
    party: Mapped[Party | None] = relationship()
    project: Mapped[Project | None] = relationship()
    transaction: Mapped[Transaction | None] = relationship()
    lines: Mapped[list[SalesDocumentLine]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="SalesDocumentLine.line_no",
    )

    def get_dimension_value_ids(self) -> list[int]:
        return _parse_dimension_id_list(self.dimension_value_ids_json)

    def set_dimension_value_ids(self, ids: Sequence[int] | None) -> None:
        self.dimension_value_ids_json = _serialize_dimension_id_list(ids)

    @property
    def is_issued(self) -> bool:
        return self.status is InvoiceStatus.UTSTEDT

    @property
    def is_credit_note(self) -> bool:
        return self.document_type is DocumentType.KREDITNOTA

    @property
    def seller_is_private(self) -> bool:
        """True when the seller is a private individual without an orgnr."""
        return (
            not self.seller_orgnr
            and (self.seller_organisation_form or "").strip().upper() == "PRIVAT"
        )

    @property
    def has_ehf(self) -> bool:
        """Whether this document has a frozen EHF XML without triggering a lazy load."""
        if "ehf_xml" in self.__dict__:
            return self.__dict__["ehf_xml"] is not None
        if "_ehf_xml_present" in self.__dict__:
            return bool(self.__dict__["_ehf_xml_present"])
        return False


class SalesDocumentLine(Base):
    """One line: § 5-1-1 nr. 3, the art og omfang of what was sold.

    ``net_amount`` and ``vat_amount`` are stored rather than derived from
    quantity and price. Rounding to øre is a decision, and the number the
    customer was shown is the one that has to be reproducible years later; a
    recomputation would be free to reach a different one if the rounding rule
    ever changed.
    """

    __tablename__ = "sales_document_line"
    __table_args__ = (
        UniqueConstraint("document_pk", "line_no", name="uq_sales_document_line_document_pk"),
        CheckConstraint("net_amount >= 0 AND vat_amount >= 0", name="amounts_are_non_negative"),
        CheckConstraint("quantity <> 0", name="quantity_is_not_zero"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_pk: Mapped[int] = mapped_column(ForeignKey("sales_document.id", ondelete="CASCADE"))
    line_no: Mapped[int] = mapped_column(Integer)

    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, default=Decimal("1"))
    unit_code: Mapped[str] = mapped_column(String(8), default=DEFAULT_UNIT_CODE)
    unit_price: Mapped[Decimal] = mapped_column(PRICE)
    # A fraction, like every other rate in this system: 0.250000 is 25 %.
    discount_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("0.000000"))

    # Snapshotted from the company's tax table at the moment the line was
    # written, for the same reason a posted ledger line snapshots its rate.
    tax_code: Mapped[str] = mapped_column(String(32))
    tax_rate: Mapped[Decimal] = mapped_column(RATE)
    # Which 3xxx account the revenue lands on, and through it which
    # næringsspesifikasjon post. Stored as the number so the line can be posted
    # without a second lookup and still reads correctly in an export.
    income_account_number: Mapped[str] = mapped_column(String(32))

    net_amount: Mapped[Decimal] = mapped_column(MONEY)
    vat_amount: Mapped[Decimal] = mapped_column(MONEY)

    document: Mapped[SalesDocument] = relationship(back_populates="lines")

    @property
    def gross_amount(self) -> Decimal:
        return self.net_amount + self.vat_amount


class DocumentNumberFormat(enum.StrEnum):
    """How a company's salgsdokument numbers are formatted (bokføringsforskriften § 5-1-3).

    - ``YEAR_SEQUENCE`` (default for new companies): ``YYYY-XXXX`` (e.g.
      ``2026-0001``, ``2026-0002``, resetting to ``2027-0001`` each calendar
      year). Compliant with § 5-1-3 because the four-digit year prefix makes
      every number globally unique across financial years while a per-year
      counter (:class:`DocumentYearSeries`) keeps each year's series unbroken
      and machine-assigned.
    - ``SEQUENTIAL``: continuous plain integers (``1``, ``2``, ``3``, … or a
      continued series such as ``1051``, ``1052``, …) that never reset at year
      end. Existing companies with a series row before ``YEAR_SEQUENCE`` was
      introduced stay on ``SEQUENTIAL`` unless they explicitly switch.
    """

    YEAR_SEQUENCE = "year_sequence"
    SEQUENTIAL = "sequential"


DEFAULT_DOCUMENT_NUMBER_FORMAT = DocumentNumberFormat.YEAR_SEQUENCE
MIN_YEAR_DIGITS = 2
MAX_YEAR_DIGITS = 6
DEFAULT_YEAR_DIGITS = 4
MIN_SEQUENTIAL_DIGITS = 1
MAX_SEQUENTIAL_DIGITS = 6
DEFAULT_SEQUENTIAL_DIGITS = 1
VALID_YEAR_SEPARATORS: frozenset[str] = frozenset({"-", ""})
DEFAULT_YEAR_SEPARATOR = "-"
DEFAULT_DOCUMENT_PREFIX = ""


class DocumentSeries(Base):
    """A company's salgsdokument numbering settings and continuous counter.

    A counter row rather than ``MAX(document_number) + 1``: the maximum is taken
    over a column that is NULL for every draft and is a string, and it would
    happily reissue a number after the highest-numbered document was somehow
    removed. A counter only ever moves forward.

    The unique constraint on ``(company_id, document_number)`` is the real
    backstop: two concurrent issues that both read the same counter produce one
    winner and one retry, rather than two invoices sharing a number.
    """

    __tablename__ = "sales_document_series"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_sales_document_series_company_id"),
        CheckConstraint("next_number > 0", name="next_number_is_positive"),
        CheckConstraint(
            "number_format IN ('sequential', 'year_sequence')",
            name="number_format_is_valid",
        ),
        CheckConstraint(
            "year_digits >= 2 AND year_digits <= 6",
            name="year_digits_range",
        ),
        CheckConstraint(
            "year_separator IN ('-', '')",
            name="year_separator_is_valid",
        ),
        CheckConstraint(
            "sequential_digits >= 1 AND sequential_digits <= 6",
            name="sequential_digits_range",
        ),
        CheckConstraint(
            "length(prefix) <= 9",
            name="prefix_length",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    number_format: Mapped[DocumentNumberFormat] = mapped_column(
        Enum(
            DocumentNumberFormat,
            name="sales_document_number_format",
            native_enum=False,
            length=24,
            values_callable=lambda e: [m.value for m in e],
        ),
        default=DEFAULT_DOCUMENT_NUMBER_FORMAT,
    )
    prefix: Mapped[str] = mapped_column(
        String(16),
        default=DEFAULT_DOCUMENT_PREFIX,
        server_default=DEFAULT_DOCUMENT_PREFIX,
    )
    year_digits: Mapped[int] = mapped_column(Integer, default=DEFAULT_YEAR_DIGITS)
    year_separator: Mapped[str] = mapped_column(String(4), default=DEFAULT_YEAR_SEPARATOR)
    sequential_digits: Mapped[int] = mapped_column(Integer, default=DEFAULT_SEQUENTIAL_DIGITS)
    next_number: Mapped[int] = mapped_column(Integer, default=1)


class DocumentYearSeries(Base):
    """Per-year counter for ``YYYY-XXXX`` invoice numbering (§ 5-1-3).

    Kept per ``(company_id, year)`` rather than as a single ``last_year`` column
    on :class:`DocumentSeries` so issuing a late December invoice in January
    still gets the next unbroken number in the previous year without resetting
    or disturbing the new year's counter.
    """

    __tablename__ = "sales_document_year_series"
    __table_args__ = (
        UniqueConstraint("company_id", "year", name="uq_sales_document_year_series_company_year"),
        CheckConstraint("year >= 1900 AND year <= 9999", name="year_is_four_digits"),
        CheckConstraint("next_number > 0", name="year_next_number_is_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    next_number: Mapped[int] = mapped_column(Integer, default=1)


class ReminderKind(enum.StrEnum):
    """Escalation stage for an overdue sales invoice.

    Norwegian debt-collection rules (inkassoloven § 9, inkassoforskriften
    §§ 1-2 and 1-3) distinguish an informal payment reminder with no fee from a
    formal purring (fee allowed >= 14 days after due date) and an inkassovarsel
    (formal collection warning with mandatory statutory wording and >= 14-day
    payment deadline).
    """

    BETALINGSPAMINNELSE = "betalingspaminnelse"
    PURRING = "purring"
    INKASSOVARSEL = "inkassovarsel"


class InvoiceReminder(Base):
    """One issued payment reminder, purring, or inkassovarsel on a sales invoice.

    Every issued notice is immutable history: its rendered PDF is archived in
    append-only DocumentStorage (bokføringsloven § 13) and referenced by
    ``pdf_storage_key`` / ``pdf_sha256``. When ``fee_amount > 0`` or
    ``interest_amount > 0``, ``transaction_pk`` links to the balanced ledger
    voucher debiting 1500 Kundefordringer and crediting 3900 / 8050.
    """

    __tablename__ = "invoice_reminder"
    __table_args__ = (
        UniqueConstraint(
            "sales_document_id",
            "sequence_no",
            name="uq_invoice_reminder_sales_document_id",
        ),
        CheckConstraint("sequence_no > 0", name="sequence_positive"),
        CheckConstraint(
            "principal_amount >= 0 AND fee_amount >= 0 AND interest_amount >= 0 "
            "AND interest_rate >= 0 AND total_amount >= 0",
            name="amounts_non_negative",
        ),
        Index("ix_invoice_reminder_company_id", "company_id"),
        Index("ix_invoice_reminder_sales_document_id", "sales_document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    sales_document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_document.id", ondelete="CASCADE")
    )
    kind: Mapped[ReminderKind] = mapped_column(
        Enum(
            ReminderKind,
            name="invoice_reminder_kind",
            values_callable=lambda e: [m.value for m in e],
        )
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    sent_date: Mapped[date] = mapped_column(Date)
    new_due_date: Mapped[date] = mapped_column(Date)
    principal_amount: Mapped[Decimal] = mapped_column(MONEY)
    fee_amount: Mapped[Decimal] = mapped_column(MONEY)
    interest_amount: Mapped[Decimal] = mapped_column(MONEY)
    # Annual statutory interest rate as a fraction (e.g. 0.120000 for 12.00 %),
    # matching the RATE convention used on TaxRate and SalesDocumentLine.
    interest_rate: Mapped[Decimal] = mapped_column(RATE)
    total_amount: Mapped[Decimal] = mapped_column(MONEY)
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT")
    )
    pdf_storage_key: Mapped[str] = mapped_column(String(255))
    pdf_sha256: Mapped[str] = mapped_column(String(64))
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    sales_document: Mapped[SalesDocument] = relationship()
    transaction: Mapped[Transaction | None] = relationship()


class RecurringInterval(enum.StrEnum):
    """Cadence for a recurring invoice template (fast faktura / abonnement)."""

    MAANEDLIG = "maanedlig"
    KVARTALSVIS = "kvartalsvis"
    HALVAARLIG = "halvaarlig"
    AARLIG = "aarlig"


class RecurringAutomationMode(enum.StrEnum):
    """How a recurring invoice template executes when its ``next_issue_date`` arrives.

    - ``manuell``: user clicks to generate an editable draft (legacy default).
    - ``auto_utkast``: background sweep creates an editable draft on schedule.
    - ``auto_send``: background sweep issues the § 5-1 invoice, posts it to the
      ledger, archives the PDF, and delivers it via ``delivery_channel``.
    """

    MANUELL = "manuell"
    AUTO_UTKAST = "auto_utkast"
    AUTO_SEND = "auto_send"


class RecurringDeliveryChannel(enum.StrEnum):
    """Delivery channel used when ``automation_mode == 'auto_send'``."""

    AUTO = "auto"
    EHF = "ehf"
    EPOST = "epost"
    EHF_OG_EPOST = "ehf_og_epost"
    INGEN = "ingen"


class RecurringRunStatus(enum.StrEnum):
    """Outcome recorded on :class:`RecurringInvoiceRun` and ``last_run_status``."""

    UTKAST = "utkast"
    UTSTEDT = "utstedt"
    SENDT = "sendt"
    DELVIS_SENDT = "delvis_sendt"
    FEILET = "feilet"


class RecurringRunTrigger(enum.StrEnum):
    """Whether a recurring invoice run was triggered manually or by the scheduler."""

    MANUELL = "manuell"
    AUTOMATISK = "automatisk"


class RecurringInvoice(Base):
    """A template that generates or automatically issues and sends recurring invoices.

    Defaults to ``automation_mode = 'manuell'`` (draft-only on explicit click) so
    no existing template ever starts issuing or sending silently. Opting into
    ``auto_utkast`` or ``auto_send`` enables unattended daily execution on
    ``next_issue_date``, with full custom-invoice options (PDF style, currency,
    bank account, KID, discounts, dynamic period placeholders, and EHF / EEA
    email delivery).
    """

    __tablename__ = "recurring_invoice"
    __table_args__ = (
        CheckConstraint(
            "payment_terms_days >= 0 AND payment_terms_days <= 365",
            name="payment_terms_days_range",
        ),
        CheckConstraint(
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
            name="document_discount_rate_range",
        ),
        CheckConstraint(
            "document_discount_amount >= 0",
            name="document_discount_amount_non_negative",
        ),
        CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
        CheckConstraint(
            "automation_mode IN ('manuell', 'auto_utkast', 'auto_send')",
            name="automation_mode",
        ),
        CheckConstraint(
            "delivery_channel IN ('auto', 'ehf', 'epost', 'ehf_og_epost', 'ingen')",
            name="delivery_channel",
        ),
        CheckConstraint("failure_count >= 0", name="failure_count_non_neg"),
        CheckConstraint(
            "anchor_day IS NULL OR (anchor_day >= 1 AND anchor_day <= 31)",
            name="anchor_day_range",
        ),
        Index("ix_recurring_invoice_company_due", "company_id", "active", "next_issue_date"),
        Index(
            "ix_recurring_invoice_auto_due",
            "active",
            "automation_mode",
            "next_issue_date",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    party_id: Mapped[int] = mapped_column(ForeignKey("party.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(255))
    interval: Mapped[RecurringInterval] = mapped_column(
        Enum(
            RecurringInterval,
            name="recurring_invoice_interval",
            values_callable=lambda e: [m.value for m in e],
        )
    )
    next_issue_date: Mapped[date] = mapped_column(Date)
    # Preferred day-of-month anchor (1..31) so monthly schedules dated the 31st
    # clamp to Feb 28/29 and return to Mar 31 instead of staying stuck on the 28th.
    anchor_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date)
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=DEFAULT_PAYMENT_TERM_DAYS)
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_LANGUAGE)
    pdf_style: Mapped[str | None] = mapped_column(String(24), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), default="NOK")
    bank_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="SET NULL"), nullable=True
    )
    payment_reference_auto: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    buyer_is_business: Mapped[bool] = mapped_column(Boolean, default=True)
    reverse_charge: Mapped[bool] = mapped_column(Boolean, default=False)
    delivery_place: Mapped[str | None] = mapped_column(String(255))
    buyer_reference: Mapped[str | None] = mapped_column(String(128))
    order_reference: Mapped[str | None] = mapped_column(String(128))
    project_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="SET NULL", name="fk_recurring_invoice_project_id"),
        nullable=True,
    )
    dimension_value_ids_json: Mapped[str | None] = mapped_column(
        "dimension_value_ids", Text, nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text)
    document_discount_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("0.000000"))
    document_discount_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    # JSON array of validated Decimal-string line definitions.
    lines_json: Mapped[str] = mapped_column(Text)
    automation_mode: Mapped[str] = mapped_column(
        String(24), default=RecurringAutomationMode.MANUELL.value
    )
    delivery_channel: Mapped[str] = mapped_column(
        String(24), default=RecurringDeliveryChannel.AUTO.value
    )
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bcc_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    include_share_link: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    last_run_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL"), nullable=True
    )
    last_attempt_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    company: Mapped[Company] = relationship()
    party: Mapped[Party] = relationship()
    project: Mapped[Project | None] = relationship()

    def get_dimension_value_ids(self) -> list[int]:
        return _parse_dimension_id_list(self.dimension_value_ids_json)

    def set_dimension_value_ids(self, ids: Sequence[int] | None) -> None:
        self.dimension_value_ids_json = _serialize_dimension_id_list(ids)


class RecurringInvoiceRun(Base):
    """Audit log of every manual or automated execution of a :class:`RecurringInvoice`."""

    __tablename__ = "recurring_invoice_run"
    __table_args__ = (
        CheckConstraint(
            "trigger IN ('manuell', 'automatisk')",
            name="trigger",
        ),
        CheckConstraint(
            "status IN ('utkast', 'utstedt', 'sendt', 'delvis_sendt', 'feilet')",
            name="status",
        ),
        Index(
            "ix_rec_inv_run_company_tpl",
            "company_id",
            "recurring_invoice_id",
            "executed_at",
        ),
        Index("ix_rec_inv_run_doc", "sales_document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    recurring_invoice_id: Mapped[int] = mapped_column(
        ForeignKey(
            "recurring_invoice.id",
            ondelete="CASCADE",
            name="fk_rec_inv_run_template",
        ),
        nullable=False,
    )
    sales_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL"), nullable=True
    )
    scheduled_for: Mapped[date] = mapped_column(Date, nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    delivery_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    sales_document: Mapped[SalesDocument | None] = relationship()
