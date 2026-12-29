"""Book-aware invoice date checks and redate preview/eligibility helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import holidays
from myntos.core.brand import brand_name
from myntos.core.clock import oslo_today
from myntos.domain.faktura import compliance
from myntos.domain.faktura.models import (
    DEFAULT_DOCUMENT_NUMBER_FORMAT,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_PDF_STYLE,
    DocumentNumberFormat,
    DocumentSeries,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    ShareDocumentKind,
)
from myntos.domain.faktura.totals import totals
from myntos.domain.ledger import period_locks, vatstatus
from myntos.domain.ledger.models import Company, FinancialYear, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.peppol.models import PeppolTransmission, TransmissionStatus

from .numbering import peek_next_document_number
from .validation import _snapshot_buyer, _snapshot_seller, check_now

# --- Book-aware date checks and atomic invoice date change -----------------------------


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def previous_month_end_if_lawful(today: date) -> date | None:
    """Return last calendar day of previous month when within § 5-1-3's 15 business days.

    Bokføringsforskriften § 5-1-3 tredje ledd lets a sales document issued within
    the first 15 business days of a month be dated on the last day of the
    preceding month provided delivery took place by then.
    """
    first_of_month = date(today.year, today.month, 1)
    business_days = 0
    cursor = first_of_month
    while cursor <= today:
        if holidays.is_norwegian_business_day(cursor):
            business_days += 1
        cursor += timedelta(days=1)
    if business_days <= 15:
        return first_of_month - timedelta(days=1)
    return None


def is_within_15_business_days_rule(
    issue_date: date, *, today: date, delivery_date: date | None = None
) -> bool:
    """True when ``issue_date`` complies with § 5-1-3 (today/future or lawful prev month-end)."""
    if issue_date >= today:
        return True
    prev_end = previous_month_end_if_lawful(today)
    return (
        prev_end is not None
        and issue_date == prev_end
        and (delivery_date is None or delivery_date <= prev_end)
    )


async def _is_year_closed(db: AsyncSession, *, company: Company, year: int) -> bool:
    closed_at = await db.scalar(
        select(FinancialYear.closed_at).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year,
        )
    )
    return closed_at is not None


async def _earliest_financial_year(db: AsyncSession, *, company: Company) -> int | None:
    earliest = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
    )
    return int(earliest) if earliest is not None else None


async def _outside_books_violation(
    db: AsyncSession,
    *,
    company: Company,
    on: date,
    field: str = "issue_date",
) -> compliance.Violation | None:
    """Mirror ``ensure_financial_year`` bounds: wound-up cutoff and earliest financial year."""
    wound_up = company.wound_up_on
    if wound_up is not None and (on.year > wound_up.year or on > wound_up):
        return compliance.Violation(
            rule="Oppløst selskap",
            field=field,
            message=(
                f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
                "det går ikke an å føre etter det"
            ),
            severity=compliance.Severity.BLOKKERENDE,
        )
    earliest = await _earliest_financial_year(db, company=company)
    if earliest is not None and on.year < earliest:
        return compliance.Violation(
            rule="Regnskapsår",
            field=field,
            message=(
                f"selskapets første regnskapsår i {brand_name()} er {earliest}; "
                f"det går ikke an å føre på {on.year}"
            ),
            severity=compliance.Severity.BLOKKERENDE,
        )
    return None


async def _filed_mva_termin_label(db: AsyncSession, *, company: Company, on: date) -> str | None:
    """Return the label of a filed MVA termin covering ``on``, or None when open."""
    rows = (
        await db.execute(
            select(MvaFiling.period_type, MvaFiling.year, MvaFiling.period_index).where(
                MvaFiling.company_id == company.id,
                MvaFiling.year == on.year,
                MvaFiling.status.in_(
                    [
                        FilingStatus.SENDT.value,
                        FilingStatus.MOTTATT.value,
                        FilingStatus.ANNET_PROGRAM.value,
                    ]
                ),
            )
        )
    ).all()
    for period_type_str, year, period_index in rows:
        try:
            termin = Termin(PeriodType(period_type_str), int(year), int(period_index))
        except ValueError:
            continue
        if termin.contains(on):
            return termin.label
    return None


async def _latest_issued_date_in_year(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    exclude_pk: int | None = None,
) -> date | None:
    query = select(func.max(SalesDocument.issue_date)).where(
        SalesDocument.company_id == company.id,
        SalesDocument.status == InvoiceStatus.UTSTEDT,
        SalesDocument.issue_date.is_not(None),
        SalesDocument.issue_date >= date(year, 1, 1),
        SalesDocument.issue_date <= date(year, 12, 31),
    )
    if exclude_pk is not None:
        query = query.where(SalesDocument.id != exclude_pk)
    return await db.scalar(query)


async def _date_book_violations(
    db: AsyncSession,
    *,
    company: Company,
    issue_date: date,
    today_date: date,
    delivery_date: date | None = None,
    exclude_pk: int | None = None,
    has_vat_or_registered: bool = True,
    has_vat_amount: bool = False,
) -> list[compliance.Violation]:
    """Check period locks, closed years, § 5-1-3 backdating, mval § 15-10, MVA, and sequence."""
    found: list[compliance.Violation] = []
    outside_books = await _outside_books_violation(
        db, company=company, on=issue_date, field="issue_date"
    )
    if outside_books is not None:
        found.append(outside_books)
    elif await _is_year_closed(db, company=company, year=issue_date.year):
        found.append(
            compliance.Violation(
                rule="Årsavslutning",
                field="issue_date",
                message=(
                    f"regnskapsåret {issue_date.year} er lukket. Åpne året på nytt under "
                    "Årsavslutning før du kan bokføre en faktura med denne datoen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    elif await period_locks.is_period_locked(
        db, company=company, year=issue_date.year, month=issue_date.month
    ):
        found.append(
            compliance.Violation(
                rule="Periodelås",
                field="issue_date",
                message=(
                    f"perioden {issue_date.year:04d}-{issue_date.month:02d} er låst. "
                    "Lås opp perioden under Periodelås før du kan bokføre en faktura med "
                    "denne datoen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    if not is_within_15_business_days_rule(
        issue_date, today=today_date, delivery_date=delivery_date
    ):
        found.append(
            compliance.Violation(
                rule="bokføringsforskriften § 5-1-3",
                field="issue_date",
                message=(
                    "et nytt salgsdokument skal som hovedregel dateres på utstedelsesdatoen "
                    "(bokføringsforskriften § 5-1-3). Tilbakedatering er bare lov innen de "
                    "første 15 virkedagene i måneden, og da til siste dato i forrige måned "
                    "dersom leveringen skjedde før månedsskiftet. Ble fakturaen opprinnelig "
                    "utstedt i et annet program på denne datoen, bør den i stedet bokføres med "
                    "originalfakturaen som bilag under Betalinger eller Hent regnskap"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    if delivery_date is not None and issue_date < delivery_date and has_vat_amount:
        found.append(
            compliance.Violation(
                rule="merverdiavgiftsloven § 15-10",
                field="issue_date",
                message=(
                    f"fakturadatoen ({_fmt_date(issue_date)}) er tidligere enn leveringsdatoen "
                    f"({_fmt_date(delivery_date)}). Salgsdokument med merverdiavgift kan som "
                    "hovedregel ikke utstedes før levering"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    if has_vat_or_registered:
        filed_label = await _filed_mva_termin_label(db, company=company, on=issue_date)
        if filed_label is not None:
            found.append(
                compliance.Violation(
                    rule="Mva-melding",
                    field="issue_date",
                    message=(
                        f"mva-meldingen for {filed_label} er allerede sendt inn. "
                        "Kontroller om du må sende en endringsmelding under Mva etterpå"
                    ),
                    severity=compliance.Severity.ADVARSEL,
                )
            )

    latest_in_year = await _latest_issued_date_in_year(
        db, company=company, year=issue_date.year, exclude_pk=exclude_pk
    )
    if latest_in_year is not None and issue_date < latest_in_year:
        found.append(
            compliance.Violation(
                rule="bokføringsforskriften § 5-1-3 (nummerrekkefølge)",
                field="issue_date",
                message=(
                    f"det finnes allerede utstedte dokumenter i {issue_date.year} med en senere "
                    f"dato ({_fmt_date(latest_in_year)}). Kontroller at fakturadato og "
                    "nummerrekkefølge er i samsvar med bokføringsreglene"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )
    return found


async def check_with_books(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    today: date | None = None,
    peppol_setup_required: bool = False,
    attachments: Sequence[compliance.AttachmentLike] = (),
) -> list[compliance.Violation]:
    """Run statutory § 5-1 compliance checks plus book-state checks for the target issue date."""
    actual_today = today or oslo_today()
    effective_date = document.issue_date or actual_today
    found = check_now(
        document,
        company=company,
        today=effective_date,
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
    )
    if not document.is_issued:
        doc_tax = totals(document).tax_total
        vat_check_date = (
            effective_date
            if document.supplements_document_pk is not None
            else (document.delivery_date or effective_date)
        )
        has_vat_or_reg = bool(vatstatus.registered_on(company, vat_check_date) or doc_tax > ZERO)
        found += await _date_book_violations(
            db,
            company=company,
            issue_date=effective_date,
            today_date=actual_today,
            delivery_date=document.delivery_date,
            exclude_pk=document.id,
            has_vat_or_registered=has_vat_or_reg,
            has_vat_amount=doc_tax > ZERO,
        )
        from myntos.domain.mva import registration as mva_registration

        threshold_warn = await mva_registration.draft_threshold_warning(
            db, company=company, document=document, as_of=effective_date
        )
        if threshold_warn is not None:
            found.append(threshold_warn)
    return found


@dataclass(frozen=True)
class ChangeDatePreview:
    """Dry-run plan of what changing an issued invoice's date will post in the background."""

    original_document_number: str
    original_issue_date: date
    new_issue_date: date
    new_due_date: date | None
    new_delivery_date: date | None
    credit_note_date: date
    credit_note_same_period: bool
    previous_month_end_lawful_date: date | None
    next_credit_note_number: str
    next_invoice_number: str
    was_sent_to_customer: bool
    sent_channels: tuple[str, ...]
    payments_to_transfer_count: int
    payments_to_transfer_amount: Decimal
    payments_to_transfer_nok: Decimal
    payment_transfer_date: date | None
    currency_code: str
    warnings: tuple[compliance.Violation, ...]
    blocking: tuple[compliance.Violation, ...]

    @property
    def can_proceed(self) -> bool:
        return not self.blocking


