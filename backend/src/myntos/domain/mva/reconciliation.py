"""Pre-filing MVA reconciliation and deterministic deviation detection (Tier 4 #48).

Runs purely on the company's ledger, MVA filings and «Mottatt» inbox with zero
LLM dependency (works identically whether KI is enabled or disabled). Every
monetary figure is :class:`decimal.Decimal` end-to-end.

Four deterministic check families run for a requested MVA term:

1. **Ledger vs. Melding balance check:** compares non-settlement postings on
   output VAT (``2700``) and input VAT (``2710``/``2711``) in the term against
   the computed MVA-melding's booked totals, flagging any direct/uncoded
   postings to VAT accounts (naming the vouchers when detectable).
2. **Unsettled prior MVA terms & ``2740 Oppgjørskonto mva``:** flags earlier
   ended terms in the same year that remain unfiled (for active VAT-registered
   books), and flags any open balance on ``2740`` not explained by recently
   filed returns whose payment deadline has not passed yet.
3. **Prior-period pattern deviations:** compares current term sales basis, net
   VAT payable/refundable, and active SAF-T MVA codes against the previous 1 to
   3 active/filed terms of the same ``naering``, flagging large swings
   (> 50 % and > 10 000 kr), unusual payable-to-refund flips, and previously
   regular SAF-T codes dropping to 0.
4. **Missing VAT-code / registration & inbox sanity checks:** reminds a
   VAT-registered company to verify exemption documentation when sales lines
   use exempt/zero codes (``5``/``6``), flags VAT account postings on a
   non-VAT-registered company, and flags unbooked supplier bills (``status =
   'ny'``) in «Mottatt» (EHF and email) dated inside the term.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.core.i18n import is_english
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva import settlement as settlement_module
from myntos.domain.mva.codes import CodeKind, Meldingskategori, kind_of
from myntos.domain.mva.errors import MeldingNotBuildableError
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import Termin, terminer
from myntos.domain.mva.reconciliation_deviations import (
    prior_deviation_findings,
)
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")

#: Input VAT accounts checked against the melding: standard 2710 plus SAF-T 2711.
INPUT_VAT_ACCOUNTS: tuple[str, ...] = (INPUT_VAT_ACCOUNT, "2711")
#: Output VAT accounts checked against the melding.
OUTPUT_VAT_ACCOUNTS: tuple[str, ...] = (OUTPUT_VAT_ACCOUNT,)

#: Exempt / zero-rated output VAT codes whose exemption basis merits verification.
EXEMPT_SALES_CODES: frozenset[str] = frozenset({"5", "6"})

#: How many previous terms to compare against for pattern anomalies.
PRIOR_LOOKBACK_TERMS = 3

#: Cap on listed voucher/invoice references in one finding's ``referanse`` field.
_MAX_REFS = 5

_OSLO = ZoneInfo("Europe/Oslo")

Severity = Literal["advarsel", "info"]


@dataclass(frozen=True)
class Finding:
    """One deterministic reconciliation or anomaly finding in bokmål."""

    kode: str
    alvor: Severity
    tittel: str
    forklaring: str
    belop: Decimal | None = None
    referanse: str | None = None


@dataclass(frozen=True)
class ReconciliationResult:
    """Full pre-filing reconciliation result for one MVA term."""

    year: int
    termin: int
    label: str
    naering: str
    utgaaende_konto: Decimal
    utgaaende_melding: Decimal
    inngaaende_konto: Decimal
    inngaaende_melding: Decimal
    differanse: Decimal
    oppgjorskonto_saldo: Decimal
    sammenlignet_med_terminer: int
    funn: tuple[Finding, ...]


@dataclass(frozen=True)
class _TermSnapshot:
    """Condensed figures for one term (from a filed snapshot or live ledger)."""

    termin: Termin
    sales_basis: Decimal
    net_vat: Decimal
    code_amounts: dict[str, Decimal]
    has_activity: bool


def _fmt_nok(amount: Decimal, *, en: bool = False) -> str:
    """Format a Decimal amount (whole kroner when .00, else øre)."""
    quantized = amount.quantize(_ORE, rounding=ROUND_HALF_UP)
    sign = "-" if quantized < ZERO else ""
    abs_val = abs(quantized)
    whole = int(abs_val)
    ore = int((abs_val - Decimal(whole)) * _HUNDRED)
    if en:
        grouped = f"{whole:,}"
        if ore == 0:
            return f"{sign}{grouped} NOK"
        return f"{sign}{grouped}.{ore:02d} NOK"
    grouped = f"{whole:,}".replace(",", " ")
    if ore == 0:
        return f"{sign}{grouped} kr"
    return f"{sign}{grouped},{ore:02d} kr"


def _fmt_pct(ratio: Decimal, *, en: bool = False) -> str:
    pct = (abs(ratio) * _HUNDRED).quantize(_ONE, rounding=ROUND_HALF_UP)
    return f"{int(pct)}%" if en else f"{int(pct)} %"


def _parse_decimal(value: object) -> Decimal:
    from myntos.core.amount_parse import parse_optional_decimal

    try:
        parsed = parse_optional_decimal(value)
    except ValueError:
        return ZERO
    return ZERO if parsed is None else parsed


def _snapshot_from_melding(melding: Melding) -> _TermSnapshot:
    sales_basis = ZERO
    code_amounts: dict[str, Decimal] = {}
    for line in melding.lines:
        code_kind = kind_of(line.mva_kode)
        if code_kind is CodeKind.UTGAAENDE and line.grunnlag is not None:
            sales_basis += line.grunnlag
        magnitude = abs(line.merverdiavgift)
        if magnitude == ZERO and line.grunnlag is not None:
            magnitude = abs(line.grunnlag)
        if magnitude > ZERO:
            code_amounts[line.mva_kode] = code_amounts.get(line.mva_kode, ZERO) + magnitude
    has_activity = bool(melding.lines) or melding.fastsatt_merverdiavgift != ZERO
    return _TermSnapshot(
        termin=melding.termin,
        sales_basis=sales_basis,
        net_vat=melding.fastsatt_merverdiavgift,
        code_amounts=code_amounts,
        has_activity=has_activity,
    )


def _snapshot_from_filing(termin: Termin, filing: MvaFiling) -> _TermSnapshot:
    sales_basis = ZERO
    code_amounts: dict[str, Decimal] = {}
    for raw in filing.lines or []:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("mva_kode") or "").strip()
        if not code:
            continue
        grunnlag_raw = raw.get("grunnlag")
        grunnlag = _parse_decimal(grunnlag_raw) if grunnlag_raw is not None else None
        mva = _parse_decimal(raw.get("merverdiavgift"))
        if kind_of(code) is CodeKind.UTGAAENDE and grunnlag is not None:
            sales_basis += grunnlag
        magnitude = abs(mva)
        if magnitude == ZERO and grunnlag is not None:
            magnitude = abs(grunnlag)
        if magnitude > ZERO:
            code_amounts[code] = code_amounts.get(code, ZERO) + magnitude
    net_vat = _parse_decimal(filing.fastsatt_merverdiavgift)
    return _TermSnapshot(
        termin=termin,
        sales_basis=sales_basis,
        net_vat=net_vat,
        code_amounts=code_amounts,
        has_activity=True,
    )


def _previous_termin(termin: Termin) -> Termin | None:
    """The immediately preceding termin of the same length, stepping across years."""
    if termin.index > 1:
        return Termin(termin.period_type, termin.year, termin.index - 1)
    if termin.year <= 2000:
        return None
    return Termin(termin.period_type, termin.year - 1, termin.period_type.per_year)


async def _ledger_vat_balances(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    *,
    exclude_closed_omvendt: bool = False,
) -> tuple[Decimal, Decimal]:
    """Non-settlement term balances on 2700 (output) and 2710/2711 (input).

    Delegates to :func:`myntos.domain.mva.service.vat_balances` so
    ``/mva/avstemming`` and ``/mva/termin`` apply identical settlement and
    closed-``omvendtAvgiftsplikt`` exclusions.
    """
    balances = await mva_service.vat_balances(
        db,
        company,
        termin,
        include_settlement=False,
        exclude_closed_omvendt=exclude_closed_omvendt,
    )
    return balances.output, balances.input + balances.import_input


async def _uncoded_vat_vouchers(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    accounts: tuple[str, ...],
) -> list[str]:
    """Voucher ids touching ``accounts`` in ``termin`` with no reportable tax code."""
    # Include gl_posting_date in the SELECT list: PostgreSQL requires every
    # ORDER BY expression of SELECT DISTINCT to appear in the projection.
    vat_tx_rows = (
        await db.execute(
            select(Transaction.id, Transaction.transaction_id, Transaction.gl_posting_date)
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= termin.start,
                Transaction.gl_posting_date <= termin.end,
                Account.account_number.in_(accounts),
                *ledger_service.not_a_settlement(),
                Transaction.id.not_in(settlement_module._all_linked_settlement_vouchers(company)),
            )
            .distinct()
            .order_by(Transaction.gl_posting_date, Transaction.id)
        )
    ).all()
    if not vat_tx_rows:
        return []
    tx_ids = [int(tx_pk) for tx_pk, _, _ in vat_tx_rows]
    coded_pks = set(
        (
            await db.scalars(
                select(TransactionLine.transaction_pk)
                .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
                .where(
                    TransactionLine.transaction_pk.in_(tx_ids),
                    TaxCode.company_id == company.id,
                    TaxCode.is_reportable.is_(True),
                )
                .distinct()
            )
        ).all()
    )
    return [str(voucher_no) for tx_pk, voucher_no, _ in vat_tx_rows if int(tx_pk) not in coded_pks]


async def _settlement_account_balance(db: AsyncSession, company: Company) -> Decimal:
    """Cumulative posted balance on 2740 Oppgjørskonto mva (credit - debit; positive = owed)."""
    return await mva_service.settlement_account_balance(db, company)


async def _expected_not_yet_due_2740(
    db: AsyncSession,
    company: Company,
    *,
    today: date,
) -> Decimal:
    """Unpaid 2740 balances belonging to settled returns whose payment deadline is not yet past."""
    closing_statuses = tuple(s.value for s in FilingStatus if s.closes_term)
    filings = list(
        (
            await db.scalars(
                select(MvaFiling)
                .where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.status.in_(closing_statuses),
                )
                .options(selectinload(MvaFiling.elsewhere))
                .order_by(MvaFiling.id.desc())
            )
        ).all()
    )
    if not filings:
        return ZERO
    # Group all closed returns per (year, period_type, period_index, category),
    # newest first, so a zero-VAT-diff correction (whose own settlement_transaction_pk
    # is None) still sees the active 2740 settlement posted by an earlier filing in
    # the same term's chain.
    by_term: dict[tuple[int, str, int, str], list[MvaFiling]] = {}
    for filing in filings:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        by_term.setdefault(key, []).append(filing)

    not_due_chains = [
        chain
        for chain in by_term.values()
        if mva_service.termin_of_filing(chain[0]).deadline(Meldingskategori(chain[0].category))
        >= today
    ]
    if not not_due_chains:
        return ZERO

    # Only terms with at least one active (non-reversed) settlement onto 2740
    # across their closed filing chain explain an open 2740 balance.
    linked_pks: list[int] = []
    for chain in not_due_chains:
        for filing in chain:
            if filing.settlement_transaction_pk is not None:
                linked_pks.append(filing.settlement_transaction_pk)
            if filing.elsewhere is not None and filing.elsewhere.voucher_pk is not None:
                linked_pks.append(filing.elsewhere.voucher_pk)
    if not linked_pks:
        return ZERO
    settlement_info = await mva_service.settlement_voucher_info(db, company, linked_pks)

    def _has_active_settlement(filing: MvaFiling) -> bool:
        for pk in (
            filing.settlement_transaction_pk,
            filing.elsewhere.voucher_pk if filing.elsewhere is not None else None,
        ):
            if pk is not None:
                info = settlement_info.get(pk)
                if info is not None and not info.is_reversed:
                    return True
        return False

    candidates = [
        chain[0] for chain in not_due_chains if any(_has_active_settlement(f) for f in chain)
    ]
    if not candidates:
        return ZERO
    payments = await mva_service.payments(db, company, candidates)
    return sum((payments[f.id].unpaid for f in candidates if f.id in payments), start=ZERO)


async def _earliest_posting_date(db: AsyncSession, company: Company) -> date | None:
    """First posted transaction date in this company's ledger, or None if empty."""
    found: date | None = await db.scalar(
        select(func.min(Transaction.gl_posting_date))
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id, Transaction.posted_at.is_not(None))
    )
    return found


