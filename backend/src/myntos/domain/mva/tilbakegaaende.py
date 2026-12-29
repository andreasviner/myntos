"""Tilbakegående avgiftsoppgjør (merverdiavgiftsloven § 8-6).

When a business registers in Merverdiavgiftsregisteret, mval § 8-6 allows it to
reclaim input VAT on goods, services, and operating assets purchased up to
three years prior to registration that remain directly in use for the taxable
business (not already resold or consumed in unregistered turnover prior to
registration, and excluding real estate capital goods governed by chapter 9).

Accounting treatment:
    Before registration, each purchase was booked gross (VAT included, code 0)
    onto its expense or asset account (for example 4000, 6500, 6810, or 1250).
    Reclaiming that VAT posts one balanced, immutable voucher in journal
    ``MVAJ`` (``voucher_type='mva_tilbakegaaende'``) dated on or after
    ``vat_registered_from``::

        2710 Inngående merverdiavgift   D  2 500,00
        6500 Verktøy og inventar        K  2 500,00  ← kode 1 (debit_tax=2 500)

    Putting the SAF-T tax fields on the credit cost/asset line (with
    ``debit_tax_amount = vat_amount`` and ``vat_specification = None``) matches
    the pattern already used by :mod:`myntos.domain.mva.adjustments` so:

    - ``melding.aggregate`` reports the claim as ordinary input VAT under codes
      ``1``, ``11``, ``12``, or ``13`` (Skatteetaten's MVA-melding has no
      separate ``spesifikasjon`` enum for § 8-6; filers note it in ``merknad``);
    - ``reconciliation`` balances 2710 against the melding to 0.00 kr;
    - SAF-T validation sees no tax information sitting directly on 2710;
    - Reversing the voucher via :func:`reverse_retroactive_claim` mirrors every
      line and automatically frees the linked source purchases to be reclaimed
      with corrected figures.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CLOSING_JOURNAL_ID,
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OTHER_SHORT_TERM_DEBT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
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
from myntos.domain.mva.adjustments import (
    ADJUSTMENT_JOURNAL_ID,
    _check_amount,
    _journal,
    _line,
)
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import (
    AdjustmentNotFoundError,
    InvalidAdjustmentError,
    NotVatRegisteredError,
)
from myntos.domain.mva.models import MvaRetroactiveClaim

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_MAX_PG_INT32 = 2_147_483_647
_STD_RATE = Decimal("0.25")
_MAX_GROSS_AMOUNT = Decimal("999999999999.99")

#: Voucher type for tilbakegående avgiftsoppgjør postings in journal MVAJ.
RETROACTIVE_VOUCHER_TYPE = "mva_tilbakegaaende"

#: Input VAT codes permitted on a § 8-6 retroactive claim (25 %, 15 %, 11.11 %, 12 %).
RETROACTIVE_TAX_CODES: frozenset[str] = frozenset({"1", "11", "12", "13"})

#: Statutory § 8-6 lookback window: up to three years before VAT registration.
RETROACTIVE_LOOKBACK_YEARS = 3

#: Maximum items accepted in one consolidated tilbakegående avgiftsoppgjør voucher.
MAX_RETROACTIVE_ITEMS = 100

#: Account prefixes automatically scanned for eligible pre-registration purchases.
_CANDIDATE_ACCOUNT_PREFIXES: tuple[str, ...] = ("12", "14", "4", "6", "7")

#: Accounts omitted from auto-suggestions because they normally carry no Norwegian VAT
#: (insurance, bank fees, rounding, bad debts, payroll/tax). Manual entry still works.
_AUTO_EXCLUDED_ACCOUNTS: frozenset[str] = frozenset({"7500", "7740", "7770", "7830"})

#: Balance/VAT accounts that can never be credited as the contra account in § 8-6.
_BLOCKED_CONTRA_ACCOUNTS: frozenset[str] = frozenset(
    {
        INPUT_VAT_ACCOUNT,
        OUTPUT_VAT_ACCOUNT,
        IMPORT_INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
        RECEIVABLES_ACCOUNT,
        PAYABLES_ACCOUNT,
        OTHER_SHORT_TERM_DEBT_ACCOUNT,
        "1900",
        "1920",
        "2385",
    }
)


def years_before(anchor: date, years: int) -> date:
    """Return the date ``years`` calendar years prior to ``anchor`` (clamping Feb 29 -> Feb 28)."""
    target_year = anchor.year - years
    if target_year < 1:
        return date.min
    try:
        return anchor.replace(year=target_year)
    except ValueError:
        return date(target_year, 2, 28)


def suggested_vat_from_gross(gross: Decimal, rate: Decimal = _STD_RATE) -> Decimal:
    """Estimate recoverable VAT embedded in a gross purchase (``gross * rate / (1 + rate)``)."""
    if gross <= ZERO or rate <= ZERO:
        return ZERO
    return (gross * rate / (Decimal("1") + rate)).quantize(_ORE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RetroactiveItemInput:
    """One purchase item to include in a tilbakegående avgiftsoppgjør voucher."""

    account_number: str
    tax_code: str
    vat_amount: Decimal
    description: str
    source_transaction_id: int | None = None
    original_gross_amount: Decimal | None = None


@dataclass(frozen=True)
class RetroactiveCandidate:
    """One pre-registration purchase voucher eligible for § 8-6 VAT deduction."""

    source_transaction_id: int
    voucher_no: str
    occurred_on: date
    account_number: str
    account_description: str
    description: str
    gross_amount: Decimal
    suggested_tax_code: str
    suggested_vat_amount: Decimal


@dataclass(frozen=True)
class RetroactiveClaimItemView:
    """One item recorded inside a posted tilbakegående avgiftsoppgjør voucher."""

    id: int
    source_transaction_id: int | None
    account_number: str
    tax_code: str
    vat_amount: Decimal
    original_gross_amount: Decimal | None
    description: str


@dataclass(frozen=True)
class RetroactiveClaimVoucherView:
    """One posted ``mva_tilbakegaaende`` voucher (or its reversal)."""

    id: int
    voucher_no: str
    occurred_on: date
    description: str
    total_vat: Decimal
    item_count: int
    is_reversal: bool
    reversed_by_id: int | None
    items: tuple[RetroactiveClaimItemView, ...]


@dataclass(frozen=True)
class RetroactiveState:
    """Full § 8-6 overview: eligible pre-registration purchases, posted claims, and totals."""

    window_start: date
    window_end: date
    candidates: tuple[RetroactiveCandidate, ...]
    estimated_recoverable_vat: Decimal
    claims: tuple[RetroactiveClaimVoucherView, ...]
    total_claimed_vat: Decimal
    suggested_melding_merknad: str | None


def _format_kr_nb(amount: Decimal) -> str:
    whole = int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return f"{whole:,}".replace(",", " ") + " kr"


async def _active_claimed_source_ids(
    db: AsyncSession, company: Company
) -> tuple[set[int], dict[int, list[MvaRetroactiveClaim]]]:
    """Return source voucher IDs held by non-reversed claims and all claims grouped by tx id."""
    rows = list(
        await db.scalars(
            select(MvaRetroactiveClaim)
            .where(MvaRetroactiveClaim.company_id == company.id)
            .order_by(MvaRetroactiveClaim.id.asc())
        )
    )
    by_tx: dict[int, list[MvaRetroactiveClaim]] = {}
    for row in rows:
        by_tx.setdefault(row.transaction_pk, []).append(row)
    tx_ids = list(by_tx.keys())
    reversals = await ledger_service._reversal_map(db, tx_ids) if tx_ids else {}
    claimed_sources: set[int] = set()
    for tx_id, tx_rows in by_tx.items():
        if tx_id in reversals:
            continue
        for row in tx_rows:
            if row.source_transaction_pk is not None:
                claimed_sources.add(row.source_transaction_pk)
    return claimed_sources, by_tx


async def list_retroactive_state(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
    register_unit: Mapping[str, object] | None = None,
) -> RetroactiveState:
    """Scan eligible pre-registration purchases (3-year § 8-6 window) and list posted claims."""
    today = as_of or oslo_today()
    reg_from = effective_registered_from(company, register_unit)
    is_registered_today = registered_on(company, today)
    if is_registered_today and reg_from is not None:
        window_end = reg_from
        window_start = years_before(reg_from, RETROACTIVE_LOOKBACK_YEARS)
        exclusive_end = True
    else:
        # Before registration (or if deregistered / registered without an explicit start date),
        # preview purchases from the last 3 years up to today, excluding entries on or before
        # a prior vat_registered_until so deregistered periods are never suggested again.
        window_end = today
        window_start = years_before(today, RETROACTIVE_LOOKBACK_YEARS)
        if company.vat_registered_until is not None and today > company.vat_registered_until:
            window_start = max(window_start, company.vat_registered_until + timedelta(days=1))
        exclusive_end = False

    claimed_sources, claims_by_tx = await _active_claimed_source_ids(db, company)

    # Fetch posted claim vouchers (and their reversals) in journal MVAJ.
    claim_txs = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == RETROACTIVE_VOUCHER_TYPE,
            )
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        )
    )
    claim_reversals = await ledger_service._reversal_map(db, [t.id for t in claim_txs])

    claim_views: list[RetroactiveClaimVoucherView] = []
    total_claimed_vat = ZERO
    for tx in claim_txs:
        is_reversal = tx.reverses_transaction_pk is not None
        reversed_by = claim_reversals.get(tx.id)
        tx_items = claims_by_tx.get(tx.id, [])
        # Compute net input VAT from 2710 lines on the voucher so reversals show negative VAT.
        vat_2710 = sum(
            (
                (ln.debit or ZERO) - (ln.credit or ZERO)
                for ln in tx.lines
                if ln.account.account_number == INPUT_VAT_ACCOUNT
            ),
            start=ZERO,
        )
        if not is_reversal and reversed_by is None:
            total_claimed_vat += vat_2710
        claim_views.append(
            RetroactiveClaimVoucherView(
                id=tx.id,
                voucher_no=tx.transaction_id,
                occurred_on=tx.transaction_date,
                description=tx.description,
                total_vat=vat_2710,
                item_count=len(tx_items) if tx_items else max(1, len(tx.lines) - 1),
                is_reversal=is_reversal,
                reversed_by_id=reversed_by,
                items=tuple(
                    RetroactiveClaimItemView(
                        id=item.id,
                        source_transaction_id=item.source_transaction_pk,
                        account_number=item.account_number,
                        tax_code=item.tax_code,
                        vat_amount=item.vat_amount,
                        original_gross_amount=item.original_gross_amount,
                        description=item.description,
                    )
                    for item in tx_items
                ),
            )
        )

    # Scan posted pre-registration purchase vouchers with uncoded/code-0 debit lines.
    date_upper = (
        Transaction.gl_posting_date < window_end
        if exclusive_end
        else Transaction.gl_posting_date <= window_end
    )
    raw_rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.transaction_id,
                Transaction.gl_posting_date,
                Transaction.description,
                Transaction.reverses_transaction_pk,
                Account.account_number,
                Account.description,
                Account.account_type,
                TransactionLine.debit,
                TaxCode.code,
            )
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .outerjoin(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in(
                    (OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID, ADJUSTMENT_JOURNAL_ID)
                ),
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.gl_posting_date >= window_start,
                date_upper,
                TransactionLine.debit > ZERO,
                (Transaction.voucher_type.is_(None))
                | (Transaction.voucher_type != SETTLEMENT_VOUCHER_TYPE),
            )
            .order_by(Transaction.gl_posting_date.desc(), Transaction.id.desc())
        )
    ).all()

    candidate_tx_ids = sorted({int(r[0]) for r in raw_rows})
    reversed_sources = (
        await ledger_service._reversal_map(db, candidate_tx_ids) if candidate_tx_ids else {}
    )
    # Match record_retroactive_claim's guard across ALL lines of each candidate
    # voucher (including credit lines and custom reportable codes) so a voucher
    # with any reportable or non-zero VAT code is never suggested only to 422.
    tx_has_reportable_vat: set[int] = set()
    if candidate_tx_ids:
        vat_coded_pks = await db.scalars(
            select(TransactionLine.transaction_pk)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                TransactionLine.transaction_pk.in_(candidate_tx_ids),
                TaxCode.company_id == company.id,
                TaxCode.is_reportable.is_(True) | (TaxCode.code != "0"),
            )
            .distinct()
        )
        tx_has_reportable_vat.update(int(pk) for pk in vat_coded_pks)

    # Group eligible uncoded debit lines per source voucher (in case one voucher
    # splits a purchase across multiple expense lines on the same account).
    grouped: dict[int, tuple[str, date, str, str, str, Decimal]] = {}
    for row in raw_rows:
        tx_pk = int(row[0])
        tax_code_str = row[9]
        if tax_code_str is not None and tax_code_str != "0":
            tx_has_reportable_vat.add(tx_pk)
            continue
        if tx_pk in tx_has_reportable_vat or tx_pk in reversed_sources or tx_pk in claimed_sources:
            continue
        acc_num = str(row[5])
        acc_type = row[7]
        if (
            acc_num in _AUTO_EXCLUDED_ACCOUNTS
            or acc_num in _BLOCKED_CONTRA_ACCOUNTS
            or acc_type not in {AccountType.KOSTNAD, AccountType.EIENDEL}
            or not acc_num.startswith(_CANDIDATE_ACCOUNT_PREFIXES)
        ):
            continue
        debit_amt = Decimal(row[8])
        if tx_pk not in grouped:
            grouped[tx_pk] = (
                str(row[1]),
                row[2],
                str(row[3] or ""),
                acc_num,
                str(row[6] or ""),
                debit_amt,
            )
        else:
            prev = grouped[tx_pk]
            grouped[tx_pk] = (prev[0], prev[1], prev[2], prev[3], prev[4], prev[5] + debit_amt)

    candidates: list[RetroactiveCandidate] = []
    estimated_total = ZERO
    for tx_pk, (v_no, posted_on, desc, acc_num, acc_desc, gross) in grouped.items():
        if tx_pk in tx_has_reportable_vat or gross <= ZERO:
            continue
        est_vat = suggested_vat_from_gross(gross)
        if est_vat <= ZERO:
            continue
        estimated_total += est_vat
        candidates.append(
            RetroactiveCandidate(
                source_transaction_id=tx_pk,
                voucher_no=v_no,
                occurred_on=posted_on,
                account_number=acc_num,
                account_description=acc_desc,
                description=desc,
                gross_amount=gross,
                suggested_tax_code="1",
                suggested_vat_amount=est_vat,
            )
        )

    suggested_merknad: str | None = None
    if total_claimed_vat > ZERO:
        suggested_merknad = (
            f"Inkluderer tilbakegående avgiftsoppgjør (mval § 8-6) på "
            f"{_format_kr_nb(total_claimed_vat)} for anskaffelser før mva-registrering."
        )

    return RetroactiveState(
        window_start=window_start,
        window_end=window_end,
        candidates=tuple(candidates),
        estimated_recoverable_vat=estimated_total,
        claims=tuple(claim_views),
        total_claimed_vat=total_claimed_vat,
        suggested_melding_merknad=suggested_merknad,
    )


async def record_retroactive_claim(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    items: Sequence[RetroactiveItemInput],
    description: str = "",
    created_by_user_id: int | None = None,
) -> RetroactiveClaimVoucherView:
    """Post a consolidated tilbakegående avgiftsoppgjør (§ 8-6) voucher in journal MVAJ."""
    if not items:
        raise InvalidAdjustmentError("velg minst ett kjøp å føre tilbakegående avgiftsoppgjør for")
    if len(items) > MAX_RETROACTIVE_ITEMS:
        raise InvalidAdjustmentError(
            f"du kan føre maksimalt {MAX_RETROACTIVE_ITEMS} linjer i ett tilbakegående oppgjør"
        )

    # Serialize retroactive § 8-6 input-VAT claims per company (Company ->
    # FinancialYear -> Journal) and refresh Company attributes under lock so
    # concurrent registration/category changes are observed before validating.
    from myntos.domain.mva import naering as naering_module

    company = await naering_module.lock_company(db, company)
    if company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        raise InvalidAdjustmentError(
            "tilbakegående avgiftsoppgjør gjelder alminnelig eller primærnærings-mva-melding, "
            "ikke omvendt avgiftsplikt"
        )
    if not registered_on(company, occurred_on):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {occurred_on.isoformat()}. "
            "Tilbakegående avgiftsoppgjør må bokføres på en dato fra og med registreringsdatoen"
        )
    # Auto-seed 2710 before locking FinancialYear so kontoplan.create_account
    # preserves ascending open-year FOR SHARE lock order.
    accounts = await ledger_service._accounts_by_number(db, company)
    if INPUT_VAT_ACCOUNT not in accounts:
        await kontoplan.ensure_seeded_account(db, company=company, number=INPUT_VAT_ACCOUNT)
        accounts = await ledger_service._accounts_by_number(db, company)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, occurred_on.year, on=occurred_on
    )

    claimed_sources, _ = await _active_claimed_source_ids(db, company)
    seen_sources: set[int] = set()
    reg_from = company.vat_registered_from
    if reg_from is None:
        snapshot = await ledger_service.get_register_snapshot(db, company=company)
        snapshot_unit = (
            snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else None
        )
        reg_from = effective_registered_from(company, snapshot_unit)
    lookback_floor = (
        years_before(reg_from, RETROACTIVE_LOOKBACK_YEARS) if reg_from is not None else None
    )

    tx_lines: list[TransactionLine] = []
    claim_rows_data: list[tuple[int | None, str, str, Decimal, Decimal | None, str]] = []
    total_vat = ZERO
    tax_cache: dict[str, tuple[TaxCode, Decimal]] = {}

    for idx, item in enumerate(items, start=1):
        code = item.tax_code.strip()
        if code not in RETROACTIVE_TAX_CODES:
            allowed = ", ".join(sorted(RETROACTIVE_TAX_CODES, key=int))
            raise InvalidAdjustmentError(
                f"tilbakegående avgiftsoppgjør bruker inngående mva-kode {allowed}, ikke {code!r}"
            )
        vat_amt = _check_amount(item.vat_amount, signed=False)

        acc_num = item.account_number.strip()
        if acc_num in _BLOCKED_CONTRA_ACCOUNTS:
            raise InvalidAdjustmentError(
                f"konto {acc_num} kan ikke brukes som motkonto i tilbakegående avgiftsoppgjør"
            )
        account = accounts.get(acc_num)
        if account is None:
            raise InvalidAdjustmentError(f"kontoplanen har ingen konto {acc_num}")
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {acc_num} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
            )
        if account.account_type not in {AccountType.KOSTNAD, AccountType.EIENDEL}:
            raise InvalidAdjustmentError(
                f"konto {acc_num} er ikke en kostnads- eller eiendelskonto"
            )

        orig_gross = item.original_gross_amount
        if orig_gross is not None:
            if not orig_gross.is_finite():
                raise InvalidAdjustmentError("opprinnelig kjøpsbeløp må være et gyldig beløp")
            if orig_gross < ZERO:
                raise InvalidAdjustmentError("opprinnelig kjøpsbeløp kan ikke være negativt")
            if orig_gross > _MAX_GROSS_AMOUNT:
                raise InvalidAdjustmentError(
                    "opprinnelig kjøpsbeløp overstiger maksimalt tillatt beløp"
                )
            try:
                quantized_gross = orig_gross.quantize(_ORE)
            except InvalidOperation as exc:
                raise InvalidAdjustmentError(
                    "opprinnelig kjøpsbeløp kan ha høyst to desimaler"
                ) from exc
            if orig_gross != quantized_gross:
                raise InvalidAdjustmentError("opprinnelig kjøpsbeløp kan ha høyst to desimaler")
            orig_gross = quantized_gross
        src_pk = item.source_transaction_id
        if src_pk is not None:
            if src_pk in seen_sources:
                raise InvalidAdjustmentError("samme kjøpsbilag kan ikke tas med to ganger")
            if src_pk in claimed_sources:
                raise InvalidAdjustmentError(
                    "dette bilaget er allerede med i et tilbakegående avgiftsoppgjør"
                )
            seen_sources.add(src_pk)
            src_tx = await ledger_service.get_voucher(db, company=company, voucher_pk=src_pk)
            if src_tx.posted_at is None:
                raise InvalidAdjustmentError("et upostert bilag kan ikke inngå i oppgjøret")
            src_journal_id = await db.scalar(
                select(Journal.journal_id).where(
                    Journal.id == src_tx.journal_id,
                    Journal.company_id == company.id,
                )
            )
            if src_journal_id in (OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID, ADJUSTMENT_JOURNAL_ID):
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} fra journal {src_journal_id} kan ikke inngå i "
                    "oppgjøret"
                )
            if src_tx.voucher_type == SETTLEMENT_VOUCHER_TYPE:
                raise InvalidAdjustmentError(
                    f"mva-oppgjørsbilag {src_tx.transaction_id} kan ikke inngå i oppgjøret"
                )
            if any(
                ln.tax_code is not None and (ln.tax_code.is_reportable or ln.tax_code.code != "0")
                for ln in src_tx.lines
            ):
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} er allerede bokført med mva og kan ikke "
                    "inngå i tilbakegående avgiftsoppgjør"
                )
            src_rev = await ledger_service._reversal_map(db, [src_tx.id])
            if src_tx.id in src_rev or src_tx.reverses_transaction_pk is not None:
                raise InvalidAdjustmentError("et reversert bilag kan ikke inngå i oppgjøret")
            if reg_from is not None and src_tx.gl_posting_date >= reg_from:
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} er datert "
                    f"{src_tx.gl_posting_date.isoformat()}, "
                    "som ikke er før mva-registreringsdatoen"
                )
            if src_tx.gl_posting_date > occurred_on:
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} er datert "
                    f"{src_tx.gl_posting_date.isoformat()}, "
                    f"som er etter oppgjørsdatoen {occurred_on.isoformat()}"
                )
            if lookback_floor is not None and src_tx.gl_posting_date < lookback_floor:
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} er eldre enn tre år før mva-registrering "
                    "(mval § 8-6)"
                )
            source_gross = sum(
                (
                    ln.debit or ZERO
                    for ln in src_tx.lines
                    if ln.account.account_type in {AccountType.KOSTNAD, AccountType.EIENDEL}
                    and ln.account.account_number not in _BLOCKED_CONTRA_ACCOUNTS
                    and (ln.debit or ZERO) > ZERO
                ),
                start=ZERO,
            )
            if source_gross <= ZERO:
                raise InvalidAdjustmentError(
                    f"bilag {src_tx.transaction_id} har ingen kostnads- eller eiendelslinjer "
                    "som kan inngå i tilbakegående avgiftsoppgjør"
                )
            if vat_amt >= source_gross:
                raise InvalidAdjustmentError(
                    f"mva-beløpet på bilag {src_tx.transaction_id} må være lavere enn "
                    "opprinnelig kjøpsbeløp"
                )
            if orig_gross is None:
                orig_gross = source_gross
        if orig_gross is not None and vat_amt >= orig_gross:
            raise InvalidAdjustmentError("mva-beløpet må være lavere enn opprinnelig kjøpsbeløp")

        if code not in tax_cache:
            tax_obj = await ledger_service._resolve_tax_code(db, company, code)
            tax_cache[code] = (tax_obj, posting.rate_on(tax_obj, occurred_on))
        tax_obj, rate = tax_cache[code]

        line_desc = (item.description.strip() or "Tilbakegående avgiftsoppgjør (§ 8-6)")[:255]
        credit_line = _line(str(idx), account, vat_amt, debit=False, text=line_desc)
        credit_line.tax_code = tax_obj
        credit_line.tax_rate = rate
        credit_line.tax_base = posting.quantize_money(vat_amt / rate) if rate > ZERO else vat_amt
        credit_line.debit_tax_amount = vat_amt
        credit_line.credit_tax_amount = ZERO
        credit_line.vat_specification = None
        tx_lines.append(credit_line)

        total_vat += vat_amt
        claim_rows_data.append((src_pk, acc_num, code, vat_amt, orig_gross, line_desc))

    voucher_text = (description.strip() or "Tilbakegående avgiftsoppgjør (mval § 8-6)")[:255]
    tx_lines.append(
        _line(
            str(len(tx_lines) + 1),
            accounts[INPUT_VAT_ACCOUNT],
            total_vat,
            debit=True,
            text=voucher_text,
        )
    )

    journal = await _journal(db, company)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=voucher_text,
        voucher_type=RETROACTIVE_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = tx_lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    created_claims: list[MvaRetroactiveClaim] = []
    for src_pk, acc_num, code, vat_amt, orig_gross, line_desc in claim_rows_data:
        row = MvaRetroactiveClaim(
            company_id=company.id,
            transaction_pk=transaction.id,
            source_transaction_pk=src_pk,
            occurred_on=occurred_on,
            account_number=acc_num,
            tax_code=code,
            vat_amount=vat_amt,
            original_gross_amount=orig_gross,
            description=line_desc,
        )
        db.add(row)
        created_claims.append(row)
    await db.flush()

    return RetroactiveClaimVoucherView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        description=transaction.description,
        total_vat=total_vat,
        item_count=len(created_claims),
        is_reversal=False,
        reversed_by_id=None,
        items=tuple(
            RetroactiveClaimItemView(
                id=row.id,
                source_transaction_id=row.source_transaction_pk,
                account_number=row.account_number,
                tax_code=row.tax_code,
                vat_amount=row.vat_amount,
                original_gross_amount=row.original_gross_amount,
                description=row.description,
            )
            for row in created_claims
        ),
    )


async def reverse_retroactive_claim(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    created_by_user_id: int | None,
) -> RetroactiveClaimVoucherView:
    """Reverse a posted tilbakegående avgiftsoppgjør voucher so source purchases unlock again."""
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise AdjustmentNotFoundError("finner ikke det tilbakegående avgiftsoppgjøret")
    found = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Transaction.id == voucher_pk,
            Journal.company_id == company.id,
            Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
            Transaction.voucher_type == RETROACTIVE_VOUCHER_TYPE,
        )
    )
    if found is None:
        raise AdjustmentNotFoundError("finner ikke det tilbakegående avgiftsoppgjøret")
    reversal = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=voucher_pk,
        created_by_user_id=created_by_user_id,
        allow_mvaj=True,
    )
    vat_2710 = sum(
        (
            (ln.debit or ZERO) - (ln.credit or ZERO)
            for ln in reversal.lines
            if ln.account.account_number == INPUT_VAT_ACCOUNT
        ),
        start=ZERO,
    )
    return RetroactiveClaimVoucherView(
        id=reversal.id,
        voucher_no=reversal.transaction_id,
        occurred_on=reversal.transaction_date,
        description=reversal.description,
        total_vat=vat_2710,
        item_count=max(1, len(reversal.lines) - 1),
        is_reversal=True,
        reversed_by_id=None,
        items=(),
    )