@dataclass(frozen=True)
class ChangeDateResult:
    """Outcome of an atomic 1-click issued-invoice date change."""

    original: SalesDocument
    credit_note: SalesDocument
    replacement: SalesDocument
    payment_transfer_voucher: Transaction | None
    transferred_payment_amount: Decimal
    transferred_payment_nok: Decimal
    credit_note_date: date
    credit_note_same_period: bool
    was_sent_to_customer: bool
    sent_channels: tuple[str, ...]
    warnings: tuple[compliance.Violation, ...]


async def _sent_channels(
    db: AsyncSession, *, company: Company, document_pk: int
) -> tuple[str, ...]:
    """Identify external channels through which this invoice was already delivered."""
    channels: list[str] = []
    has_ehf = await db.scalar(
        select(PeppolTransmission.id).where(
            PeppolTransmission.company_id == company.id,
            PeppolTransmission.document_pk == document_pk,
            PeppolTransmission.status != TransmissionStatus.FAILED,
        )
    )
    if has_ehf is not None:
        channels.append("ehf")

    has_email = await db.scalar(
        select(DocumentEmailLog.id).where(
            DocumentEmailLog.company_id == company.id,
            DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
            DocumentEmailLog.document_ref_id == document_pk,
            DocumentEmailLog.status == DocumentEmailStatus.SENDT,
        )
    )
    if has_email is not None:
        channels.append("epost")

    has_link = await db.scalar(
        select(DocumentShareLink.id).where(
            DocumentShareLink.company_id == company.id,
            DocumentShareLink.document_kind == ShareDocumentKind.FAKTURA,
            DocumentShareLink.sales_document_id == document_pk,
            DocumentShareLink.revoked_at.is_(None),
        )
    )
    if has_link is not None:
        channels.append("lenke")
    return tuple(channels)


