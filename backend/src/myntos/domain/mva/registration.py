"""MVA registration threshold tracking (50 000 kr / 140 000 kr), goal progress, and workflow state.

Merverdiavgiftsloven § 2-1 første ledd requires a Norwegian business to register
in Merverdiavgiftsregisteret as soon as its taxable turnover and withdrawals
(avgiftspliktig omsetning og uttak) **strictly exceed** 50 000 kr (140 000 kr
for charitable and non-profit organisations) within any rolling 12-month period.

This module computes that rolling 12-month figure directly from posted ledger
entries (never a cached counter that can drift on reversals or credit notes),
identifies the exact date and invoice/voucher that crossed the threshold,
projects the effect of open draft invoices, lists issued 0 % invoices eligible
for etterfakturering, and ties together the complete four-step workflow:

1. Track rolling 12-month turnover against 50 000 kr (or 140 000 kr).
2. Register in Merverdiavgiftsregisteret and activate registration in Myntos.
3. Etterfakturere mva on the crossing invoice and any interim 0 % invoices.
4. Claim tilbakegående avgiftsoppgjør (mval § 8-6) on pre-registration purchases.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.i18n import is_english
from myntos.domain.faktura import compliance
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.vatstatus import effective_registered_from
from myntos.domain.mva import registration_diagnostics as reg_diag
from myntos.domain.mva import tilbakegaaende as retro_domain
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import InvalidAdjustmentError
from myntos.domain.mva.periods import PeriodType, UnknownPeriodError, parse_period_type
from myntos.domain.mva.registration_diagnostics import (
    ExcludedIncomeBucket as ExcludedIncomeBucket,
)
from myntos.domain.mva.registration_diagnostics import (
    format_kr as _format_kr,
)
from myntos.domain.mva.registration_diagnostics import (
    is_threshold_taxable_line as _is_threshold_taxable_line,
)

ZERO = Decimal("0.00")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_OSLO = ZoneInfo("Europe/Oslo")

#: Statutory registration threshold for ordinary businesses (mval § 2-1 (1)).
STANDARD_VAT_THRESHOLD = Decimal("50000.00")
#: Statutory threshold for charitable/non-profit organisations (mval § 2-1 (1) 2. pkt).
CHARITABLE_VAT_THRESHOLD = Decimal("140000.00")
#: Ratio at which «nærmer seg» warnings and approaching push alerts activate (80 %).
APPROACHING_RATIO = Decimal("0.80")

SKATTEETATEN_MVA_REGISTER_URL = (
    "https://www.skatteetaten.no/bedrift-og-organisasjon/avgifter/mva/"
    "registrere-endre-slette/registrere/"
)


class ThresholdStatus(enum.StrEnum):
    """Where the company stands relative to the MVA registration threshold."""

    IKKE_AKTUELT = "ikke_aktuelt"
    UNDER_GRENSE = "under_grense"
    NAERMER_SEG = "naermer_seg"
    PASSERT = "passert"
    REGISTRERT = "registrert"


def oslo_today() -> date:
    """Current calendar date in Europe/Oslo."""
    return utc_now().astimezone(_OSLO).date()


def rolling_12m_window(as_of: date) -> tuple[date, date]:
    """Return inclusive ``(window_start, as_of)`` covering exactly 12 calendar months.

    Example: for ``2026-12-31`` returns ``(2026-01-01, 2026-12-31)``; for
    ``2026-06-15`` returns ``(2025-06-16, 2026-06-15)``. Handles Feb 29 cleanly.
    """
    try:
        one_year_ago = as_of.replace(year=as_of.year - 1)
    except ValueError:
        one_year_ago = date(as_of.year - 1, 2, 28)
    return one_year_ago + timedelta(days=1), as_of


def threshold_amount_for(company: Company) -> Decimal:
    """Return the statutory VAT registration threshold applicable to ``company``."""
    return (
        CHARITABLE_VAT_THRESHOLD
        if bool(getattr(company, "vat_threshold_charitable", False))
        else STANDARD_VAT_THRESHOLD
    )


def _progress_percent(turnover: Decimal, threshold: Decimal) -> int:
    if threshold <= ZERO or turnover <= ZERO:
        return 0
    raw = (turnover / threshold * _HUNDRED).quantize(_ONE, rounding=ROUND_HALF_UP)
    return min(100, max(0, int(raw)))


def _document_taxable_net_and_nok(doc: SalesDocument) -> tuple[Decimal, Decimal]:
    """Return ``(taxable_net, taxable_nok)`` for the threshold-eligible lines of ``doc``.

    Excludes exempt (unntatt, 3200-3299 / tax code 6) and non-turnover (3300-3999)
    lines so draft projections, crossing warnings, and etterfakturering estimates
    agree with the ledger-based threshold calculation on mixed-activity invoices.
    """
    computed = totals(doc)
    if computed.line_total <= ZERO or computed.tax_exclusive <= ZERO:
        return ZERO, ZERO
    eligible_line_sum = sum(
        (
            line.net_amount
            for line in doc.lines
            if _is_threshold_taxable_line(line.income_account_number, line.tax_code)
        ),
        start=ZERO,
    )
    if eligible_line_sum <= ZERO:
        return ZERO, ZERO
    if eligible_line_sum >= computed.line_total:
        taxable_net = computed.tax_exclusive
    else:
        taxable_net = min(
            computed.tax_exclusive,
            (computed.tax_exclusive * eligible_line_sum / computed.line_total).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
        )
    if doc.currency_code == "NOK":
        return taxable_net, taxable_net
    restated = nok_restatement(doc, computed)
    if restated is None:
        return taxable_net, taxable_net
    if taxable_net == computed.tax_exclusive:
        return taxable_net, restated.tax_exclusive_nok
    taxable_nok = (restated.tax_exclusive_nok * taxable_net / computed.tax_exclusive).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return taxable_net, taxable_nok


@dataclass(frozen=True)
class VatThresholdSnapshot:
    """Lightweight rolling 12-month threshold snapshot used by overview, checks, and push alerts."""

    as_of: date
    window_start: date
    window_end: date
    status: ThresholdStatus
    vat_registered: bool
    vat_registered_from: date | None
    threshold_amount: Decimal
    charitable_threshold: bool
    goal_hidden: bool
    rolling_12m_turnover: Decimal
    excluded_income_12m: Decimal
    remaining_amount: Decimal
    progress_percent: int
    crossed_on: date | None
    crossing_voucher_id: int | None
    crossing_invoice_id: int | None
    crossing_invoice_number: str | None
    draft_invoices_count: int
    draft_invoices_total: Decimal
    projected_with_drafts: Decimal
    draft_would_cross: bool
    booked_taxable_turnover_12m: Decimal = ZERO
    total_taxable_turnover_12m: Decimal = ZERO
    excluded_income_breakdown: tuple[ExcludedIncomeBucket, ...] = ()
    external_prior_turnover_amount: Decimal | None = None
    external_prior_turnover_as_of: date | None = None
    external_prior_turnover_note: str | None = None
    external_prior_turnover_applied: Decimal = ZERO
    includes_external_prior_turnover: bool = False
    external_prior_turnover_expired: bool = False
    external_prior_turnover_disclaimer: str | None = None


@dataclass(frozen=True)
class EtterfakturaCandidate:
    """An issued 0 % invoice eligible for etterfakturering av mva."""

    document_id: int
    document_number: str
    issue_date: date
    delivery_date: date | None
    buyer_name: str
    currency_code: str
    net_amount: Decimal
    already_paid: Decimal
    estimated_vat_25: Decimal
    is_crossing_invoice: bool


@dataclass(frozen=True)
class CompletedEtterfaktura:
    """A supplemental VAT invoice already issued for an earlier 0 % invoice."""

    original_document_id: int
    original_document_number: str | None
    replacement_document_id: int
    replacement_document_number: str
    issue_date: date
    buyer_name: str
    currency_code: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal


@dataclass(frozen=True)
class ChecklistStep:
    """One guided step in the MVA registration transition."""

    key: str
    title: str
    detail: str
    done: bool
    action_needed: bool


@dataclass(frozen=True)
class VatRegistrationOverview:
    """Complete MVA registration goal & transition workflow state."""

    snapshot: VatThresholdSnapshot
    show_on_home: bool
    suggested_registered_from: date | None
    etterfakturering_candidates: tuple[EtterfakturaCandidate, ...]
    completed_etterfakturaer: tuple[CompletedEtterfaktura, ...]
    retroactive: retro_domain.RetroactiveState
    checklist: tuple[ChecklistStep, ...]
    skatteetaten_url: str


async def compute_threshold_snapshot(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
    include_drafts: bool = True,
) -> VatThresholdSnapshot:
    """Compute rolling 12-month taxable turnover and threshold crossing state for ``company``."""
    today = as_of or oslo_today()
    window_start, window_end = rolling_12m_window(today)
    threshold = threshold_amount_for(company)
    goal_hidden = bool(getattr(company, "vat_registration_goal_hidden", False))
    charitable = bool(getattr(company, "vat_threshold_charitable", False))

    if company.orgnr is None:
        return VatThresholdSnapshot(
            as_of=today,
            window_start=window_start,
            window_end=window_end,
            status=ThresholdStatus.IKKE_AKTUELT,
            vat_registered=False,
            vat_registered_from=None,
            threshold_amount=threshold,
            charitable_threshold=charitable,
            goal_hidden=goal_hidden,
            rolling_12m_turnover=ZERO,
            excluded_income_12m=ZERO,
            remaining_amount=threshold,
            progress_percent=0,
            crossed_on=None,
            crossing_voucher_id=None,
            crossing_invoice_id=None,
            crossing_invoice_number=None,
            draft_invoices_count=0,
            draft_invoices_total=ZERO,
            projected_with_drafts=ZERO,
            draft_would_cross=False,
        )

    rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.transaction_id,
                Transaction.gl_posting_date,
                Account.account_number,
                Account.description,
                Journal.journal_id,
                TransactionLine.credit,
                TransactionLine.debit,
                TaxCode.code,
                TaxCode.standard_tax_code,
            )
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .outerjoin(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= window_start,
                Transaction.gl_posting_date <= window_end,
                Account.account_type == AccountType.INNTEKT,
                Account.account_number >= "3000",
                Account.account_number < "4000",
            )
            .order_by(Transaction.gl_posting_date.asc(), Transaction.id.asc())
        )
    ).all()

    en = is_english()
    external_state = reg_diag.evaluate_external_prior_turnover(
        company,
        window_start=window_start,
        window_end=window_end,
        threshold_amount=threshold,
        en=en,
    )
    revenue_rows = [
        reg_diag.RevenueLineRow(
            transaction_id=int(tx_pk),
            voucher_number=str(voucher_no),
            posting_date=posting_date,
            account_number=str(acc_num),
            account_name=str(acc_desc),
            journal_code=str(journal_code),
            credit=Decimal(credit_val or ZERO),
            debit=Decimal(debit_val or ZERO),
            tax_code=None if tax_code_str is None else str(tax_code_str),
            standard_tax_code=None if std_tax_code is None else str(std_tax_code),
        )
        for (
            tx_pk,
            voucher_no,
            posting_date,
            acc_num,
            acc_desc,
            journal_code,
            credit_val,
            debit_val,
            tax_code_str,
            std_tax_code,
        ) in rows
    ]
    computed = reg_diag.compute_turnover_and_crossing(
        revenue_rows,
        threshold=threshold,
        external_state=external_state,
        en=en,
    )

    turnover = computed.total_taxable_turnover_12m
    excluded_income = computed.excluded_income_12m
    crossed_on = computed.crossed_on
    crossing_voucher_id = computed.crossing_voucher_id
    remaining = max(ZERO, threshold - turnover)
    progress = _progress_percent(turnover, threshold)

    crossing_invoice_id: int | None = None
    crossing_invoice_number: str | None = None
    if crossing_voucher_id is not None:
        inv_row = (
            await db.execute(
                select(SalesDocument.id, SalesDocument.document_number)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.transaction_pk == crossing_voucher_id,
                    SalesDocument.document_type == DocumentType.FAKTURA,
                )
                .limit(1)
            )
        ).first()
        if inv_row is not None:
            crossing_invoice_id = int(inv_row[0])
            crossing_invoice_number = inv_row[1]

    draft_count = 0
    draft_total = ZERO
    if include_drafts and not company.vat_registered:
        drafts = list(
            await db.scalars(
                select(SalesDocument)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.status == InvoiceStatus.UTKAST,
                )
                .options(selectinload(SalesDocument.lines))
            )
        )
        for doc in drafts:
            _, taxable_nok = _document_taxable_net_and_nok(doc)
            if taxable_nok <= ZERO:
                continue
            draft_count += 1
            draft_total += taxable_nok

    projected = turnover + draft_total
    draft_would_cross = (
        (not company.vat_registered) and (turnover <= threshold) and (projected > threshold)
    )

    if company.vat_registered:
        status = ThresholdStatus.REGISTRERT
    elif turnover > threshold:
        status = ThresholdStatus.PASSERT
    elif turnover >= (threshold * APPROACHING_RATIO):
        status = ThresholdStatus.NAERMER_SEG
    else:
        status = ThresholdStatus.UNDER_GRENSE

    return VatThresholdSnapshot(
        as_of=today,
        window_start=window_start,
        window_end=window_end,
        status=status,
        vat_registered=bool(company.vat_registered),
        vat_registered_from=company.vat_registered_from,
        threshold_amount=threshold,
        charitable_threshold=charitable,
        goal_hidden=goal_hidden,
        rolling_12m_turnover=turnover,
        excluded_income_12m=excluded_income,
        remaining_amount=remaining,
        progress_percent=progress,
        crossed_on=crossed_on,
        crossing_voucher_id=crossing_voucher_id,
        crossing_invoice_id=crossing_invoice_id,
        crossing_invoice_number=crossing_invoice_number,
        draft_invoices_count=draft_count,
        draft_invoices_total=draft_total,
        projected_with_drafts=projected,
        draft_would_cross=draft_would_cross,
        booked_taxable_turnover_12m=computed.booked_taxable_turnover_12m,
        total_taxable_turnover_12m=computed.total_taxable_turnover_12m,
        excluded_income_breakdown=computed.excluded_income_breakdown,
        external_prior_turnover_amount=external_state.amount,
        external_prior_turnover_as_of=external_state.as_of,
        external_prior_turnover_note=external_state.note,
        external_prior_turnover_applied=external_state.applied_amount,
        includes_external_prior_turnover=external_state.included,
        external_prior_turnover_expired=external_state.expired,
        external_prior_turnover_disclaimer=external_state.disclaimer,
    )


async def draft_threshold_warning(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    as_of: date | None = None,
) -> compliance.Violation | None:
    """Return a non-blocking compliance warning when a draft crosses the 50 000 kr threshold."""
    if (
        company.vat_registered
        or company.orgnr is None
        or document.is_credit_note
        or bool(getattr(company, "vat_registration_goal_hidden", False))
    ):
        return None
    _, draft_nok = _document_taxable_net_and_nok(document)
    if draft_nok <= ZERO:
        return None

    snap = await compute_threshold_snapshot(db, company=company, as_of=as_of, include_drafts=False)
    projected = snap.rolling_12m_turnover + draft_nok
    if projected <= snap.threshold_amount:
        return None

    en = is_english()
    limit_str = _format_kr(snap.threshold_amount, en=en)
    proj_str = _format_kr(projected, en=en)
    if snap.rolling_12m_turnover > snap.threshold_amount:
        msg = (
            (
                f"Taxable 12-month turnover has already passed the {limit_str} VAT threshold. "
                "Issue this invoice without VAT while your registration in "
                "Merverdiavgiftsregisteret is pending, note that VAT will be invoiced afterwards, "
                "and use the MVA registration wizard once approved."
            )
            if en
            else (
                f"Avgiftspliktig omsetning siste 12 måneder har allerede passert mva-grensen på "
                f"{limit_str}. Utsted fakturaen uten mva mens registreringen i "
                "Merverdiavgiftsregisteret behandles, legg gjerne til merknad om etterfakturering "
                "av mva, og bruk mva-veiviseren når registreringen er godkjent."
            )
        )
    else:
        msg = (
            (
                f"This invoice brings rolling 12-month taxable turnover to {proj_str}, passing "
                f"the {limit_str} VAT registration threshold. Issue without VAT first, apply for "
                "VAT registration, note that VAT will be invoiced once approved, and run "
                "supplemental VAT invoicing afterwards."
            )
            if en
            else (
                f"Denne fakturaen tar avgiftspliktig omsetning siste 12 måneder til {proj_str} og "
                f"passerer mva-grensen på {limit_str}. Utsted fakturaen uten mva nå, søk "
                "registrering i Merverdiavgiftsregisteret, legg gjerne til merknad om at mva blir "
                "etterfakturert, og bruk mva-veiviseren så snart registreringen er godkjent."
            )
        )
    return compliance.Violation(
        rule="merverdiavgiftsloven § 2-1",
        field="vat_threshold",
        message=msg,
        severity=compliance.Severity.ADVARSEL,
    )


async def _list_etterfakturering_state(
    db: AsyncSession,
    *,
    company: Company,
    snapshot: VatThresholdSnapshot,
    register_unit: Mapping[str, object] | None = None,
) -> tuple[tuple[EtterfakturaCandidate, ...], tuple[CompletedEtterfaktura, ...]]:
    """Find issued 0 % invoices that may need etterfakturering and those already handled."""
    reg_from = effective_registered_from(company, register_unit)
    anchor_dates = [d for d in (snapshot.crossed_on, reg_from) if d is not None]
    if anchor_dates:
        # Look slightly back from registration/crossing so an invoice issued in the
        # crossing period is always selectable.
        earliest = min(anchor_dates)
        if snapshot.crossed_on is None and reg_from is not None:
            earliest = reg_from - timedelta(days=90)
    else:
        earliest = snapshot.window_start

    # Load all issued non-VAT invoices from earliest onward.
    issued_zero = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.seller_vat_registered.is_(False),
                SalesDocument.issue_date >= earliest,
            )
            .options(selectinload(SalesDocument.lines))
            .order_by(SalesDocument.issue_date.desc(), SalesDocument.id.desc())
        )
    )

    # Identify original invoices that already have a credit note or a supplemental VAT invoice.
    credited_ids = set(
        await db.scalars(
            select(SalesDocument.credits_document_pk).where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk.is_not(None),
            )
        )
    )
    supplemented_docs = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.supplements_document_pk.is_not(None),
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
            .options(selectinload(SalesDocument.lines))
            .order_by(SalesDocument.issue_date.desc(), SalesDocument.id.desc())
        )
    )
    supplemented_ids = {
        int(doc.supplements_document_pk)
        for doc in supplemented_docs
        if doc.supplements_document_pk is not None
    }

    orig_numbers: dict[int, str | None] = {}
    if supplemented_ids:
        orig_rows = (
            await db.execute(
                select(SalesDocument.id, SalesDocument.document_number).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.id.in_(supplemented_ids),
                )
            )
        ).all()
        orig_numbers = {int(r[0]): r[1] for r in orig_rows}

    candidates: list[EtterfakturaCandidate] = []
    # Only surface candidates when the company has crossed the threshold or registered.
    if snapshot.status in {ThresholdStatus.PASSERT, ThresholdStatus.REGISTRERT}:
        for doc in issued_zero:
            if doc.id in credited_ids or doc.id in supplemented_ids:
                continue
            doc_totals = totals(doc)
            if doc_totals.tax_total > ZERO or doc_totals.tax_exclusive <= ZERO:
                continue
            taxable_net, _ = _document_taxable_net_and_nok(doc)
            if taxable_net <= ZERO:
                continue
            settlement = await faktura_payments.settlement_of(db, company=company, document=doc)
            if settlement is not None and (
                settlement.written_off > ZERO or settlement.reminder_charges > ZERO
            ):
                continue
            assert doc.issue_date is not None  # noqa: S101
            assert doc.document_number is not None  # noqa: S101
            est_vat = (taxable_net * Decimal("0.25")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            candidates.append(
                EtterfakturaCandidate(
                    document_id=doc.id,
                    document_number=doc.document_number,
                    issue_date=doc.issue_date,
                    delivery_date=doc.delivery_date,
                    buyer_name=doc.buyer_name,
                    currency_code=doc.currency_code,
                    net_amount=doc_totals.tax_exclusive,
                    already_paid=settlement.paid if settlement is not None else ZERO,
                    estimated_vat_25=est_vat,
                    is_crossing_invoice=(snapshot.crossing_invoice_id == doc.id),
                )
            )

    completed: list[CompletedEtterfaktura] = []
    for doc in supplemented_docs:
        assert doc.supplements_document_pk is not None  # noqa: S101
        assert doc.issue_date is not None  # noqa: S101
        assert doc.document_number is not None  # noqa: S101
        doc_totals = totals(doc)
        completed.append(
            CompletedEtterfaktura(
                original_document_id=doc.supplements_document_pk,
                original_document_number=orig_numbers.get(doc.supplements_document_pk),
                replacement_document_id=doc.id,
                replacement_document_number=doc.document_number,
                issue_date=doc.issue_date,
                buyer_name=doc.buyer_name,
                currency_code=doc.currency_code,
                net_amount=doc_totals.tax_exclusive,
                vat_amount=doc_totals.tax_total,
                gross_amount=doc_totals.payable,
            )
        )

    return tuple(candidates), tuple(completed)


def _build_checklist(
    *,
    snapshot: VatThresholdSnapshot,
    candidates: tuple[EtterfakturaCandidate, ...],
    completed: tuple[CompletedEtterfaktura, ...],
    retroactive: retro_domain.RetroactiveState,
) -> tuple[ChecklistStep, ...]:
    en = is_english()
    limit_str = _format_kr(snapshot.threshold_amount, en=en)
    threshold_reached = snapshot.status in {ThresholdStatus.PASSERT, ThresholdStatus.REGISTRERT}
    is_reg = snapshot.vat_registered
    has_pending_etter = len(candidates) > 0
    etter_done = is_reg and not has_pending_etter
    retro_done = is_reg and (
        retroactive.total_claimed_vat > ZERO or len(retroactive.candidates) == 0
    )

    return (
        ChecklistStep(
            key="threshold",
            title=(
                f"Reach {limit_str} in 12 months" if en else f"Passer {limit_str} på 12 måneder"
            ),
            detail=(
                (
                    f"Crossed on {snapshot.crossed_on.isoformat()}."
                    if snapshot.crossed_on
                    else "Threshold reached or already VAT-registered."
                )
                if threshold_reached
                else f"{_format_kr(snapshot.remaining_amount, en=True)} remaining."
            )
            if en
            else (
                (
                    f"Passert {snapshot.crossed_on.strftime('%d.%m.%Y')}."
                    if snapshot.crossed_on
                    else "Grensen er nådd eller selskapet er allerede mva-registrert."
                )
                if threshold_reached
                else f"{_format_kr(snapshot.remaining_amount)} gjenstår."
            ),
            done=threshold_reached,
            action_needed=False,
        ),
        ChecklistStep(
            key="register",
            title=(
                "Register in Merverdiavgiftsregisteret"
                if en
                else "Registrer i Merverdiavgiftsregisteret"
            ),
            detail=(
                (
                    f"Registered from {snapshot.vat_registered_from.isoformat()}."
                    if snapshot.vat_registered_from
                    else "Active in Myntos."
                )
                if is_reg
                else (
                    "Submit registration at Skatteetaten and activate it here once approved."
                    if threshold_reached
                    else "Apply once taxable turnover passes the threshold."
                )
            )
            if en
            else (
                (
                    f"Registrert fra {snapshot.vat_registered_from.strftime('%d.%m.%Y')}."
                    if snapshot.vat_registered_from
                    else "Aktivert i Myntos."
                )
                if is_reg
                else (
                    (
                        "Send søknad hos Skatteetaten og aktiver mva-registrering her når den "
                        "er godkjent."
                    )
                    if threshold_reached
                    else "Søk når avgiftspliktig omsetning passerer grensen."
                )
            ),
            done=is_reg,
            action_needed=threshold_reached and not is_reg,
        ),
        ChecklistStep(
            key="etterfakturering",
            title=(
                "Invoice VAT retroactively (etterfakturering)"
                if en
                else "Etterfakturer mva på kryssingsfakturaer"
            ),
            detail=(
                (
                    (
                        f"{len(candidates)} invoice(s) without VAT ready for supplemental VAT "
                        "invoicing."
                    )
                    if has_pending_etter
                    else (
                        f"{len(completed)} invoice(s) updated with VAT."
                        if completed
                        else "No 0 % invoices waiting for VAT."
                    )
                )
                if en
                else (
                    f"{len(candidates)} faktura(er) uten mva klare for etterfakturering."
                    if has_pending_etter
                    else (
                        f"{len(completed)} faktura(er) er etterfakturert med mva."
                        if completed
                        else "Ingen 0 %-fakturaer som venter på etterfakturering."
                    )
                )
            ),
            done=etter_done,
            action_needed=is_reg and has_pending_etter,
        ),
        ChecklistStep(
            key="tilbakegaaende",
            title=(
                "Claim retroactive input VAT (§ 8-6)"
                if en
                else "Tilbakegående avgiftsoppgjør (§ 8-6)"
            ),
            detail=(
                (
                    (
                        f"Claimed {_format_kr(retroactive.total_claimed_vat, en=True)} in "
                        "pre-registration VAT."
                    )
                    if retroactive.total_claimed_vat > ZERO
                    else (
                        f"{len(retroactive.candidates)} pre-registration purchase(s) found "
                        f"(est. {_format_kr(retroactive.estimated_recoverable_vat, en=True)})."
                        if retroactive.candidates
                        else "No eligible pre-registration purchases found."
                    )
                )
                if en
                else (
                    (
                        f"Krevd {_format_kr(retroactive.total_claimed_vat)} i inngående mva før "
                        "registrering."
                    )
                    if retroactive.total_claimed_vat > ZERO
                    else (
                        f"{len(retroactive.candidates)} kjøp før registrering funnet "
                        f"(anslått {_format_kr(retroactive.estimated_recoverable_vat)})."
                        if retroactive.candidates
                        else "Ingen aktuelle kjøp funnet før registreringsdatoen."
                    )
                )
            ),
            done=retro_done,
            action_needed=is_reg
            and retroactive.total_claimed_vat == ZERO
            and len(retroactive.candidates) > 0,
        ),
    )


async def get_registration_overview(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
    register_unit: Mapping[str, object] | None = None,
) -> VatRegistrationOverview:
    """Build the complete MVA registration goal and transition workflow overview."""
    snapshot = await compute_threshold_snapshot(db, company=company, as_of=as_of)
    if snapshot.status is ThresholdStatus.IKKE_AKTUELT:
        empty_retro = retro_domain.RetroactiveState(
            window_start=snapshot.window_start,
            window_end=snapshot.window_end,
            candidates=(),
            estimated_recoverable_vat=ZERO,
            claims=(),
            total_claimed_vat=ZERO,
            suggested_melding_merknad=None,
        )
        return VatRegistrationOverview(
            snapshot=snapshot,
            show_on_home=False,
            suggested_registered_from=None,
            etterfakturering_candidates=(),
            completed_etterfakturaer=(),
            retroactive=empty_retro,
            checklist=(),
            skatteetaten_url=SKATTEETATEN_MVA_REGISTER_URL,
        )

    candidates, completed = await _list_etterfakturering_state(
        db, company=company, snapshot=snapshot, register_unit=register_unit
    )
    retro = await retro_domain.list_retroactive_state(
        db, company=company, as_of=snapshot.as_of, register_unit=register_unit
    )
    checklist = _build_checklist(
        snapshot=snapshot,
        candidates=candidates,
        completed=completed,
        retroactive=retro,
    )

    # Show the «Mål: Bli mva-registrert» card on the homescreen only while the
    # company is not yet VAT-registered and has not dismissed the goal. Once a
    # company is already VAT-registered, etterfakturering and § 8-6
    # tilbakegående avgiftsoppgjør remain available on /mva-registrering/
    # without showing a "become VAT-registered" goal on the overview.
    show_on_home = (not snapshot.goal_hidden) and (not snapshot.vat_registered)

    suggested_from = snapshot.vat_registered_from or snapshot.crossed_on or snapshot.as_of

    return VatRegistrationOverview(
        snapshot=snapshot,
        show_on_home=show_on_home,
        suggested_registered_from=suggested_from,
        etterfakturering_candidates=candidates,
        completed_etterfakturaer=completed,
        retroactive=retro,
        checklist=checklist,
        skatteetaten_url=SKATTEETATEN_MVA_REGISTER_URL,
    )


async def update_goal_settings(
    db: AsyncSession,
    *,
    company: Company,
    goal_hidden: bool | None = None,
    charitable_threshold: bool | None = None,
) -> Company:
    """Update per-company MVA registration goal visibility and threshold tier."""
    if company.orgnr is None:
        raise InvalidAdjustmentError(
            "privatperson uten organisasjonsnummer kan ikke registreres i Merverdiavgiftsregisteret"
        )
    if goal_hidden is not None:
        company.vat_registration_goal_hidden = goal_hidden
    if charitable_threshold is not None:
        company.vat_threshold_charitable = charitable_threshold
    await db.flush()
    return company


async def activate_vat_registration(
    db: AsyncSession,
    *,
    company: Company,
    vat_registered_from: date,
    vat_period_type: str | None = None,
    vat_category: str | None = None,
) -> Company:
    """Activate VAT registration for ``company`` with its effective start date and termin length."""
    if company.orgnr is None:
        raise InvalidAdjustmentError(
            "privatperson uten organisasjonsnummer kan ikke registreres i Merverdiavgiftsregisteret"
        )
    if not 2000 <= vat_registered_from.year <= 2100:
        raise InvalidAdjustmentError("ugyldig registreringsdato for mva")

    if vat_period_type is not None:
        try:
            parsed_pt = parse_period_type(vat_period_type)
        except UnknownPeriodError as exc:
            raise InvalidAdjustmentError(
                "velg gyldig terminlengde: toMaaneder, maaned eller aar"
            ) from exc
        if parsed_pt is PeriodType.TRE_MAANEDER:
            raise InvalidAdjustmentError(
                "kvartalsvis termin gjelder bare omvendt avgiftsplikt for uregistrerte virksomheter"
            )
        company.vat_period_type = parsed_pt.value
    elif company.vat_period_type == PeriodType.TRE_MAANEDER.value:
        company.vat_period_type = PeriodType.TO_MAANEDER.value

    if vat_category is not None:
        cleaned_cat = vat_category.strip()
        if cleaned_cat not in {
            Meldingskategori.ALMINNELIG.value,
            Meldingskategori.PRIMAERNAERING.value,
        }:
            raise InvalidAdjustmentError(
                "velg meldingstype alminnelig eller primaernaering ved mva-registrering"
            )
        company.vat_category = cleaned_cat
    elif company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        company.vat_category = Meldingskategori.ALMINNELIG.value

    company.vat_registered = True
    company.vat_registered_from = vat_registered_from
    company.vat_registered_until = None
    await db.flush()
    return company
