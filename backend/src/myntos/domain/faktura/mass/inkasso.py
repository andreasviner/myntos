"""Debt-collection (inkasso) hand-off bundles in JSON and Norwegian CSV format."""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.formatting import filename_orgnr
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState, today_in_norway
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO

_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: str | None) -> str:
    """Protect Norwegian CSV exports against spreadsheet formula injection."""
    if not value:
        return ""
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    if cleaned and cleaned[0] in _FORMULA_PREFIXES:
        return f"'{cleaned}"
    return cleaned


def _norwegian_decimal(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):.2f}".replace(".", ",")


@dataclass(frozen=True)
class InkassoReminderHistoryItem:
    sequence_no: int
    kind: ReminderKind
    sent_date: date
    new_due_date: date
    fee_amount: Decimal
    interest_amount: Decimal


@dataclass(frozen=True)
class InkassoCase:
    document_id: int
    document_number: str
    issue_date: date | None
    due_date: date | None
    days_overdue: int
    currency_code: str
    payment_reference: str | None
    debtor_name: str
    debtor_orgnr: str | None
    debtor_address_line: str | None
    debtor_postal_code: str | None
    debtor_city: str | None
    debtor_country: str
    original_amount: Decimal
    paid_amount: Decimal
    remaining_principal: Decimal
    booked_fees: Decimal
    booked_interest: Decimal
    accrued_unbilled_interest: Decimal
    statutory_interest_rate_percent: Decimal
    total_claim_amount: Decimal
    has_inkassovarsel: bool
    inkassovarsel_sent_date: date | None
    inkassovarsel_deadline: date | None
    ready_for_inkasso: bool
    warnings: tuple[str, ...]
    reminders: tuple[InkassoReminderHistoryItem, ...]


@dataclass(frozen=True)
class InkassoExportBundle:
    company_id: int
    exported_at: datetime
    as_of_date: date
    creditor_name: str
    creditor_orgnr: str | None
    creditor_bank_account: str | None
    creditor_iban: str | None
    total_principal: Decimal
    total_fees: Decimal
    total_interest: Decimal
    total_claim: Decimal
    cases: tuple[InkassoCase, ...]
    csv_filename: str
    csv_content: str


