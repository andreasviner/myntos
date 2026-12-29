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
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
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
from myntos.domain.ledger.vatstatus import effective_registered_from, registered_on
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import registration_diagnostics as reg_diag
from myntos.domain.mva import tilbakegaaende as retro_domain
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import InvalidAdjustmentError
from myntos.domain.mva.periods import PeriodType, UnknownPeriodError, parse_period_type
from myntos.domain.mva.registration_diagnostics import (
    ChecklistStep as ChecklistStep,
)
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


def rolling_12m_window(as_of: date) -> tuple[date, date]:
    """Return inclusive ``(window_start, as_of)`` covering exactly 12 calendar months.

    Example: for ``2026-12-31`` returns ``(2026-01-01, 2026-12-31)``; for
    ``2026-06-15`` returns ``(2025-06-16, 2026-06-15)``. Handles Feb 29 cleanly.
    """
    if as_of.year <= 1:
        return date.min, as_of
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


def _is_etterfaktura_vatable_line(account_number: str, tax_code: str | None) -> bool:
    """Whether a line will carry output VAT (not 0 % exempt/export) on etterfakturering."""
    return (
        _is_threshold_taxable_line(account_number, tax_code)
        and account_number != "3120"
        and tax_code not in {"5", "52"}
    )


def _document_eligible_net(
    doc: SalesDocument, predicate: Callable[[str, str | None], bool]
) -> Decimal:
    """Net (ex. VAT) amount in document currency for lines matching ``predicate``."""
    computed = totals(doc)
    if computed.line_total <= ZERO or computed.tax_exclusive <= ZERO:
        return ZERO
    eligible_line_sum = sum(
        (
            line.net_amount
            for line in doc.lines
            if predicate(line.income_account_number or "", line.tax_code)
        ),
        start=ZERO,
    )
    if eligible_line_sum <= ZERO:
        return ZERO
    if eligible_line_sum >= computed.line_total:
        return computed.tax_exclusive
    return min(
        computed.tax_exclusive,
        (computed.tax_exclusive * eligible_line_sum / computed.line_total).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ),
    )


def _document_taxable_net_and_nok(doc: SalesDocument) -> tuple[Decimal, Decimal]:
    """Return ``(taxable_net, taxable_nok)`` for the threshold-eligible lines of ``doc``.

    Excludes exempt (unntatt, 3200-3299 / tax code 6) and non-turnover (3300-3999)
    lines so draft projections and crossing warnings agree with the ledger-based
    threshold calculation on mixed-activity invoices (including kap. 6 zero-rated
    exports on 3120, which count toward the 50 000 kr threshold under mval § 2-1).
    """
    computed = totals(doc)
    taxable_net = _document_eligible_net(doc, _is_threshold_taxable_line)
    if taxable_net <= ZERO:
        return ZERO, ZERO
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