def _shifted_due_date(
    original: SalesDocument, *, new_issue_date: date, explicit_due_date: date | None
) -> date:
    """Compute the replacement invoice's due date, shifting by the original payment term."""
    if explicit_due_date is not None:
        return explicit_due_date
    term_days = DEFAULT_PAYMENT_TERM_DAYS
    if original.due_date is not None and original.issue_date is not None:
        delta = (original.due_date - original.issue_date).days
        if 0 <= delta <= 365:
            term_days = delta
    return new_issue_date + timedelta(days=term_days)


async def _is_date_open_for_posting(db: AsyncSession, *, company: Company, on: date) -> bool:
    if await _outside_books_violation(db, company=company, on=on) is not None:
        return False
    if await _is_year_closed(db, company=company, year=on.year):
        return False
    locked = await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month)
    return not locked


def _credit_note_period_warning(
    *, original_issue_date: date, credit_note_date: date
) -> compliance.Violation | None:
    """Explain GBS 1 credit-note dating when the original invoice was in an earlier month."""
    if (original_issue_date.year, original_issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    ):
        return None
    return compliance.Violation(
        rule="GBS 1 (kreditnotadato)",
        field="credit_note_date",
        message=(
            f"kreditnotaen får dagens dato ({_fmt_date(credit_note_date)}) etter "
            "bokføringsforskriften § 5-2-7 og GBS 1 (kreditnotaer tilbakedateres ikke). "
            f"Fordi opprinnelig faktura var datert {_fmt_date(original_issue_date)}, "
            "føres kreditnotaen i inneværende periode og ikke i den opprinnelige måneden"
        ),
        severity=compliance.Severity.ADVARSEL,
    )


