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

from myntos.core.clock import oslo_today, utc_now
from myntos.core.i18n import is_english
from myntos.domain.faktura import compliance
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
    get_document,
)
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
    _snapshot_seller,
    _validate_issue_date,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
)
from myntos.domain.faktura.totals import line_net, totals
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.errors import InvalidAdjustmentError, NotVatRegisteredError
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage

#: Taxable output VAT codes allowed as the invoice-level default for etterfakturering.
ETTERFAKTURA_TAX_CODES: frozenset[str] = frozenset({"3", "31", "33", "32"})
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
    # Preserve exempt (unntatt, 3200-3299 / code 6) and zero-rated/export lines
    # automatically on mixed invoices unless the caller overrides them explicitly.
    acc = str(line.income_account_number or "")
    if line.tax_code == "6" or ("3200" <= acc < "3300"):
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
    existing_supplement = await db.scalar(
        select(SalesDocument.document_number)
        .where(
            SalesDocument.company_id == company.id,
            SalesDocument.supplements_document_pk == original.id,
        )
        .limit(1)
    )
    if existing_supplement is not None:
        raise InvalidAdjustmentError(
            f"faktura {original.document_number} er allerede etterfakturert "
            f"(faktura {existing_supplement})"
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
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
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

    prospective_lines: list[SalesDocumentLine] = []
    line_previews: list[EtterfakturaLinePreview] = []
    has_taxable_line = False
    for line in original.lines:
        chosen_code = _resolve_line_tax_code(line, tax_code, line_tax_codes)
        if chosen_code in ETTERFAKTURA_TAX_CODES:
            has_taxable_line = True
        rate = await _rate_for(db, company, chosen_code, resolved_issue_date)
        option = SALES_TAX_OPTIONS_BY_CODE[chosen_code]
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
                income_account_number=option.income_account,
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
        bank_account_id=original.bank_account_id,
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
        buyer_name=original.buyer_name,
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
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")

    today_date = today or oslo_today()
    issued_at = now or utc_now()
    resolved_issue_date = _validate_issue_date(issue_date or today_date)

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

    original = await get_document(db, company=company, document_pk=document_pk)
    settlement = await faktura_payments.settlement_of(db, company=company, document=original)

    # Pre-check financial years and period locks before allocating any document numbers.
    await ledger_service.ensure_financial_year(db, company, today_date.year, on=today_date)
    await ledger_service.ensure_financial_year(
        db, company, resolved_issue_date.year, on=resolved_issue_date
    )

    transfer_date: date | None = None
    already_paid = settlement.paid if settlement is not None else ZERO
    has_payments = settlement is not None and (settlement.paid > ZERO or settlement.paid_nok > ZERO)
    if has_payments and settlement is not None:
        latest_paid = max(p.paid_on for p in settlement.payments)
        transfer_date = await _resolve_transfer_date(
            db,
            company=company,
            latest_paid_on=latest_paid,
            credit_note_date=today_date,
            today_date=today_date,
        )
        if transfer_date is None:
            await ledger_service.ensure_financial_year(db, company, today_date.year, on=today_date)

    credit_note_text = (
        f"Kreditering av faktura {original.document_number} for etterfakturering av mva"
        if (original.language or "nb") != "en"
        else f"Credit note for invoice {original.document_number} for supplemental VAT invoicing"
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
    )

    final_note = _normalize_note(
        _build_default_note(
            original=original,
            credit_number=credit_doc.document_number or preview.next_credit_note_number,
            already_paid=already_paid,
            remaining_to_pay=preview.remaining_to_pay,
            custom_note=note,
        )
    )

    repl_exchange_rate = original.exchange_rate
    repl_exchange_rate_date = original.exchange_rate_date
    if original.currency_code != "NOK" and original.exchange_rate_date is not None:
        try:
            fetched = await norgesbank.rate_for(original.currency_code, on=resolved_issue_date)
        except norgesbank.RateUnavailableError:
            pass
        else:
            repl_exchange_rate = fetched.kroner_per_unit
            repl_exchange_rate_date = fetched.quoted_on

    active_bank_account_pk = (
        original.bank_account_id
        if original.bank_account_id is not None
        and any(acc.id == original.bank_account_id for acc in company.bank_accounts)
        else None
    )

    new_lines: list[LineInput] = []
    for line in original.lines:
        chosen_code = _resolve_line_tax_code(line, tax_code, line_tax_codes)
        option = SALES_TAX_OPTIONS_BY_CODE[chosen_code]
        new_lines.append(
            LineInput(
                description=line.description,
                quantity=line.quantity,
                unit_price=line.unit_price,
                tax_code=chosen_code,
                unit_code=line.unit_code,
                discount_rate=line.discount_rate,
                income_account_number=option.income_account,
            )
        )

    replacement_draft = await create_draft(
        db,
        company=company,
        party_pk=original.party_id,
        buyer_name=None if original.party_id is not None else original.buyer_name,
        buyer_orgnr=None if original.party_id is not None else original.buyer_orgnr,
        buyer_address_line=None if original.party_id is not None else original.buyer_address_line,
        buyer_postal_code=None if original.party_id is not None else original.buyer_postal_code,
        buyer_city=None if original.party_id is not None else original.buyer_city,
        buyer_country=None if original.party_id is not None else original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        issue_date=resolved_issue_date,
        delivery_date=original.delivery_date or original.issue_date,
        delivery_place=original.delivery_place,
        due_date=preview.due_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        sales_order_reference=original.sales_order_reference,
        project_reference=original.project_reference,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        payment_reference_auto=original.payment_reference_auto,
        bank_account_pk=active_bank_account_pk,
        note=final_note,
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
    return EtterfakturaResult(
        original=original,
        credit_note=credit_doc,
        replacement=replacement,
        payment_transfer_voucher=transfer_voucher,
        transferred_payment_amount=transferred_amount,
        transferred_payment_nok=transferred_nok,
    )
