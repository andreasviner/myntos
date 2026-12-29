"""Etterfakturering av mva after crossing the 50 000 kr registration threshold.

Under merverdiavgiftsloven § 15-11 and bokføringsforskriften § 5-1, a business
cannot charge VAT on invoices issued while its MVA registration application is
still pending. Once Skatteetaten approves registration, the seller must invoice
output VAT on the invoice that crossed the 50 000 kr threshold and any taxable
invoices issued in the interim.

This module implements the compliant, 100 % EHF/Peppol BIS Billing 3.0-valid
etterfakturering flow atomically in one transaction:

1. Issues a full credit note (kreditnota) reversing the original 0 % invoice
   (preserving bokføringsloven immutability and clearing 3100).
2. Creates and issues a replacement invoice carrying the chosen Norwegian VAT
   code(s) (default ``3``, 25 % on account ``3000``), the seller's ``MVA``
   suffix, ``supplements_document_pk = original.id``, and a clear reference
   note explaining the original invoice, credit note, and remaining VAT balance.
3. If the customer had already paid the original 0 % invoice (in full or in
   part), atomically reallocates that payment onto the replacement invoice on
   account ``1500`` via :func:`transfer_payments_between_invoices` so bank
   reconciliation (``1920``) stays untouched and kundereskontro shows **only
   the unpaid VAT difference** remaining to pay.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.core.i18n import is_english
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import compliance
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.errors import InvoiceNotCompliantError, InvoiceNotFoundError
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_PDF_STYLE,
    DocumentType,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service._common import (
    LineInput,
    _document_query,
    _normalize_note,
    _require_valid_document_pk,
    get_document,
)
from myntos.domain.faktura.service._vouchers import _accounts
from myntos.domain.faktura.service.date_checks import (
    _check_date_change_eligibility,
    _fmt_date,
    _preview_two_numbers,
    _resolve_transfer_date,
)
from myntos.domain.faktura.service.drafts import create_draft
from myntos.domain.faktura.service.issuing import credit_note, issue
from myntos.domain.faktura.service.validation import (
    _rate_for,
    _snapshot_buyer,
    _snapshot_seller,
    _validate_issue_date,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
    prefetch_norgesbank_rate,
)
from myntos.domain.faktura.totals import line_net, totals
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.errors import InvalidAdjustmentError, NotVatRegisteredError
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage

#: Taxable output VAT codes allowed as the invoice-level default for etterfakturering.
#: Matches the taxable codes supported by ``SALES_TAX_OPTIONS_BY_CODE`` in
#: :mod:`myntos.domain.faktura.catalogue` (code 32 is not in the sales invoice catalogue).
ETTERFAKTURA_TAX_CODES: frozenset[str] = frozenset({"3", "31", "33"})
#: Zero-rated or exempt output codes allowed per line on mixed invoices during etterfakturering
#: so VAT-exempt (kap. 3, code 6) or zero-rated/export (kap. 6, codes 5 / 52) lines keep 0 % VAT.
ETTERFAKTURA_ZERO_LINE_CODES: frozenset[str] = frozenset({"5", "52", "6"})
#: All VAT codes allowed per line when etterfakturerer a mixed invoice.
ETTERFAKTURA_LINE_TAX_CODES: frozenset[str] = ETTERFAKTURA_TAX_CODES | ETTERFAKTURA_ZERO_LINE_CODES


@dataclass(frozen=True)
class EtterfakturaLinePreview:
    line_no: int
    description: str
    tax_code: str
    tax_rate: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal


@dataclass(frozen=True)
class EtterfakturaPreview:
    original_document_id: int
    original_document_number: str
    original_issue_date: date
    buyer_name: str
    currency_code: str
    original_gross_amount: Decimal
    already_paid_amount: Decimal
    already_paid_nok: Decimal
    payments_to_transfer_count: int
    next_credit_note_number: str
    next_invoice_number: str
    issue_date: date
    due_date: date
    new_net_total: Decimal
    new_vat_total: Decimal
    new_gross_total: Decimal
    remaining_to_pay: Decimal
    note_preview: str
    lines: tuple[EtterfakturaLinePreview, ...]
    warnings: tuple[compliance.Violation, ...]
    blocking: tuple[compliance.Violation, ...]

    @property
    def can_proceed(self) -> bool:
        return len(self.blocking) == 0


@dataclass(frozen=True)
class EtterfakturaResult:
    original: SalesDocument
    credit_note: SalesDocument
    replacement: SalesDocument
    payment_transfer_voucher: Transaction | None
    transferred_payment_amount: Decimal
    transferred_payment_nok: Decimal


def _format_money(amount: Decimal, currency: str) -> str:
    unit = "kr" if currency == "NOK" else currency
    formatted = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} {unit}"


def _build_default_note(
    *,
    original: SalesDocument,
    credit_number: str,
    already_paid: Decimal,
    remaining_to_pay: Decimal,
    custom_note: str | None,
) -> str:
    if custom_note and custom_note.strip():
        return custom_note.strip()
    is_en = (original.language or "nb") == "en"
    orig_num = original.document_number or ""
    if is_en:
        base = (
            f"Supplemental VAT invoice after MVA registration (replaces invoice {orig_num}, "
            f"credited by credit note {credit_number})."
        )
        if already_paid > ZERO:
            return (
                f"{base} Previous payment of {_format_money(already_paid, original.currency_code)} "
                f"is credited; remaining VAT payable is "
                f"{_format_money(remaining_to_pay, original.currency_code)}."
            )
        return base
    base = (
        f"Etterfakturering av merverdiavgift etter godkjent mva-registrering "
        f"(erstatter faktura {orig_num}, kreditert med kreditnota {credit_number})."
    )
    if already_paid > ZERO:
        return (
            f"{base} Allerede innbetalt {_format_money(already_paid, original.currency_code)} "
            f"overføres; gjenstående mva å betale er "
            f"{_format_money(remaining_to_pay, original.currency_code)}."
        )
    return base


def _active_bank_account_pk(original: SalesDocument, company: Company) -> int | None:
    """Keep ``original.bank_account_id`` only if it still exists and is invoice-eligible."""
    if original.bank_account_id is None:
        return None
    if any(
        acc.id == original.bank_account_id and getattr(acc, "is_invoice_eligible", True)
        for acc in company.bank_accounts
    ):
        return original.bank_account_id
    return None


def _validate_line_tax_codes(
    original: SalesDocument, line_tax_codes: Mapping[int, str] | None
) -> None:
    """Reject unknown line numbers in ``line_tax_codes`` rather than silently ignoring them."""
    if not line_tax_codes:
        return
    valid_line_nos = {line.line_no for line in original.lines}
    unknown = sorted(set(line_tax_codes) - valid_line_nos)
    if unknown:
        listed = ", ".join(str(no) for no in unknown)
        raise InvalidAdjustmentError(
            f"etterfakturering av mva mottok ukjent linjenummer i line_tax_codes: {listed}"
        )


def _resolve_line_income_account(line: SalesDocumentLine, chosen_code: str) -> str:
    """Keep non-taxable 3200-3999 accounts (e.g. 3600 rent) when staying exempt (code 6)."""
    acc = str(line.income_account_number or "")
    if chosen_code == "6" and "3200" <= acc < "4000":
        return acc
    return SALES_TAX_OPTIONS_BY_CODE[chosen_code].income_account


def _resolve_line_tax_code(
    line: SalesDocumentLine, default_tax_code: str, line_tax_codes: Mapping[int, str] | None
) -> str:
    cleaned_default = default_tax_code.strip()
    if cleaned_default not in ETTERFAKTURA_TAX_CODES:
        allowed = ", ".join(sorted(ETTERFAKTURA_TAX_CODES, key=int))
        raise InvalidAdjustmentError(
            f"etterfakturering av mva krever utgående mva-kode {allowed}, ikke {cleaned_default!r}"
        )
    if line_tax_codes is not None and line.line_no in line_tax_codes:
        chosen = line_tax_codes[line.line_no].strip()
        if chosen not in ETTERFAKTURA_LINE_TAX_CODES:
            allowed_line = ", ".join(sorted(ETTERFAKTURA_LINE_TAX_CODES, key=int))
            raise InvalidAdjustmentError(
                f"etterfakturering av mva krever gyldig salgs-mva-kode ({allowed_line}), "
                f"ikke {chosen!r}"
            )
        return chosen
    # Preserve exempt / non-turnover (3200-3999 / code 6) and zero-rated/export
    # lines automatically on mixed invoices unless the caller overrides them
    # explicitly, matching registration_diagnostics.is_threshold_taxable_line.
    acc = str(line.income_account_number or "")
    if line.tax_code == "6" or ("3200" <= acc < "4000"):
        return "6"
    if line.tax_code == "52" or acc == "3120":
        return "52"
    if line.tax_code == "5":
        return "5"
    return cleaned_default


async def _validate_original_for_etterfaktura(
    db: AsyncSession,
    *,
    company: Company,
    original: SalesDocument,
    existing_credits: list[SalesDocument],
    settlement: faktura_payments.Settlement | None,
) -> None:
    refusal = _check_date_change_eligibility(
        original,
        existing_credits=existing_credits,
        settlement_written_off=settlement.written_off if settlement is not None else ZERO,
        settlement_reminder_charges=(
            settlement.reminder_charges if settlement is not None else ZERO
        ),
    )
    if refusal is not None:
        raise InvalidAdjustmentError(refusal)
    if original.seller_vat_registered or totals(original).tax_total > ZERO:
        raise InvalidAdjustmentError(
            f"faktura {original.document_number} ble allerede utstedt med mva-registrering eller "
            "beregnet mva, og skal ikke etterfaktureres"
        )
    existing_supplement = (
        await db.execute(
            select(SalesDocument.id, SalesDocument.document_number)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.supplements_document_pk == original.id,
            )
            .limit(1)
        )
    ).first()
    if existing_supplement is not None:
        _, existing_doc_no = existing_supplement
        suffix = f" (faktura {existing_doc_no})" if existing_doc_no else ""
        raise InvalidAdjustmentError(
            f"faktura {original.document_number} er allerede etterfakturert{suffix}"
        )


async def preview_etterfaktura(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    tax_code: str = "3",
    line_tax_codes: Mapping[int, str] | None = None,
    issue_date: date | None = None,
    due_date: date | None = None,
    note: str | None = None,
    today: date | None = None,
    peppol_setup_required: bool = False,
) -> EtterfakturaPreview:
    """Compute a read-only preview of etterfakturering av mva on an issued 0 % invoice."""
    original = await get_document(db, company=company, document_pk=document_pk)
    existing_credits = list(
        await db.scalars(
            _document_query().where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk == original.id,
            )
        )
    )
    settlement = (
        await faktura_payments.settlement_of(db, company=company, document=original)
        if original.is_issued and not original.is_credit_note
        else None
    )
    await _validate_original_for_etterfaktura(
        db,
        company=company,
        original=original,
        existing_credits=existing_credits,
        settlement=settlement,
    )
    assert original.issue_date is not None  # noqa: S101
    assert original.document_number is not None  # noqa: S101

    today_date = today or oslo_today()
    resolved_issue_date = _validate_issue_date(issue_date or today_date)
    resolved_due_date = due_date or (
        resolved_issue_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)
    )

    blocking: list[compliance.Violation] = []
    warnings: list[compliance.Violation] = []

    if not vatstatus.registered_on(company, resolved_issue_date):
        blocking.append(
            compliance.Violation(
                rule="merverdiavgiftsloven § 15-11",
                field="vat_registered",
                message=(
                    f"selskapet er ikke registrert i Merverdiavgiftsregisteret på "
                    f"{_fmt_date(resolved_issue_date)}. Aktiver mva-registrering først"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    _validate_line_tax_codes(original, line_tax_codes)
    prospective_lines: list[SalesDocumentLine] = []
    line_previews: list[EtterfakturaLinePreview] = []
    has_taxable_line = False
    rate_date = original.delivery_date or original.issue_date
    for line in original.lines:
        chosen_code = _resolve_line_tax_code(line, tax_code, line_tax_codes)
        if chosen_code in ETTERFAKTURA_TAX_CODES:
            has_taxable_line = True
        rate = await _rate_for(db, company, chosen_code, rate_date)
        income_account = _resolve_line_income_account(line, chosen_code)
        net = line_net(
            quantity=line.quantity,
            unit_price=line.unit_price,
            discount_rate=line.discount_rate,
        )
        vat_amt = posting.compute_tax(net, rate)
        prospective_lines.append(
            SalesDocumentLine(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                discount_rate=line.discount_rate,
                tax_code=chosen_code,
                tax_rate=rate,
                income_account_number=income_account,
                net_amount=net,
                vat_amount=vat_amt,
            )
        )
        line_previews.append(
            EtterfakturaLinePreview(
                line_no=line.line_no,
                description=line.description,
                tax_code=chosen_code,
                tax_rate=rate,
                net_amount=net,
                vat_amount=vat_amt,
                gross_amount=net + vat_amt,
            )
        )
    if not has_taxable_line:
        blocking.append(
            compliance.Violation(
                rule="merverdiavgiftsloven § 15-11",
                field="lines",
                message=(
                    "at least one line must carry output VAT (25 %, 15 %, or 12 %) for "
                    "supplemental VAT invoicing"
                    if is_english()
                    else (
                        "minst en linje må ha utgående mva (25 %, 15 % eller 12 %) ved "
                        "etterfakturering av mva"
                    )
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    next_credit_no, next_invoice_no = await _preview_two_numbers(
        db,
        company=company,
        first_date=today_date,
        second_date=resolved_issue_date,
    )

    already_paid = settlement.paid if settlement is not None else ZERO
    already_paid_nok = settlement.paid_nok if settlement is not None else ZERO
    payments_count = len(settlement.payments) if settlement is not None else 0

    prospective = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        party=original.party,
        party_id=original.party_id,
        buyer_name=original.buyer_name,
        buyer_orgnr=original.buyer_orgnr,
        buyer_address_line=original.buyer_address_line,
        buyer_postal_code=original.buyer_postal_code,
        buyer_city=original.buyer_city,
        buyer_country=original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        bank_account_id=_active_bank_account_pk(original, company),
        issue_date=resolved_issue_date,
        delivery_date=original.delivery_date or original.issue_date,
        delivery_place=original.delivery_place,
        due_date=resolved_due_date,
        currency_code=original.currency_code,
        exchange_rate=original.exchange_rate,
        exchange_rate_date=original.exchange_rate_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        sales_order_reference=original.sales_order_reference,
        project_reference=original.project_reference,
        payment_reference_auto=original.payment_reference_auto,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        reverse_charge=False,
        document_discount_rate=original.document_discount_rate,
        document_discount_amount=original.document_discount_amount,
        language=original.language,
        pdf_style=getattr(original, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
        supplements_document_pk=original.id,
    )
    # Refresh live customer details from Party just like create_draft() + issue()
    # do so fixing a missing address/orgnr on the customer card unblocks both
    # preview and execution (and removing one fails in preview, not mid-issue).
    if original.party is not None and original.party.company_id == company.id:
        _snapshot_buyer(prospective, original.party)
    prospective.lines = prospective_lines
    _snapshot_seller(prospective, company, on=resolved_issue_date)

    new_totals = totals(prospective)
    orig_totals = totals(original)
    remaining_to_pay = max(ZERO, new_totals.payable - already_paid)

    note_preview = _build_default_note(
        original=original,
        credit_number=next_credit_no,
        already_paid=already_paid,
        remaining_to_pay=remaining_to_pay,
        custom_note=note,
    )
    prospective.note = note_preview

    for finding in compliance.check(
        prospective,
        today=resolved_issue_date,
        peppol_setup_required=peppol_setup_required,
        seller_bank_account_ocr_enabled=chosen_bank_account_ocr_enabled(prospective, company),
        seller_bank_account_kid_config=chosen_bank_account_kid_config(prospective, company),
    ):
        if finding.severity is compliance.Severity.BLOKKERENDE:
            blocking.append(finding)
        else:
            warnings.append(finding)

    if already_paid > ZERO:
        warnings.append(
            compliance.Violation(
                rule="Kundereskontro",
                field="payments",
                message=(
                    f"kunden har allerede betalt "
                    f"{_format_money(already_paid, original.currency_code)} "
                    f"på faktura {original.document_number}. Innbetalingen overføres automatisk "
                    f"til ny faktura {next_invoice_no} slik at bare mva-differansen "
                    f"({_format_money(remaining_to_pay, original.currency_code)}) står åpen"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    return EtterfakturaPreview(
        original_document_id=original.id,
        original_document_number=original.document_number,
        original_issue_date=original.issue_date,
        buyer_name=prospective.buyer_name,
        currency_code=original.currency_code,
        original_gross_amount=orig_totals.payable,
        already_paid_amount=already_paid,
        already_paid_nok=already_paid_nok,
        payments_to_transfer_count=payments_count,
        next_credit_note_number=next_credit_no,
        next_invoice_number=next_invoice_no,
        issue_date=resolved_issue_date,
        due_date=resolved_due_date,
        new_net_total=new_totals.tax_exclusive,
        new_vat_total=new_totals.tax_total,
        new_gross_total=new_totals.payable,
        remaining_to_pay=remaining_to_pay,
        note_preview=note_preview,
        lines=tuple(line_previews),
        warnings=tuple(warnings),
        blocking=tuple(blocking),
    )


async def execute_etterfaktura(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    tax_code: str = "3",
    line_tax_codes: Mapping[int, str] | None = None,
    issue_date: date | None = None,
    due_date: date | None = None,
    note: str | None = None,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    peppol_setup_required: bool = False,
) -> EtterfakturaResult:
    """Atomically credit a 0 % invoice, issue its VAT replacement, and reallocate payments."""
    today_date = today or oslo_today()
    issued_at = now or utc_now()
    resolved_issue_date = _validate_issue_date(issue_date or today_date)

    # Pre-fetch Norges Bank FX rate and company logo OUTSIDE SalesDocument /
    # FinancialYear / DocumentSeries / Journal FOR UPDATE locks.
    _require_valid_document_pk(document_pk)
    pre_doc = await db.scalar(
        select(SalesDocument).where(
            SalesDocument.id == document_pk, SalesDocument.company_id == company.id
        )
    )
    if pre_doc is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    pre_fx_currency: str | None = None
    prefetched_fx: norgesbank.Rate | None = None
    if pre_doc.currency_code != "NOK" and pre_doc.exchange_rate_date is not None:
        pre_fx_currency = pre_doc.currency_code
        prefetched_fx = await prefetch_norgesbank_rate(
            db, currency_code=pre_fx_currency, on=resolved_issue_date
        )

    await release_db_before_io(db)
    pre_logo = await logo_service.load_logo(storage, company=company)

    uploaded_pdf_keys: list[str] = []
    try:
        refreshed_company = await db.scalar(
            select(Company)
            .where(Company.id == company.id)
            .options(selectinload(Company.bank_accounts))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if refreshed_company is not None:
            company = refreshed_company

        locked = await db.scalar(
            select(SalesDocument)
            .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise InvoiceNotFoundError("finner ikke fakturaen")

        if not vatstatus.registered_on(company, resolved_issue_date):
            raise NotVatRegisteredError(
                f"selskapet er ikke registrert i Merverdiavgiftsregisteret på "
                f"{_fmt_date(resolved_issue_date)}. Aktiver mva-registrering først"
            )

        preview = await preview_etterfaktura(
            db,
            company=company,
            document_pk=document_pk,
            tax_code=tax_code,
            line_tax_codes=line_tax_codes,
            issue_date=resolved_issue_date,
            due_date=due_date,
            note=note,
            today=today_date,
            peppol_setup_required=peppol_setup_required,
        )
        if not preview.can_proceed:
            raise InvoiceNotCompliantError(list(preview.blocking))

        original = await get_document(
            db, company=company, document_pk=document_pk, populate_existing=True
        )
        settlement = await faktura_payments.settlement_of(db, company=company, document=original)

        transfer_date: date | None = None
        already_paid = settlement.paid if settlement is not None else ZERO
        has_payments = settlement is not None and (
            settlement.paid > ZERO or settlement.paid_nok > ZERO
        )
        if has_payments and settlement is not None:
            latest_paid = (
                max(p.paid_on for p in settlement.payments) if settlement.payments else today_date
            )
            transfer_date = await _resolve_transfer_date(
                db,
                company=company,
                latest_paid_on=latest_paid,
                credit_note_date=today_date,
                today_date=today_date,
            )

        _validate_line_tax_codes(original, line_tax_codes)
        new_lines: list[LineInput] = []
        for line in original.lines:
            chosen_code = _resolve_line_tax_code(line, tax_code, line_tax_codes)
            income_account = _resolve_line_income_account(line, chosen_code)
            new_lines.append(
                LineInput(
                    description=line.description,
                    quantity=line.quantity,
                    unit_price=line.unit_price,
                    tax_code=chosen_code,
                    unit_code=line.unit_code,
                    discount_rate=line.discount_rate,
                    income_account_number=income_account,
                )
            )

        # Verify/auto-seed replacement invoice chart accounts (such as 3200 on
        # legacy companies, plus 8060/8160 FX gain/loss for foreign-currency
        # payment reallocation) BEFORE locking FinancialYear / DocumentSeries /
        # Journal(SALG) via credit_note(), preventing AB-BA lock inversion with
        # kontoplan.create_account (which locks all open FinancialYear rows
        # FOR SHARE in ascending order) and failing fast on inactive accounts
        # before allocating a credit note or uploading PDFs.
        needed_replacement_accounts = {RECEIVABLES_ACCOUNT, OUTPUT_VAT_ACCOUNT} | {
            line.income_account_number
            for line in new_lines
            if line.income_account_number is not None
        }
        await _accounts(db, company, needed_replacement_accounts, require_active=True)
        if has_payments and original.currency_code != "NOK":
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)

        # Canonical lock order: pre-lock all involved FinancialYear rows in ascending
        # year order (including transfer_date for prior-year payments) strictly BEFORE
        # credit_note() locks DocumentSeries / Journal(SALG).
        fy_dates = [today_date, resolved_issue_date]
        if transfer_date is not None:
            fy_dates.append(transfer_date)
        for fy_date in sorted(set(fy_dates)):
            await ledger_service.ensure_financial_year(db, company, fy_date.year, on=fy_date)

        credit_note_text = (
            f"Kreditering av faktura {original.document_number} for etterfakturering av mva"
            if (original.language or "nb") != "en"
            else (
                f"Credit note for invoice {original.document_number} for supplemental VAT invoicing"
            )
        )
        credit_doc = await credit_note(
            db,
            storage,
            company=company,
            document_pk=original.id,
            note=credit_note_text,
            user_id=user_id,
            today=today_date,
            now=issued_at,
            release_time_entries=False,
            preloaded_logo=pre_logo,
            uploaded_keys=uploaded_pdf_keys,
        )

        repl_exchange_rate = original.exchange_rate
        repl_exchange_rate_date = original.exchange_rate_date
        if (
            original.currency_code != "NOK"
            and original.exchange_rate_date is not None
            and original.currency_code == pre_fx_currency
            and prefetched_fx is not None
        ):
            repl_exchange_rate = prefetched_fx.kroner_per_unit
            repl_exchange_rate_date = prefetched_fx.quoted_on

        active_bank_account_pk = _active_bank_account_pk(original, company)

        replacement_draft = await create_draft(
            db,
            company=company,
            party_pk=original.party_id,
            buyer_name=None if original.party_id is not None else original.buyer_name,
            buyer_orgnr=None if original.party_id is not None else original.buyer_orgnr,
            buyer_address_line=(
                None if original.party_id is not None else original.buyer_address_line
            ),
            buyer_postal_code=(
                None if original.party_id is not None else original.buyer_postal_code
            ),
            buyer_city=None if original.party_id is not None else original.buyer_city,
            buyer_country=None if original.party_id is not None else original.buyer_country,
            buyer_is_business=original.buyer_is_business,
            issue_date=resolved_issue_date,
            delivery_date=original.delivery_date or original.issue_date,
            delivery_place=original.delivery_place,
            due_date=preview.due_date,
            buyer_reference=original.buyer_reference,
            order_reference=original.order_reference,
            inherit_party_reference=False,
            sales_order_reference=original.sales_order_reference,
            project_reference=original.project_reference,
            project_id=original.project_id,
            dimension_value_ids=original.get_dimension_value_ids(),
            require_active_project=False,
            payment_reference=(
                None if original.payment_reference_auto else original.payment_reference
            ),
            payment_reference_auto=original.payment_reference_auto,
            bank_account_pk=active_bank_account_pk,
            note=None,
            reverse_charge=False,
            document_discount_rate=original.document_discount_rate,
            document_discount_amount=original.document_discount_amount,
            language=original.language,
            pdf_style=getattr(original, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
            currency_code=original.currency_code,
            exchange_rate=repl_exchange_rate if original.currency_code != "NOK" else None,
            exchange_rate_date=repl_exchange_rate_date if original.currency_code != "NOK" else None,
            lines=new_lines,
            today=resolved_issue_date,
        )
        replacement_draft.supplements_document_pk = original.id
        draft_totals = totals(replacement_draft)
        actual_remaining_to_pay = max(ZERO, draft_totals.payable - already_paid)
        replacement_draft.note = _normalize_note(
            _build_default_note(
                original=original,
                credit_number=credit_doc.document_number or preview.next_credit_note_number,
                already_paid=already_paid,
                remaining_to_pay=actual_remaining_to_pay,
                custom_note=note,
            )
        )
        await db.flush()

        replacement = await issue(
            db,
            storage,
            company=company,
            document_pk=replacement_draft.id,
            user_id=user_id,
            today=resolved_issue_date,
            now=issued_at,
            peppol_setup_required=peppol_setup_required,
            preloaded_logo=pre_logo,
            preloaded_attachment_bytes={},
            uploaded_keys=uploaded_pdf_keys,
        )

        from myntos.domain.timer.entries import reassign_entries_for_redated_invoice

        await reassign_entries_for_redated_invoice(
            db,
            company_id=company.id,
            from_document_id=original.id,
            to_document_id=replacement.id,
            invoiced_at=replacement.issued_at,
        )

        transfer_voucher: Transaction | None = None
        transferred_amount = ZERO
        transferred_nok = ZERO
        if has_payments and transfer_date is not None and settlement is not None:
            (
                transfer_voucher,
                transferred_amount,
                transferred_nok,
            ) = await faktura_payments.transfer_payments_between_invoices(
                db,
                company=company,
                original=original,
                replacement=replacement,
                settlement=settlement,
                transfer_date=transfer_date,
                user_id=user_id,
                now=issued_at,
            )

        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_pdf_keys)
        raise

    return EtterfakturaResult(
        original=original,
        credit_note=credit_doc,
        replacement=replacement,
        payment_transfer_voucher=transfer_voucher,
        transferred_payment_amount=transferred_amount,
        transferred_payment_nok=transferred_nok,
    )