async def build_inkasso_export_bundle(
    db: AsyncSession,
    *,
    company: Company,
    document_ids: Sequence[int] | None = None,
    today: date | None = None,
) -> InkassoExportBundle:
    """Build a structured JSON + Norwegian semicolon CSV hand-off package for
    debt-collection agencies (Kravia, Kredinor, Intrum, Svea).

    Validates company ownership for every requested ``document_id`` (raising 404
    for another company's document) and checks inkassoloven §§ 9-10 readiness.
    """
    as_of = today or today_in_norway()
    documents: list[SalesDocument] = []
    if document_ids:
        for doc_id in dict.fromkeys(document_ids):
            doc = await faktura_service.get_document(db, company=company, document_pk=doc_id)
            documents.append(doc)
    else:
        documents = list(
            await db.scalars(
                select(SalesDocument)
                .options(selectinload(SalesDocument.lines), selectinload(SalesDocument.party))
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.due_date.is_not(None),
                    SalesDocument.due_date < as_of,
                )
                .order_by(SalesDocument.due_date.asc(), SalesDocument.id.asc())
            )
        )

    settlement_map = await payment_service.settlements(db, company=company, documents=documents)
    reminders_by_doc = await reminder_service._load_reminders_batch(
        db, company=company, document_pks=[doc.id for doc in documents]
    )
    cases: list[InkassoCase] = []

    for doc in documents:
        if not doc.is_issued or doc.is_credit_note:
            continue
        settlement = settlement_map.get(doc.id)
        if settlement is None or settlement.outstanding <= ZERO:
            continue
        if settlement.state not in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            continue

        inv_total = invoice_totals(doc).payable
        principal = reminder_service._remaining_principal(inv_total, settlement)
        records = reminders_by_doc.get(doc.id, [])
        active_records = [rec for rec in records if not rec.voucher_reversed]

        booked_fees = sum((rec.reminder.fee_amount for rec in active_records), start=ZERO)
        booked_interest = sum((rec.reminder.interest_amount for rec in active_records), start=ZERO)
        last_interest_date = max(
            (
                rec.reminder.sent_date
                for rec in active_records
                if rec.reminder.interest_amount > ZERO
            ),
            default=None,
        )

        days_overdue = (as_of - doc.due_date).days if doc.due_date is not None else 0
        if doc.due_date is not None and days_overdue > 0:
            base_date = (
                max(doc.due_date, last_interest_date)
                if last_interest_date is not None
                else doc.due_date
            )
            accrued_interest, _, eff_rate, _ = reminder_service.calculate_default_interest(
                principal,
                interest_from=base_date + timedelta(days=1),
                through=as_of,
            )
        else:
            eff_rate, _ = reminder_service.statutory_interest_rate_on(as_of)
            accrued_interest = ZERO

        inkasso_notices = [
            rec.reminder for rec in records if rec.reminder.kind is ReminderKind.INKASSOVARSEL
        ]
        latest_inkasso = inkasso_notices[-1] if inkasso_notices else None
        has_inkassovarsel = latest_inkasso is not None
        inkasso_deadline = latest_inkasso.new_due_date if latest_inkasso is not None else None
        inkasso_sent = latest_inkasso.sent_date if latest_inkasso is not None else None

        warnings: list[str] = []
        if not has_inkassovarsel:
            warnings.append(
                "Mangler sendt inkassovarsel (inkassoloven § 9). "
                "Send inkassovarsel med minst 14 dagers betalingsfrist før "
                "oversendelse til inkasso."
            )
        elif inkasso_deadline is not None and as_of <= inkasso_deadline:
            warnings.append(
                f"Betalingsfristen på inkassovarselet ({inkasso_deadline.isoformat()}) "
                "har ikke utløpt ennå (inkassoloven § 10)."
            )

        ready = has_inkassovarsel and (inkasso_deadline is not None and as_of > inkasso_deadline)
        total_claim = settlement.outstanding + accrued_interest

        cases.append(
            InkassoCase(
                document_id=doc.id,
                document_number=doc.document_number or str(doc.id),
                issue_date=doc.issue_date,
                due_date=doc.due_date,
                days_overdue=max(0, days_overdue),
                currency_code=(doc.currency_code or "NOK").upper(),
                payment_reference=doc.payment_reference,
                debtor_name=doc.buyer_name,
                debtor_orgnr=doc.buyer_orgnr,
                debtor_address_line=doc.buyer_address_line,
                debtor_postal_code=doc.buyer_postal_code,
                debtor_city=doc.buyer_city,
                debtor_country=doc.buyer_country,
                original_amount=inv_total,
                paid_amount=settlement.paid,
                remaining_principal=principal,
                booked_fees=booked_fees,
                booked_interest=booked_interest,
                accrued_unbilled_interest=accrued_interest,
                statutory_interest_rate_percent=(eff_rate * Decimal("100")).quantize(
                    Decimal("0.01")
                ),
                total_claim_amount=total_claim,
                has_inkassovarsel=has_inkassovarsel,
                inkassovarsel_sent_date=inkasso_sent,
                inkassovarsel_deadline=inkasso_deadline,
                ready_for_inkasso=ready,
                warnings=tuple(warnings),
                reminders=tuple(
                    InkassoReminderHistoryItem(
                        sequence_no=rec.reminder.sequence_no,
                        kind=rec.reminder.kind,
                        sent_date=rec.reminder.sent_date,
                        new_due_date=rec.reminder.new_due_date,
                        fee_amount=rec.reminder.fee_amount,
                        interest_amount=rec.reminder.interest_amount,
                    )
                    for rec in records
                ),
            )
        )

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Norwegian Excel / inkasso portal compatibility
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        [
            "Fakturanr",
            "Kundenavn",
            "OrgNr",
            "Adresse",
            "Postnr",
            "Poststed",
            "Land",
            "Fakturadato",
            "Forfallsdato",
            "DagerForfalt",
            "Valuta",
            "KID",
            "OpprinneligBelop",
            "Innbetalt",
            "RestHovedstol",
            "PaloptePurregebyr",
            "PalopteRenter",
            "PaloptIkkeFakturertRente",
            "TotaltKrav",
            "InkassovarselSendt",
            "InkassovarselFrist",
            "KlarForInkasso",
            "Merknad",
        ]
    )
    for case in cases:
        writer.writerow(
            [
                _csv_safe(case.document_number),
                _csv_safe(case.debtor_name),
                _csv_safe(case.debtor_orgnr),
                _csv_safe(case.debtor_address_line),
                _csv_safe(case.debtor_postal_code),
                _csv_safe(case.debtor_city),
                _csv_safe(case.debtor_country),
                case.issue_date.isoformat() if case.issue_date else "",
                case.due_date.isoformat() if case.due_date else "",
                str(case.days_overdue),
                case.currency_code,
                _csv_safe(case.payment_reference),
                _norwegian_decimal(case.original_amount),
                _norwegian_decimal(case.paid_amount),
                _norwegian_decimal(case.remaining_principal),
                _norwegian_decimal(case.booked_fees),
                _norwegian_decimal(case.booked_interest),
                _norwegian_decimal(case.accrued_unbilled_interest),
                _norwegian_decimal(case.total_claim_amount),
                case.inkassovarsel_sent_date.isoformat() if case.inkassovarsel_sent_date else "",
                case.inkassovarsel_deadline.isoformat() if case.inkassovarsel_deadline else "",
                "Ja" if case.ready_for_inkasso else "Nei",
                _csv_safe(" | ".join(case.warnings)),
            ]
        )

    primary_bank = company.primary_bank_account
    return InkassoExportBundle(
        company_id=company.id,
        exported_at=utc_now(),
        as_of_date=as_of,
        creditor_name=company.name,
        creditor_orgnr=company.orgnr,
        creditor_bank_account=primary_bank.account if primary_bank else None,
        creditor_iban=primary_bank.iban if primary_bank else None,
        total_principal=sum((c.remaining_principal for c in cases), start=ZERO),
        total_fees=sum((c.booked_fees for c in cases), start=ZERO),
        total_interest=sum(
            (c.booked_interest + c.accrued_unbilled_interest for c in cases), start=ZERO
        ),
        total_claim=sum((c.total_claim_amount for c in cases), start=ZERO),
        cases=tuple(cases),
        csv_filename=(
            f"inkasso-oversendelse-{filename_orgnr(company.orgnr, company.id)}-"
            f"{as_of.isoformat()}.csv"
        ),
        csv_content=buf.getvalue(),
    )
