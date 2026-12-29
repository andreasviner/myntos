"""Open customer invoices, supplier invoices, and recurring template events."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from decimal import Decimal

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
    RecurringInvoice,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.service.validation import prefetch_norgesbank_rate
from myntos.domain.ledger.models import Company, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.likviditet.recurring import (
    _recurring_payable_in_currency,
    _recurring_payable_nok,
)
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
        remaining_nok = quantize_money(st.outstanding_nok)
        if remaining_nok <= ZERO:
            continue
        if inv.due_date > horizon_end:
            continue

        currency_note: str | None = None
        currency_code = (inv.currency or "NOK").strip().upper()
        if currency_code != "NOK":
            rate = inv.exchange_rate
            rate_str = (
                f" (kurs {format(rate.normalize(), 'f').replace('.', ',')})"
                if rate is not None and rate > ZERO
                else ""
            )
            currency_note = f"{currency_code} {_kroner(st.outstanding)}{rate_str}"

        party_name = inv.party.name if inv.party is not None else "Leverandør"
        signed = remaining_nok if inv.is_credit_note else -remaining_nok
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
            currency_note=currency_note,
        )
        if is_overdue:
            overdue.append(event)
        else:
            upcoming.append(event)

    return upcoming, overdue


async def _resolve_recurring_fx_rates(
    db: AsyncSession,
    company: Company,
    templates: list[RecurringInvoice],
    *,
    as_of: date,
) -> tuple[dict[str, Decimal], dict[int, Decimal]]:
    """Resolve NOK exchange rates for foreign-currency recurring templates.

    Tries Norges Bank midkurs for ``as_of`` (safely releasing idle read DB
    transactions before HTTP), then falls back to the company's most recent
    locked invoice exchange rate in the database for any currency still missing.
    """
    foreign_currencies = sorted(
        {ccy for tpl in templates if (ccy := (tpl.currency_code or "NOK").strip().upper()) != "NOK"}
    )
    if not foreign_currencies:
        return {}, {}

    rates_by_ccy: dict[str, Decimal] = {}
    for ccy in foreign_currencies:
        fetched = await prefetch_norgesbank_rate(db, currency_code=ccy, on=as_of)
        if fetched is not None and fetched.kroner_per_unit > ZERO:
            rates_by_ccy[ccy] = fetched.kroner_per_unit

    missing = [ccy for ccy in foreign_currencies if ccy not in rates_by_ccy]
    rates_by_template: dict[int, Decimal] = {}
    if not missing:
        return rates_by_ccy, rates_by_template

    # Prefer each template's own most recently generated document rate if present.
    last_doc_ids = [
        tpl.last_document_id
        for tpl in templates
        if tpl.last_document_id is not None
        and (tpl.currency_code or "NOK").strip().upper() in missing
    ]
    if last_doc_ids:
        last_docs = list(
            await db.scalars(
                select(SalesDocument).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.id.in_(last_doc_ids),
                    SalesDocument.exchange_rate.is_not(None),
                )
            )
        )
        by_doc_id = {doc.id: doc for doc in last_docs}
        for tpl in templates:
            if tpl.last_document_id is None:
                continue
            doc = by_doc_id.get(tpl.last_document_id)
            ccy = (tpl.currency_code or "NOK").strip().upper()
            if (
                doc is not None
                and (doc.currency_code or "NOK").strip().upper() == ccy
                and doc.exchange_rate is not None
                and doc.exchange_rate > ZERO
            ):
                rates_by_template[tpl.id] = doc.exchange_rate

    for ccy in missing:
        sales_rate = await db.scalar(
            select(SalesDocument.exchange_rate)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.currency_code == ccy,
                SalesDocument.exchange_rate.is_not(None),
                SalesDocument.exchange_rate > ZERO,
            )
            .order_by(SalesDocument.issue_date.desc(), SalesDocument.id.desc())
            .limit(1)
        )
        if sales_rate is not None and sales_rate > ZERO:
            rates_by_ccy[ccy] = sales_rate
            continue
        supplier_rate = await db.scalar(
            select(SupplierInvoice.exchange_rate)
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.currency == ccy,
                SupplierInvoice.exchange_rate > ZERO,
            )
            .order_by(SupplierInvoice.invoice_date.desc(), SupplierInvoice.id.desc())
            .limit(1)
        )
        if supplier_rate is not None and supplier_rate > ZERO:
            rates_by_ccy[ccy] = supplier_rate

    return rates_by_ccy, rates_by_template


async def _recurring_invoice_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
    missing_fx_currencies: set[str] | None = None,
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
    fx_rates_by_ccy, fx_rates_by_template = await _resolve_recurring_fx_rates(
        db, company, templates, as_of=as_of
    )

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
        currency_code = (template.currency_code or "NOK").strip().upper()
        fx_rate: Decimal | None = None
        if currency_code != "NOK":
            fx_rate = fx_rates_by_template.get(template.id) or fx_rates_by_ccy.get(currency_code)
        issue_dt = template.next_issue_date
        effective_anchor = template.anchor_day if template.anchor_day is not None else issue_dt.day

        for _ in range(_MAX_RECURRING_STEPS):
            if template.end_date is not None and issue_dt > template.end_date:
                break
            expected_dt = issue_dt + timedelta(days=terms_days)
            if expected_dt > horizon_end:
                break
            if expected_dt >= as_of:
                if currency_code != "NOK":
                    if fx_rate is None or fx_rate <= ZERO:
                        if missing_fx_currencies is not None:
                            missing_fx_currencies.add(currency_code)
                        next_dt = recurring_service.advance_date(
                            issue_dt, template.interval, anchor_day=effective_anchor
                        )
                        if next_dt <= issue_dt:  # pragma: no cover - defensive guard
                            break
                        issue_dt = next_dt
                        continue
                    foreign_amount = _recurring_payable_in_currency(
                        company, template, parsed_lines, tax_codes, issue_dt
                    )
                    amount = _recurring_payable_nok(
                        company,
                        template,
                        parsed_lines,
                        tax_codes,
                        issue_dt,
                        exchange_rate=fx_rate,
                    )
                    rate_str = f" (kurs {format(fx_rate.normalize(), 'f').replace('.', ',')})"
                    currency_note: str | None = (
                        f"{currency_code} {_kroner(foreign_amount)}{rate_str}"
                    )
                else:
                    amount = recurring_payable_fn(
                        company, template, parsed_lines, tax_codes, issue_dt
                    )
                    currency_note = None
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
                            currency_note=currency_note,
                        )
                    )
            next_dt = recurring_service.advance_date(
                issue_dt, template.interval, anchor_day=effective_anchor
            )
            if next_dt <= issue_dt:  # pragma: no cover - defensive guard
                break
            issue_dt = next_dt

    return events