async def _prior_snapshots(
    db: AsyncSession,
    company: Company,
    termin: Termin,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
) -> list[_TermSnapshot]:
    """Up to 3 preceding terms (newest first) with filed or booked activity for ``chosen``."""
    candidates: list[Termin] = []
    cursor = _previous_termin(termin)
    while cursor is not None and len(candidates) < PRIOR_LOOKBACK_TERMS:
        if chosen.valid_from is not None and cursor.end < chosen.valid_from:
            break
        candidates.append(cursor)
        cursor = _previous_termin(cursor)
    if not candidates:
        return []

    years = sorted({t.year for t in candidates})
    closing = await mva_service.closing_filings(db, company, chosen, setup, years)
    snapshots: list[_TermSnapshot] = []
    for prior in candidates:
        closed = closing.get((prior.year, prior.index))
        if (
            closed is not None
            and closed.period_type == prior.period_type.value
            and FilingStatus(closed.status).is_filed
        ):
            snapshots.append(_snapshot_from_filing(prior, closed))
            continue
        try:
            prior_melding = await mva_service.build_melding(db, company, prior, chosen, setup)
        except MeldingNotBuildableError:
            continue
        snap = _snapshot_from_melding(prior_melding)
        if snap.has_activity:
            snapshots.append(snap)
    return snapshots


