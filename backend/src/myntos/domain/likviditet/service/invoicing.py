"""Open customer invoices, supplier invoices, and recurring template events."""

from __future__ import annotations

import sys
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger.models import Company, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.likviditet.recurring import _recurring_payable_nok
from myntos.domain.likviditet.service.types import (
    _MAX_RECURRING_STEPS,
    CATEGORY_LABELS,
    CashForecastEvent,
    ForecastCategory,
    _kroner,
)


async def _customer_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect open issued sales invoices (NOK and foreign currency)."""
    issued = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
            )
            .order_by(SalesDocument.due_date, SalesDocument.id)
        )
    )
    if not issued:
        return [], []

    settled = await faktura_payments.settlements(db, company=company, documents=issued)
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    for doc in issued:
        st = settled.get(doc.id)
        if st is None or st.state not in (PaymentState.UBETALT, PaymentState.DELVIS_BETALT):
            continue
        remaining_nok = quantize_money(st.outstanding_nok)
        if remaining_nok <= ZERO:
            continue

        due = doc.due_date or doc.issue_date or as_of
        if due > horizon_end:
            continue

        currency_note: str | None = None
        if doc.currency_code != "NOK":
            rate = faktura_totals.effective_exchange_rate(doc)
            rate_str = (
                f" (kurs {format(rate.normalize(), 'f').replace('.', ',')})"
                if rate is not None
                else ""
            )
            currency_note = f"{doc.currency_code} {_kroner(st.outstanding)}{rate_str}"

        is_overdue = due < as_of
        doc_no = doc.document_number or str(doc.id)
        event = CashForecastEvent(
            event_date=due,
            category=ForecastCategory.KUNDEFORDRING,
            category_label=CATEGORY_LABELS[ForecastCategory.KUNDEFORDRING],
            description=f"Faktura {doc_no}, {doc.buyer_name}",
            counterparty=doc.buyer_name,
            reference=doc_no,
            amount=remaining_nok,
            is_projected=False,
            is_overdue=is_overdue,
            source_route="/faktura/",
            source_id=doc.id,
            currency_note=currency_note,
        )
        if is_overdue:
            overdue.append(event)
        else:
            upcoming.append(event)

    return upcoming, overdue


async def _supplier_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Collect open supplier invoices (outflows) and supplier credit notes (inflows)."""
    invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(SupplierInvoice.company_id == company.id)
            .order_by(SupplierInvoice.due_date, SupplierInvoice.id)
        )
    )
    if not invoices:
        return [], []

    settled = await leverandor_service.settlements(
        db, company=company, invoices=invoices, today=as_of
    )
    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    for inv in invoices:
        st = settled.get(inv.id)
        if st is None or st.payment_state is SupplierPaymentState.REVERSERT:
            continue
        outstanding = quantize_money(st.outstanding)
        if outstanding <= ZERO:
            continue
        if inv.due_date > horizon_end:
            continue

        party_name = inv.party.name if inv.party is not None else "Leverandør"
        signed = outstanding if inv.is_credit_note else -outstanding
        prefix = "Leverandørkreditnota" if inv.is_credit_note else "Leverandørfaktura"
        is_overdue = inv.due_date < as_of
        event = CashForecastEvent(
            event_date=inv.due_date,
            category=ForecastCategory.LEVERANDORGJELD,
            category_label=CATEGORY_LABELS[ForecastCategory.LEVERANDORGJELD],
            description=f"{prefix} {inv.invoice_number}, {party_name}",
            counterparty=party_name,
            reference=inv.invoice_number,
            amount=signed,
            is_projected=False,
            is_overdue=is_overdue,
            source_route="/leverandorfaktura/",
            source_id=inv.id,
        )
        if is_overdue:
            overdue.append(event)
        else:
            upcoming.append(event)

    return upcoming, overdue


async def _recurring_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> list[CashForecastEvent]:
    """Project cash inflows from active recurring invoice templates within the horizon."""
    templates = await recurring_service.list_recurring(db, company=company, active_only=True)
    if not templates:
        return []

    tax_codes = {
        tc.code: tc
        for tc in await db.scalars(
            select(TaxCode)
            .options(selectinload(TaxCode.rates))
            .where(TaxCode.company_id == company.id)
        )
    }

    pkg = sys.modules.get("myntos.domain.likviditet.service")
    recurring_payable_fn = getattr(pkg, "_recurring_payable_nok", _recurring_payable_nok)

    events: list[CashForecastEvent] = []
    for template in templates:
        parsed_lines = recurring_service.parse_lines(template.lines_json)
        terms_days = (
            template.payment_terms_days
            if template.payment_terms_days is not None
            else DEFAULT_PAYMENT_TERM_DAYS
        )
        party_name = template.party.name if template.party is not None else None
        issue_dt = template.next_issue_date

        for _ in range(_MAX_RECURRING_STEPS):
            if template.end_date is not None and issue_dt > template.end_date:
                break
            expected_dt = issue_dt + timedelta(days=terms_days)
            if expected_dt > horizon_end:
                break
            if expected_dt >= as_of:
                amount = recurring_payable_fn(company, template, parsed_lines, tax_codes, issue_dt)
                if amount > ZERO:
                    events.append(
                        CashForecastEvent(
                            event_date=expected_dt,
                            category=ForecastCategory.FAST_FAKTURA,
                            category_label=CATEGORY_LABELS[ForecastCategory.FAST_FAKTURA],
                            description=(
                                f"Fast faktura: {template.title} "
                                f"(fakturadato {issue_dt.strftime('%d.%m.%Y')})"
                            ),
                            counterparty=party_name,
                            reference=template.title,
                            amount=amount,
                            is_projected=True,
                            is_overdue=False,
                            source_route="/faktura/",
                            source_id=template.id,
                        )
                    )
            next_dt = recurring_service.advance_date(issue_dt, template.interval)
            if next_dt <= issue_dt:  # pragma: no cover - defensive guard
                break
            issue_dt = next_dt

    return events
