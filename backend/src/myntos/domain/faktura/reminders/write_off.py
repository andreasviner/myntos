"""Bad-debt write-off (tap på fordring, konto 7830, merverdiavgiftsloven § 4-7)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura.errors import InvalidWriteOffError, InvoiceNotWritableOffError
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.service import _sales_journal, _voucher_number, get_document
from myntos.domain.faktura.service._common import _require_valid_document_pk
from myntos.domain.faktura.totals import totals
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_ACCOUNT,
    BAD_DEBT_VOUCHER_TYPE,
    INPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.models import Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.vatstatus import registered_on
from myntos.domain.mva.codes import Spesifikasjon

from .eligibility import _remaining_principal, _require_active_accounts
from .rates import (
    _DESCRIPTION_LENGTH,
    _MAX_REASON_LENGTH,
    _OUTPUT_TO_INPUT_VAT_CODE,
    WriteOffResult,
    WriteOffVatLine,
)
from .service import _pkg_today_in_norway


def _group_invoice_gross(
    document: SalesDocument,
) -> list[tuple[str, VatCategory, Decimal, Decimal, Decimal]]:
    """Group an invoice's discount-adjusted VAT buckets matching ``totals(document).subtotals``.

    Uses ``totals(document).subtotals`` so document-level percentage or fixed
    discounts are reflected to the exact øre, preventing ``UnbalancedEntryError``
    when writing off discounted invoices. Returns tuples of
    ``(tax_code, category, rate, orig_net, orig_vat)`` sorted deterministically.
    """
    code_by_bucket: dict[tuple[str, Decimal], str] = {}
    for line in document.lines:
        treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        code_by_bucket.setdefault((treatment.category.value, rate), line.tax_code)

    result: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]] = []
    for sub in totals(document).subtotals:
        tax_code = code_by_bucket.get((sub.category.value, sub.rate), "0")
        result.append((tax_code, sub.category, sub.rate, sub.taxable_amount, sub.tax_amount))
    return result


def _subtract_credit_note_groups(
    groups: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]],
    credit_notes: list[SalesDocument],
) -> list[tuple[str, VatCategory, Decimal, Decimal, Decimal]]:
    """Subtract issued credit-note VAT buckets so partially credited invoices
    never reclaim output VAT that was already refunded via a credit note.
    """
    if not credit_notes:
        return groups
    credited: dict[tuple[VatCategory, Decimal], tuple[Decimal, Decimal]] = {}
    for cn in credit_notes:
        for _, cat, rate, cn_net, cn_vat in _group_invoice_gross(cn):
            prev_net, prev_vat = credited.get((cat, rate), (ZERO, ZERO))
            credited[(cat, rate)] = (prev_net + cn_net, prev_vat + cn_vat)

    remaining: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]] = []
    for tax_code, cat, rate, orig_net, orig_vat in groups:
        cn_net, cn_vat = credited.get((cat, rate), (ZERO, ZERO))
        rem_net = max(ZERO, orig_net - cn_net)
        rem_vat = max(ZERO, orig_vat - cn_vat)
        if rem_net + rem_vat > ZERO:
            remaining.append((tax_code, cat, rate, rem_net, rem_vat))
    return remaining


async def write_off_invoice(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    written_off_on: date | None = None,
    reclaim_vat: bool = True,
    reason: str | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> WriteOffResult:
    """Write off the remaining open receivable on an issued invoice (tap på fordring).

    Posts an immutable balanced voucher in ``SALG`` (``voucher_type = 'tap_pa_fordring'``):
    - Credits ``1500 Kundefordringer`` for the full open receivable (with ``party`` and
      ``settles_document_pk`` so the invoice moves to ``tapsfort`` and drops out of open
      kundespesifikasjon items).
    - Debits ``7830 Tap på fordringer`` for the net loss.
    - When ``reclaim_vat=True`` and the company is VAT-registered on ``written_off_on``,
      reclaims proportional output VAT on ``2710 Inngående mva`` and marks each
      standard-rated ``7830`` basis line with ``vat_specification = 'tapPåKrav'`` and
      deduction code 1/11/12/13 (mval § 4-7) so the MVA-melding picks it up directly
      without a separate adjustment on ``/mva-justeringer/``.
    - Reminder fees and default interest never carried VAT and are always booked
      in full to ``7830`` without a tax code.
    """
    now_date = today or _pkg_today_in_norway()
    effective_date = written_off_on or now_date
    cleaned_reason = strip_illegal_xml_chars(reason).strip() or None if reason else None
    if cleaned_reason and len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidWriteOffError(
            f"begrunnelsen kan ikke være lengre enn {_MAX_REASON_LENGTH} tegn"
        )

    _require_valid_document_pk(document_pk)
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    if document.is_credit_note:
        raise InvoiceNotWritableOffError("en kreditnota kan ikke tapsføres")
    if not document.is_issued:
        raise InvoiceNotWritableOffError(
            "fakturaen er et utkast og har ingen bokført kundefordring å tapsføre"
        )
    if effective_date > now_date:
        raise InvalidWriteOffError(
            f"datoen {effective_date:%d.%m.%Y} er fram i tid. Velg dagens dato eller tidligere"
        )
    if document.issue_date is not None and effective_date < document.issue_date:
        raise InvalidWriteOffError(
            f"tapsføringsdatoen ({effective_date:%d.%m.%Y}) kan ikke være før "
            f"fakturadatoen ({document.issue_date:%d.%m.%Y})"
        )

    if document.currency_code != "NOK":
        raise InvoiceNotWritableOffError(
            f"automatisk tapsføring støttes foreløpig bare for fakturaer i NOK "
            f"(faktura {document.document_number} er i {document.currency_code})"
        )
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    assert settlement is not None  # noqa: S101 - issued faktura always has a settlement
    if settlement.state is PaymentState.KREDITERT:
        raise InvoiceNotWritableOffError(
            f"faktura {document.document_number} er kreditert og kan ikke tapsføres"
        )
    if settlement.state is PaymentState.TAPSFORT or settlement.written_off > ZERO:
        raise InvoiceNotWritableOffError(f"faktura {document.document_number} er allerede tapsført")
    if settlement.state is PaymentState.BETALT or settlement.outstanding <= ZERO:
        raise InvoiceNotWritableOffError(
            f"faktura {document.document_number} er allerede betalt og har intet utestående beløp"
        )

    # Auto-seed 7830 BEFORE locking ``effective_date.year``:
    # ``kontoplan.create_account`` locks all open ``FinancialYear`` rows FOR
    # SHARE in ascending order, so seeding first prevents AB-BA deadlocks with
    # concurrent ``close_year`` / multi-year FOR UPDATE locks.
    await kontoplan.ensure_seeded_account(db, company=company, number=BAD_DEBT_ACCOUNT)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, effective_date.year, on=effective_date
    )

    invoice_total = totals(document).payable
    outstanding = settlement.outstanding
    principal_loss = _remaining_principal(invoice_total, settlement)
    charges_loss = outstanding - principal_loss

    should_reclaim_vat = reclaim_vat and registered_on(company, effective_date)

    # Allocate principal_loss across the invoice's uncredited VAT groups. When
    # the entire uncredited principal is unpaid, use exact remaining net and VAT
    # to avoid rounding drift; when partially paid, allocate proportionally.
    issued_credit_notes = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk == document.id,
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
        )
    )
    orig_total_vat = totals(document).tax_total
    cn_total_vat = sum((totals(cn).tax_total for cn in issued_credit_notes), start=ZERO)
    remaining_vat_budget = max(ZERO, orig_total_vat - cn_total_vat)
    groups = _subtract_credit_note_groups(_group_invoice_gross(document), issued_credit_notes)
    uncredited_total = sum((net + vat for _, _, _, net, vat in groups), start=ZERO)
    vat_entries: list[WriteOffVatLine] = []
    non_vat_loss = charges_loss

    if principal_loss > ZERO and groups and uncredited_total > ZERO:
        exact_full_invoice = principal_loss == uncredited_total
        allocated_gross_total = ZERO
        group_allocations: list[tuple[str, VatCategory, Decimal, Decimal, Decimal, Decimal]] = []
        for idx, (tax_code, category, rate, orig_net, orig_vat) in enumerate(groups):
            orig_gross = orig_net + orig_vat
            if exact_full_invoice:
                share_gross = orig_gross
            elif idx == len(groups) - 1:
                share_gross = max(ZERO, principal_loss - allocated_gross_total)
            else:
                remaining_to_allocate = max(ZERO, principal_loss - allocated_gross_total)
                share_gross = min(
                    remaining_to_allocate,
                    quantize_money(principal_loss * orig_gross / uncredited_total),
                )
            allocated_gross_total += share_gross
            group_allocations.append((tax_code, category, rate, orig_net, orig_vat, share_gross))

        for tax_code, category, rate, orig_net, orig_vat, share_gross in group_allocations:
            if share_gross <= ZERO:
                continue
            input_code = _OUTPUT_TO_INPUT_VAT_CODE.get(tax_code)
            if (
                should_reclaim_vat
                and category is VatCategory.STANDARD
                and input_code is not None
                and rate > ZERO
            ):
                excess_non_vat = ZERO
                max_bucket_vat = min(orig_vat, remaining_vat_budget)
                if exact_full_invoice and orig_vat <= max_bucket_vat:
                    net_part, vat_part = orig_net, orig_vat
                else:
                    net_part, vat_part = posting.split_gross(share_gross, rate)
                    if vat_part > max_bucket_vat:
                        # Never reclaim more output VAT via tapPåKrav than remains
                        # uncredited on the invoice (merverdiavgiftsloven § 4-7),
                        # including when partial credit notes used another VAT rate;
                        # route any excess gross whose VAT was already refunded by
                        # partial credit notes to non_vat_loss on 7830.
                        vat_part = max_bucket_vat
                        if vat_part > ZERO:
                            net_part = min(
                                share_gross - vat_part,
                                quantize_money(vat_part / rate),
                            )
                            excess_non_vat = share_gross - vat_part - net_part
                        else:
                            net_part = ZERO
                # A 7830 tapPåKrav basis line must carry a positive debit; partial
                # credit notes can leave 1-øre VAT rounding dust with rem_net == 0.00,
                # which must book to non_vat_loss rather than failing PostingError.
                if vat_part > ZERO and net_part > ZERO:
                    vat_entries.append(
                        WriteOffVatLine(
                            input_tax_code=input_code,
                            rate=rate,
                            net_amount=net_part,
                            vat_amount=vat_part,
                        )
                    )
                    remaining_vat_budget -= vat_part
                    non_vat_loss += excess_non_vat
                else:
                    non_vat_loss += share_gross
            else:
                non_vat_loss += share_gross
    elif principal_loss > ZERO:
        non_vat_loss += principal_loss

    total_vat_reclaimed = sum((entry.vat_amount for entry in vat_entries), start=ZERO)
    total_net_loss = sum((entry.net_amount for entry in vat_entries), start=ZERO) + non_vat_loss

    needed_accounts = {RECEIVABLES_ACCOUNT, BAD_DEBT_ACCOUNT}
    if total_vat_reclaimed > ZERO:
        needed_accounts.add(INPUT_VAT_ACCOUNT)
    accounts = await _require_active_accounts(db, company, needed_accounts)

    doc_no = document.document_number or str(document.id)
    base_desc = f"Tap på fordring, faktura {doc_no}, {document.buyer_name}"
    if cleaned_reason:
        description = f"{base_desc} ({cleaned_reason})"[:_DESCRIPTION_LENGTH]
    else:
        description = base_desc[:_DESCRIPTION_LENGTH]

    lines: list[TransactionLine] = []
    record_idx = 1

    for entry in vat_entries:
        input_tax = await ledger_service._resolve_tax_code(db, company, entry.input_tax_code)
        loss_line = TransactionLine(
            record_id=str(record_idx),
            account=accounts[BAD_DEBT_ACCOUNT],
            description=description,
            debit=entry.net_amount,
            credit=ZERO,
        )
        posting.set_tax_information(
            loss_line,
            tax_code=input_tax,
            rate=entry.rate,
            basis=entry.net_amount,
            amount=entry.vat_amount,
        )
        loss_line.vat_specification = Spesifikasjon.TAP_PAA_KRAV.value
        lines.append(loss_line)
        record_idx += 1

    if non_vat_loss > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(record_idx),
                account=accounts[BAD_DEBT_ACCOUNT],
                description=description,
                debit=non_vat_loss,
                credit=ZERO,
            )
        )
        record_idx += 1

    if total_vat_reclaimed > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(record_idx),
                account=accounts[INPUT_VAT_ACCOUNT],
                description=f"Tilbakeføring mva tap på krav, faktura {doc_no}",
                debit=total_vat_reclaimed,
                credit=ZERO,
            )
        )
        record_idx += 1

    lines.append(
        TransactionLine(
            record_id=str(record_idx),
            account=accounts[RECEIVABLES_ACCOUNT],
            party=document.party,
            settles_document_pk=document.id,
            description=description,
            debit=ZERO,
            credit=outstanding,
        )
    )

    journal = await _sales_journal(db, company)
    voucher_no = await _voucher_number(db, journal, financial_year.year)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=effective_date.month,
        transaction_date=effective_date,
        gl_posting_date=effective_date,
        description=description,
        source_document_id=document.document_number,
        voucher_type=BAD_DEBT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
        lines=lines,
    )
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    if cleaned_reason:
        db.add(
            VoucherExplanation(
                company_id=company.id,
                transaction_pk=transaction.id,
                text=cleaned_reason,
            )
        )
        await db.flush()

    return WriteOffResult(
        document=document,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        written_off_on=effective_date,
        gross_written_off=outstanding,
        net_loss=total_net_loss,
        vat_reclaimed=total_vat_reclaimed,
        vat_lines=tuple(vat_entries),
        payment_state=PaymentState.TAPSFORT,
    )