async def _unbooked_inbox_bills(
    db: AsyncSession, company: Company, termin: Termin
) -> tuple[int, Decimal | None, list[str]]:
    """Unbooked (``status = 'ny'``) supplier bills in Mottatt (EHF + email) dated in ``termin``."""
    ehf_rows = list(
        (
            await db.scalars(
                select(PeppolIncomingDocument)
                .where(
                    PeppolIncomingDocument.company_id == company.id,
                    PeppolIncomingDocument.status == IncomingStatus.NY,
                )
                .order_by(PeppolIncomingDocument.issue_date, PeppolIncomingDocument.id)
            )
        ).all()
    )
    mail_rows = list(
        (
            await db.scalars(
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.status == MailDocumentStatus.NY,
                )
                .order_by(IncomingMailDocument.received_at, IncomingMailDocument.id)
            )
        ).all()
    )

    count = 0
    total_gross = ZERO
    has_gross = False
    has_non_nok = False
    refs: list[str] = []

    for doc in ehf_rows:
        bill_date = doc.issue_date or as_utc(doc.received_at).astimezone(_OSLO).date()
        if termin.contains(bill_date):
            count += 1
            if doc.gross_amount is not None:
                # Never mix foreign-currency EHF totals (e.g. EUR/USD) into a NOK sum.
                if (doc.currency or "NOK").strip().upper() != "NOK":
                    has_non_nok = True
                else:
                    total_gross += doc.gross_amount
                    has_gross = True
            label = doc.invoice_number.strip() if doc.invoice_number else ""
            if label and len(refs) < _MAX_REFS:
                refs.append(label)

    for mail in mail_rows:
        mail_date = as_utc(mail.received_at).astimezone(_OSLO).date()
        if termin.contains(mail_date):
            count += 1
            if len(refs) < _MAX_REFS and mail.filename:
                refs.append(mail.filename)

    return count, (total_gross if (has_gross and not has_non_nok) else None), refs