async def _resolve_transfer_date(
    db: AsyncSession,
    *,
    company: Company,
    latest_paid_on: date,
    credit_note_date: date,
    today_date: date,
) -> date | None:
    """First open date for reallocating standing 1500 payments: payment date -> credit -> today."""
    for candidate in (latest_paid_on, credit_note_date, today_date):
        if await _is_date_open_for_posting(db, company=company, on=candidate):
            return candidate
    return None


def _check_date_change_eligibility(
    original: SalesDocument,
    *,
    existing_credits: Sequence[SalesDocument],
    settlement_written_off: Decimal,
    settlement_reminder_charges: Decimal,
) -> str | None:
    """Return a Norwegian refusal message when ``original`` cannot be redated, else None."""
    if original.is_credit_note:
        return "en kreditnota kan ikke få endret fakturadato"
    if not original.is_issued or original.issue_date is None or original.document_number is None:
        return "fakturaen er et utkast; endre fakturadato direkte i utkastet i stedet"
    if existing_credits:
        return (
            f"faktura {original.document_number} er allerede kreditert (helt eller delvis) "
            "og kan ikke få endret fakturadato"
        )
    if settlement_written_off > ZERO:
        return (
            f"faktura {original.document_number} er tapsført; reverser tapsføringsbilaget først "
            "hvis du vil endre fakturadato"
        )
    if settlement_reminder_charges > ZERO:
        return (
            f"faktura {original.document_number} har bokførte purregebyrer eller "
            "forsinkelsesrenter; reverser purrebilaget før du endrer dato"
        )
    return None


async def _preview_two_numbers(
    db: AsyncSession, *, company: Company, first_date: date, second_date: date
) -> tuple[str, str]:
    """Predict the next two document numbers (credit note then replacement invoice)."""
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    same_counter = (fmt is DocumentNumberFormat.SEQUENTIAL) or (first_date.year == second_date.year)
    first_num = await peek_next_document_number(db, company=company, on=first_date, offset=0)
    second_num = await peek_next_document_number(
        db, company=company, on=second_date, offset=1 if same_counter else 0
    )
    return first_num, second_num


def _build_prospective_replacement(
    original: SalesDocument,
    *,
    company: Company,
    new_issue_date: date,
    new_due_date: date,
    new_delivery_date: date | None,
    exchange_rate: Decimal | None,
    exchange_rate_date: date | None,
) -> SalesDocument:
    """In-memory snapshot of the replacement invoice for non-mutating compliance preview."""
    active_bank_id = (
        original.bank_account_id
        if original.bank_account_id is not None
        and any(
            acc.id == original.bank_account_id and getattr(acc, "is_invoice_eligible", True)
            for acc in company.bank_accounts
        )
        else None
    )
    prospective = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        party_id=original.party_id,
        buyer_name=original.buyer_name,
        buyer_orgnr=original.buyer_orgnr,
        buyer_address_line=original.buyer_address_line,
        buyer_postal_code=original.buyer_postal_code,
        buyer_city=original.buyer_city,
        buyer_country=original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        bank_account_id=active_bank_id,
        issue_date=new_issue_date,
        delivery_date=new_delivery_date,
        delivery_place=original.delivery_place,
        due_date=new_due_date,
        currency_code=original.currency_code,
        exchange_rate=exchange_rate,
        exchange_rate_date=exchange_rate_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        sales_order_reference=original.sales_order_reference,
        project_reference=original.project_reference,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        payment_reference_auto=original.payment_reference_auto,
        note=original.note,
        reverse_charge=original.reverse_charge,
        document_discount_rate=original.document_discount_rate,
        document_discount_amount=original.document_discount_amount,
        language=original.language,
        pdf_style=getattr(original, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
        supplements_document_pk=original.supplements_document_pk,
    )
    if (
        original.party_id is not None
        and "party" in original.__dict__
        and original.__dict__["party"] is not None
    ):
        _snapshot_buyer(prospective, original.__dict__["party"])
    snapshot_on = (
        new_issue_date
        if original.supplements_document_pk is not None
        else (new_delivery_date or new_issue_date)
    )
    _snapshot_seller(prospective, company, on=snapshot_on)
    prospective.lines = [
        SalesDocumentLine(
            line_no=line.line_no,
            description=line.description,
            quantity=line.quantity,
            unit_code=line.unit_code,
            unit_price=line.unit_price,
            discount_rate=line.discount_rate,
            tax_code=line.tax_code,
            tax_rate=line.tax_rate,
            income_account_number=line.income_account_number,
            net_amount=line.net_amount,
            vat_amount=line.vat_amount,
        )
        for line in original.lines
    ]
    return prospective