def _document_etterfaktura_vatable_net(doc: SalesDocument) -> Decimal:
    """Net amount on ``doc`` that will carry output VAT when etterfakturert.

    Excludes exempt (3200-3299 / code 6) and zero-rated/export (3120 / codes 5, 52)
    lines matching :func:`myntos.domain.mva.etterfakturering._resolve_line_tax_code`
    so pure export invoices are never offered as dead-end etterfakturering
    candidates and mixed domestic/export invoices estimate VAT on domestic lines only.
    """
    return _document_eligible_net(doc, _is_etterfaktura_vatable_line)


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

    is_registered_today = registered_on(company, today)
    until = company.vat_registered_until
    turnover_start = (
        max(window_start, until + timedelta(days=1))
        if (not is_registered_today and until is not None and today > until)
        else window_start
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
                Transaction.gl_posting_date >= turnover_start,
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
        window_start=turnover_start,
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
    if include_drafts and not is_registered_today:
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
        (not is_registered_today) and (turnover <= threshold) and (projected > threshold)
    )

    if is_registered_today:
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
        vat_registered=is_registered_today,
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
    ref_today = as_of or oslo_today()
    if (
        registered_on(company, ref_today)
        or (document.issue_date is not None and registered_on(company, document.issue_date))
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
    until = company.vat_registered_until
    is_post_deregistration = until is not None and snapshot.as_of > until
    anchor_dates = [
        d
        for d in (snapshot.crossed_on, None if is_post_deregistration else reg_from)
        if d is not None
    ]
    if anchor_dates:
        # Look slightly back from registration/crossing so an invoice issued in the
        # crossing period is always selectable.
        earliest = min(anchor_dates)
        if snapshot.crossed_on is None and reg_from is not None and not is_post_deregistration:
            earliest = reg_from - timedelta(days=90)
    else:
        earliest = snapshot.window_start
    if is_post_deregistration and until is not None:
        earliest = max(earliest, until + timedelta(days=1))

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
            )
            .options(selectinload(SalesDocument.lines))
            .order_by(SalesDocument.issue_date.desc(), SalesDocument.id.desc())
        )
    )
    # Exclude original invoices that already have ANY supplemental VAT invoice
    # (issued or draft) so candidates match etterfakturering._validate_original_for_etterfaktura.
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
            if (
                snapshot.status is ThresholdStatus.REGISTRERT
                and until is not None
                and doc.issue_date is not None
                and doc.issue_date > until
            ):
                continue
            doc_totals = totals(doc)
            if doc_totals.tax_total > ZERO or doc_totals.tax_exclusive <= ZERO:
                continue
            vatable_net = _document_etterfaktura_vatable_net(doc)
            if vatable_net <= ZERO:
                continue
            settlement = await faktura_payments.settlement_of(db, company=company, document=doc)
            if settlement is not None and (
                settlement.written_off > ZERO or settlement.reminder_charges > ZERO
            ):
                continue
            assert doc.issue_date is not None  # noqa: S101
            assert doc.document_number is not None  # noqa: S101
            est_vat = (vatable_net * Decimal("0.25")).quantize(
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
        # Only list active issued supplemental VAT invoices as completed (skip
        # unissued drafts and credited supplemental invoices such as after
        # redating, which credits the old one and preserves
        # supplements_document_pk on the active replacement).
        if doc.status != InvoiceStatus.UTSTEDT or doc.id in credited_ids:
            continue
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
    return reg_diag.build_registration_checklist(
        threshold_amount=snapshot.threshold_amount,
        threshold_reached=snapshot.status in {ThresholdStatus.PASSERT, ThresholdStatus.REGISTRERT},
        is_registered=snapshot.vat_registered,
        crossed_on=snapshot.crossed_on,
        remaining_amount=snapshot.remaining_amount,
        vat_registered_from=snapshot.vat_registered_from,
        pending_etter_count=len(candidates),
        completed_etter_count=len(completed),
        total_claimed_vat=retroactive.total_claimed_vat,
        retro_candidate_count=len(retroactive.candidates),
        estimated_recoverable_vat=retroactive.estimated_recoverable_vat,
        en=is_english(),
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

    suggested_from = (
        (snapshot.vat_registered_from if snapshot.vat_registered else None)
        or snapshot.crossed_on
        or snapshot.as_of
    )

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
    if not 2000 <= vat_registered_from.year <= 2100:
        raise InvalidAdjustmentError("ugyldig registreringsdato for mva")
    parsed_pt: PeriodType | None = None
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
    cleaned_cat: str | None = None
    if vat_category is not None:
        cleaned_cat = vat_category.strip()
        if cleaned_cat not in {
            Meldingskategori.ALMINNELIG.value,
            Meldingskategori.PRIMAERNAERING.value,
        }:
            raise InvalidAdjustmentError(
                "velg meldingstype alminnelig eller primaernaering ved mva-registrering"
            )

    company = await naering_module.lock_company(db, company)
    if company.orgnr is None:
        raise InvalidAdjustmentError(
            "privatperson uten organisasjonsnummer kan ikke registreres i Merverdiavgiftsregisteret"
        )
    if cleaned_cat is not None:
        target_cat = cleaned_cat
    elif company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        target_cat = Meldingskategori.ALMINNELIG.value
    else:
        target_cat = naering_module.main_category(company).value

    if parsed_pt is not None:
        target_pt = parsed_pt
    elif company.vat_period_type == PeriodType.TRE_MAANEDER.value:
        target_pt = (
            PeriodType.AAR
            if target_cat == Meldingskategori.PRIMAERNAERING.value
            else PeriodType.TO_MAANEDER
        )
    else:
        target_pt = naering_module.main_period_type(company)

    if target_cat != company.vat_category:
        await naering_module.guard_main_category(db, company, target_cat)
    setup = await naering_module.load(db, company)
    await naering_module.guard_period_type(
        db,
        company,
        new_period_type=target_pt,
        category=Meldingskategori(target_cat),
        is_split=setup.is_split,
        current_year=min(oslo_today().year, vat_registered_from.year),
    )

    company.vat_period_type = target_pt.value
    company.vat_category = target_cat
    company.vat_registered = True
    company.vat_registered_from = vat_registered_from
    company.vat_registered_until = None
    await db.flush()
    return company