def _format_refs(refs: list[str], *, en: bool = False) -> str | None:
    if not refs:
        return None
    shown = refs[:_MAX_REFS]
    suffix = (
        f" (+{len(refs) - _MAX_REFS} {'more' if en else 'til'})" if len(refs) > _MAX_REFS else ""
    )
    return ", ".join(shown) + suffix


async def reconcile_term(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    termin_index: int,
    naering: str | None = None,
    today: date | None = None,
) -> ReconciliationResult:
    """Run all deterministic pre-filing MVA checks for one company and term."""
    setup = await naering_module.load(db, company)
    chosen = await mva_service.effective_naering_for_year(
        db, company, setup.get(naering), setup, year
    )
    termin = chosen.termin(year, termin_index)
    from myntos.domain.faktura.payments import today_in_norway

    as_of = today or today_in_norway()

    try:
        melding: Melding | None = await mva_service.build_melding(
            db, company, termin, chosen, setup
        )
    except MeldingNotBuildableError:
        melding = None

    # Compare VAT accounts against all coded lines in the term's dates when the
    # company files two meldinger (the VAT accounts hold both together).
    if setup.is_split:
        try:
            account_melding: Melding | None = await mva_service.build_all_naeringer(
                db, company, termin
            )
        except MeldingNotBuildableError:
            account_melding = melding
    else:
        account_melding = melding

    is_omvendt = chosen.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
    utgaaende_konto, inngaaende_konto = await _ledger_vat_balances(
        db, company, termin, exclude_closed_omvendt=not is_omvendt
    )
    utgaaende_melding = account_melding.booked_output_vat if account_melding is not None else ZERO
    inngaaende_melding = account_melding.booked_input_vat if account_melding is not None else ZERO
    utgaaende_diff = utgaaende_konto - utgaaende_melding
    inngaaende_diff = inngaaende_konto - inngaaende_melding
    differanse = (utgaaende_konto - inngaaende_konto) - (utgaaende_melding - inngaaende_melding)

    oppgjorskonto_saldo = await _settlement_account_balance(db, company)

    en = is_english()
    findings: list[Finding] = []

    # --- 1. Ledger vs. Melding balance check -----------------------------------------
    registered_in_termin = vatstatus.was_registered_during(company, termin.start, termin.end)
    if (
        not registered_in_termin
        and not is_omvendt
        and (utgaaende_konto != ZERO or inngaaende_konto != ZERO)
    ):
        findings.append(
            Finding(
                kode="mva_uten_registrering",
                alvor="advarsel",
                tittel=(
                    "VAT posted on a company that is not VAT-registered"
                    if en
                    else "Mva er ført på et selskap uten mva-registrering"
                ),
                forklaring=(
                    (
                        f"This company is not registered in the Norwegian VAT Register, yet "
                        f"{_fmt_nok(utgaaende_konto, en=True)} is posted to account 2700 and "
                        f"{_fmt_nok(inngaaende_konto, en=True)} to account 2710/2711 in this "
                        "period. Check VAT registration or the underlying vouchers."
                    )
                    if en
                    else (
                        "Selskapet er ikke registrert i Merverdiavgiftsregisteret, men det er "
                        f"ført {_fmt_nok(utgaaende_konto)} på konto 2700 og "
                        f"{_fmt_nok(inngaaende_konto)} på konto 2710/2711 i terminen. "
                        "Kontroller mva-registreringen eller bilagene."
                    )
                ),
                belop=utgaaende_konto - inngaaende_konto,
                referanse="2700 / 2710",
            )
        )

    if utgaaende_diff != ZERO:
        uncoded_out = await _uncoded_vat_vouchers(db, company, termin, OUTPUT_VAT_ACCOUNTS)
        ref = _format_refs(uncoded_out, en=en)
        if en:
            voucher_hint = (
                f" Check vouchers without a VAT code: {ref}."
                if ref
                else " Check manual entries posted directly to account 2700 without a VAT code."
            )
            title_out = "Discrepancy between account 2700 and output VAT on the return"
            expl_out = (
                f"Account 2700 shows {_fmt_nok(utgaaende_konto, en=True)} for the period, while "
                f"the return has {_fmt_nok(utgaaende_melding, en=True)} "
                f"(difference {_fmt_nok(utgaaende_diff, en=True)}).{voucher_hint}"
            )
        else:
            voucher_hint = (
                f" Sjekk bilag uten mva-kode: {ref}."
                if ref
                else " Sjekk manuelle føringer direkte på konto 2700 uten mva-kode."
            )
            title_out = "Avvik mellom konto 2700 og utgående mva i meldingen"
            expl_out = (
                f"Konto 2700 viser {_fmt_nok(utgaaende_konto)} i terminen, mens meldingen har "
                f"{_fmt_nok(utgaaende_melding)} (avvik {_fmt_nok(utgaaende_diff)})."
                f"{voucher_hint}"
            )
        findings.append(
            Finding(
                kode="avvik_utgaaende_konto",
                alvor="advarsel",
                tittel=title_out,
                forklaring=expl_out,
                belop=utgaaende_diff,
                referanse=ref or OUTPUT_VAT_ACCOUNT,
            )
        )

    if inngaaende_diff != ZERO:
        uncoded_in = await _uncoded_vat_vouchers(db, company, termin, INPUT_VAT_ACCOUNTS)
        ref = _format_refs(uncoded_in, en=en)
        if en:
            voucher_hint = (
                f" Check vouchers without a VAT code: {ref}."
                if ref
                else (
                    " Check manual entries posted directly to account 2710/2711 without a VAT code."
                )
            )
            title_in = "Discrepancy between account 2710/2711 and input VAT on the return"
            expl_in = (
                f"Account 2710/2711 shows {_fmt_nok(inngaaende_konto, en=True)} for the period, "
                f"while the return has {_fmt_nok(inngaaende_melding, en=True)} "
                f"(difference {_fmt_nok(inngaaende_diff, en=True)}).{voucher_hint}"
            )
        else:
            voucher_hint = (
                f" Sjekk bilag uten mva-kode: {ref}."
                if ref
                else " Sjekk manuelle føringer direkte på konto 2710/2711 uten mva-kode."
            )
            title_in = "Avvik mellom konto 2710/2711 og inngående mva i meldingen"
            expl_in = (
                f"Konto 2710/2711 viser {_fmt_nok(inngaaende_konto)} i terminen, mens "
                f"meldingen har {_fmt_nok(inngaaende_melding)} "
                f"(avvik {_fmt_nok(inngaaende_diff)}).{voucher_hint}"
            )
        findings.append(
            Finding(
                kode="avvik_inngaaende_konto",
                alvor="advarsel",
                tittel=title_in,
                forklaring=expl_in,
                belop=inngaaende_diff,
                referanse=ref or INPUT_VAT_ACCOUNT,
            )
        )

    # --- 2. Unsettled prior MVA terms & open 2740 balance ----------------------------
    if (registered_in_termin or is_omvendt) and termin.index > 1:
        earliest = await _earliest_posting_date(db, company)
        if earliest is not None:
            snapshot = await ledger_service.get_register_snapshot(db, company=company)
            snapshot_unit = (
                snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else None
            )
            closing_year = await mva_service.closing_filings(
                db, company, chosen, setup, [termin.year]
            )
            unsettled_prior: list[Termin] = []
            for prior in terminer(chosen.period_type, termin.year):
                if prior.index >= termin.index:
                    break
                if chosen.valid_from is not None and prior.end < chosen.valid_from:
                    continue
                if prior.end >= as_of:
                    continue
                # Do not flag terms from before the company was VAT-registered
                # (or after deregistration).
                if not is_omvendt and not vatstatus.was_registered_during(
                    company, prior.start, prior.end, register_unit=snapshot_unit
                ):
                    continue
                # Do not flag terms from before the company had any books at all.
                if earliest > prior.end:
                    continue
                if (prior.year, prior.index) not in closing_year:
                    unsettled_prior.append(prior)
            if unsettled_prior:
                count_u = len(unsettled_prior)
                labels = ", ".join(p.label for p in unsettled_prior)
                if en:
                    title = (
                        f"1 earlier period in {termin.year} has not been filed"
                        if count_u == 1
                        else f"{count_u} earlier periods in {termin.year} have not been filed"
                    )
                    expl_prior = (
                        f"The following earlier periods in {termin.year} do not have a filed "
                        f"VAT return: {labels}. Submit them or mark them as filed from another "
                        "program before continuing."
                    )
                    ref_prior = ", ".join(f"Period {p.index}" for p in unsettled_prior)
                else:
                    title = (
                        f"1 tidligere termin i {termin.year} er ikke levert"
                        if count_u == 1
                        else f"{count_u} tidligere terminer i {termin.year} er ikke levert"
                    )
                    expl_prior = (
                        f"Følgende tidligere terminer i {termin.year} står uten levert "
                        f"mva-melding: {labels}. Lever eller merk dem som levert fra et "
                        "annet program før du går videre."
                    )
                    ref_prior = ", ".join(f"{p.index}. termin" for p in unsettled_prior)
                findings.append(
                    Finding(
                        kode="uoppgjorte_tidligere_terminer",
                        alvor="advarsel",
                        tittel=title,
                        forklaring=expl_prior,
                        belop=None,
                        referanse=ref_prior,
                    )
                )

    expected_open_2740 = await _expected_not_yet_due_2740(db, company, today=as_of)
    unexpected_2740 = oppgjorskonto_saldo - expected_open_2740
    if oppgjorskonto_saldo != ZERO and unexpected_2740 != ZERO:
        if en:
            direction = (
                "owed to Skatteetaten"
                if oppgjorskonto_saldo > ZERO
                else "refundable from Skatteetaten"
            )
            title_2740 = "Unexpected open balance on account 2740 VAT settlement"
            expl_2740 = (
                f"Account 2740 (VAT settlement account) has an open balance of "
                f"{_fmt_nok(abs(oppgjorskonto_saldo), en=True)} ({direction}) not explained by "
                "a recently filed period before its payment deadline. Check whether a previous "
                "VAT settlement is missing payment or reconciliation."
            )
        else:
            direction = (
                "skyldig til Skatteetaten"
                if oppgjorskonto_saldo > ZERO
                else "til gode fra Skatteetaten"
            )
            title_2740 = "Uventet åpen saldo på 2740 Oppgjørskonto mva"
            expl_2740 = (
                f"Konto 2740 Oppgjørskonto merverdiavgift har en åpen saldo på "
                f"{_fmt_nok(abs(oppgjorskonto_saldo))} ({direction}) som ikke forklares av "
                "en nylig levert termin før betalingsfrist. Kontroller om et tidligere "
                "mva-oppgjør mangler betaling eller avstemming."
            )
        findings.append(
            Finding(
                kode="aapen_oppgjorskonto",
                alvor="advarsel",
                tittel=title_2740,
                forklaring=expl_2740,
                belop=oppgjorskonto_saldo,
                referanse=VAT_SETTLEMENT_ACCOUNT,
            )
        )

    # --- 3. Prior-period pattern deviations ------------------------------------------
    prior_snaps = await _prior_snapshots(db, company, termin, chosen, setup)
    if melding is not None and prior_snaps:
        findings.extend(
            prior_deviation_findings(
                termin_label=termin.label,
                current_snap=_snapshot_from_melding(melding),
                prior_snaps=prior_snaps,
                en=en,
            )
        )

    # --- 4. Exemption sanity & unbooked Mottatt bills --------------------------------
    if registered_in_termin and melding is not None:
        exempt_lines = [
            line
            for line in melding.lines
            if line.mva_kode in EXEMPT_SALES_CODES
            and line.grunnlag is not None
            and line.grunnlag != ZERO
        ]
        if exempt_lines:
            exempt_total = sum((ln.grunnlag or ZERO for ln in exempt_lines), start=ZERO)
            codes_used = sorted({ln.mva_kode for ln in exempt_lines})
            codes_text = ", ".join(codes_used)
            findings.append(
                Finding(
                    kode="fritatt_eller_unntatt_salg",
                    alvor="info",
                    tittel=(
                        "Zero-rated or VAT-exempt sales in this period"
                        if en
                        else "Salg med mva-fritak eller unntak i terminen"
                    ),
                    forklaring=(
                        (
                            f"{_fmt_nok(exempt_total, en=True)} in sales was booked with VAT code "
                            f"{codes_text} (0% VAT) on a VAT-registered company. Verify that the "
                            "basis for zero-rating or exemption (for example exports or exempt "
                            "turnover) is documented."
                        )
                        if en
                        else (
                            f"Det er ført {_fmt_nok(exempt_total)} i salg med mva-kode "
                            f"{codes_text} (0 % mva) på et mva-registrert selskap. Kontroller "
                            "at grunnlaget for fritak eller unntak (for eksempel utførsel eller "
                            "unntatt omsetning) "
                            "er dokumentert."
                        )
                    ),
                    belop=exempt_total,
                    referanse=f"Code {codes_text}" if en else f"Kode {codes_text}",
                )
            )

    unbooked_count, unbooked_total, unbooked_refs = await _unbooked_inbox_bills(db, company, termin)
    if unbooked_count > 0:
        if en:
            title = (
                "1 unbooked supplier invoice in Inbox"
                if unbooked_count == 1
                else f"{unbooked_count} unbooked supplier invoices in Inbox"
            )
            amount_note = (
                f" totalling {_fmt_nok(unbooked_total, en=True)}" if unbooked_total else ""
            )
            doc_phrase = (
                "1 unbooked document"
                if unbooked_count == 1
                else f"{unbooked_count} unbooked documents"
            )
            verb = "is" if unbooked_count == 1 else "are"
            expl_unbooked = (
                f"There {verb} {doc_phrase}{amount_note} in Inbox "
                f"dated in {termin.label}. Book them before submitting the VAT return if they "
                "entitle the company to input VAT deduction in this period."
            )
            ref_unbooked = _format_refs(unbooked_refs, en=True) or "Inbox"
        else:
            title = (
                "1 ubokført leverandørfaktura i Innboks"
                if unbooked_count == 1
                else f"{unbooked_count} ubokførte leverandørfakturaer i Innboks"
            )
            amount_note = f" på til sammen {_fmt_nok(unbooked_total)}" if unbooked_total else ""
            doc_phrase = (
                "1 ubokført dokument"
                if unbooked_count == 1
                else f"{unbooked_count} ubokførte dokumenter"
            )
            expl_unbooked = (
                f"Det ligger {doc_phrase}{amount_note} i Innboks "
                f"datert i {termin.label}. Bokfør dem før du sender mva-meldingen hvis de "
                "gir fradrag for inngående mva i denne terminen."
            )
            ref_unbooked = _format_refs(unbooked_refs) or "Innboks"
        findings.append(
            Finding(
                kode="ubokforte_innkommende_fakturaer",
                alvor="advarsel",
                tittel=title,
                forklaring=expl_unbooked,
                belop=unbooked_total,
                referanse=ref_unbooked,
            )
        )

    # Sort warnings before informational items, keeping check order within each group.
    ordered = tuple(sorted(findings, key=lambda f: 0 if f.alvor == "advarsel" else 1))
    return ReconciliationResult(
        year=termin.year,
        termin=termin.index,
        label=termin.label,
        naering=chosen.category.value,
        utgaaende_konto=utgaaende_konto,
        utgaaende_melding=utgaaende_melding,
        inngaaende_konto=inngaaende_konto,
        inngaaende_melding=inngaaende_melding,
        differanse=differanse,
        oppgjorskonto_saldo=oppgjorskonto_saldo,
        sammenlignet_med_terminer=len(prior_snaps),
        funn=ordered,
    )
