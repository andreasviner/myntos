"""Business logic for accruals (periodisering).

Everything here follows the same transaction boundary as the rest of the domain
layer: nothing commits, so creating a schedule together with its reclassification
voucher and any due installments happens atomically or not at all.

**Posting date convention:** Every monthly release installment is dated the 1st
of its covered month (``YYYY-MM-01``). Using the 1st avoids month-length and
leap-year edge cases (28/29/30/31) and ensures that an installment covering the
current month is immediately due from day 1, so monthly reports in ``/analyse/``
and ``/regnskap/`` reflect the period's cost or revenue right away.

**VAT rule:** Per merverdiavgiftsloven, VAT is reported in full in the original
voucher's MVA term. Accrual vouchers therefore never carry a ``tax_code`` and
spread only the net amount.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.ledger import dimensions, kontoplan, parties, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    ACCRUAL_DEFERRAL_VOUCHER_TYPE,
    ACCRUAL_JOURNAL_DESCRIPTION,
    ACCRUAL_JOURNAL_ID,
    ACCRUAL_JOURNAL_TYPE,
    ACCRUAL_RELEASE_VOUCHER_TYPE,
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    PERIODISERING_ACCOUNTS_BY_NUMBER,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    AlreadyReversedError,
    InactiveAccountError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionValue,
    FinancialYear,
    Journal,
    Party,
    Transaction,
    TransactionLine,
)
from myntos.domain.periodisering.errors import (
    AccrualNotCancellableError,
    AccrualNothingToPostError,
    AccrualNothingToReverseError,
    AccrualScheduleNotFoundError,
    InvalidAccrualError,
)
from myntos.domain.periodisering.models import (
    AccrualInstallment,
    AccrualKind,
    AccrualSchedule,
    AccrualStatus,
    InstallmentStatus,
)

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

MIN_MONTHS = 2
MAX_MONTHS = 60
MIN_EXPLANATION = 10
MAX_EXPLANATION = 4000
MAX_DESCRIPTION = 255
MAX_NOTE = 1000
MAX_CANCEL_REASON = 500

_START_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")

DEFAULT_BALANCE_ACCOUNT: dict[AccrualKind, str] = {
    AccrualKind.FORSKUDDSBETALT_KOSTNAD: "1700",
    AccrualKind.FORSKUDDSFAKTURERT_INNTEKT: "2970",
}

_KIND_LABELS: dict[AccrualKind, str] = {
    AccrualKind.FORSKUDDSBETALT_KOSTNAD: "forskuddsbetalt kostnad",
    AccrualKind.FORSKUDDSFAKTURERT_INNTEKT: "forskuddsfakturert inntekt",
}

# Accounts with dedicated sub-ledger or statutory rules that must never be used
# as an accrual deferral balance account.
_FORBIDDEN_BALANCE_ACCOUNTS: frozenset[str] = (
    frozenset(
        {
            BANK_ACCOUNT,
            CASH_ACCOUNT,
            RECEIVABLES_ACCOUNT,
            PAYABLES_ACCOUNT,
            OUTPUT_VAT_ACCOUNT,
            INPUT_VAT_ACCOUNT,
            VAT_SETTLEMENT_ACCOUNT,
        }
    )
    | CLOSING_ACCOUNTS
)

_FORBIDDEN_RESULT_ACCOUNTS: frozenset[str] = (
    frozenset({OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT}) | CLOSING_ACCOUNTS
)


# --- Pure calculation helpers ----------------------------------------------------


@dataclass(frozen=True)
class PlannedInstallment:
    """One calculated monthly installment before persistence."""

    installment_no: int
    period_year: int
    period_month: int
    posting_date: date
    amount: Decimal


@dataclass(frozen=True)
class PreviewWarning:
    """A non-fatal notice or blocking issue surfaced during preview."""

    code: str
    blocking: bool
    message: str


@dataclass(frozen=True)
class ReclassificationPreview:
    """The upfront deferral voucher that will be posted when for_omklassifisering is True."""

    posting_date: date
    debit_account_number: str
    debit_account_description: str
    credit_account_number: str
    credit_account_description: str
    amount: Decimal


@dataclass(frozen=True)
class AccrualPreview:
    """Exact schedule calculation returned without writing anything to the database."""

    kind: AccrualKind
    description: str
    note: str | None
    total_amount: Decimal
    result_account_number: str
    result_account_description: str
    balance_account_number: str
    balance_account_description: str
    will_create_balance_account: bool
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification: ReclassificationPreview | None
    source_transaction_id: int | None
    source_voucher_no: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: tuple[int, ...]
    installments: list[PlannedInstallment]
    warnings: list[PreviewWarning]

    @property
    def postable(self) -> bool:
        return not any(w.blocking for w in self.warnings)


@dataclass(frozen=True)
class InstallmentView:
    """One installment read back with linked voucher numbers."""

    id: int
    installment_no: int
    period_year: int
    period_month: int
    posting_date: date
    amount: Decimal
    status: InstallmentStatus
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    posted_at: datetime | None
    reversed_at: datetime | None


@dataclass(frozen=True)
class ScheduleView:
    """One accrual schedule read back with derived totals and linked vouchers."""

    id: int
    company_id: int
    kind: AccrualKind
    status: AccrualStatus
    description: str
    note: str | None
    total_amount: Decimal
    result_account_number: str
    result_account_description: str | None
    balance_account_number: str
    balance_account_description: str | None
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification_date: date | None
    reclassification_transaction_id: int | None
    reclassification_voucher_no: str | None
    reclassification_reversal_transaction_id: int | None
    reclassification_reversal_voucher_no: str | None
    source_transaction_id: int | None
    source_voucher_no: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: tuple[int, ...]
    posted_count: int
    remaining_count: int
    cancelled_count: int
    reversed_count: int
    due_count: int
    posted_amount: Decimal
    remaining_amount: Decimal
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    installments: list[InstallmentView]


@dataclass(frozen=True)
class AccrualInput:
    """Validated request shape shared by preview and creation."""

    kind: AccrualKind
    description: str
    total_amount: Decimal
    result_account_number: str
    start_month: str
    months: int
    balance_account_number: str | None = None
    for_omklassifisering: bool = True
    reclassification_date: date | None = None
    source_transaction_pk: int | None = None
    party_pk: int | None = None
    dimension_value_ids: tuple[int, ...] = ()
    note: str | None = None


def parse_start_month(value: str) -> tuple[int, int]:
    """Parse ``YYYY-MM`` into ``(year, month)`` or raise :class:`InvalidAccrualError`."""
    cleaned = value.strip()
    match = _START_MONTH_RE.match(cleaned)
    if not match:
        raise InvalidAccrualError("startmåned må oppgis på formatet ÅÅÅÅ-MM, for eksempel 2026-01")
    year = int(match.group(1))
    month = int(match.group(2))
    if not 2000 <= year <= 2100:
        raise InvalidAccrualError("startåret må være mellom 2000 og 2100")
    return year, month


def split_amount(total_amount: Decimal, months: int) -> list[Decimal]:
    """Split ``total_amount`` evenly into ``months`` øre-exact installments.

    Any rounding remainder is placed deterministically on the final installment
    so the sum of installments equals ``total_amount`` to the exact øre and
    every installment is strictly positive.
    """
    if not isinstance(total_amount, Decimal):
        raise InvalidAmountError("beløpet må være et desimaltall")
    exponent = total_amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError("beløpet kan ikke ha brøkdeler av et øre")
    if total_amount <= ZERO:
        raise InvalidAmountError("beløpet må være større enn null")
    if not MIN_MONTHS <= months <= MAX_MONTHS:
        raise InvalidAccrualError(f"antall måneder må være mellom {MIN_MONTHS} og {MAX_MONTHS}")
    minimum_total = ORE * months
    if total_amount < minimum_total:
        raise InvalidAccrualError(
            f"beløpet ({total_amount:.2f} kr) er for lavt til å fordeles på {months} måneder "
            f"(minst {minimum_total:.2f} kr, ett øre per måned)"
        )

    quantised_total = total_amount.quantize(ORE)
    base = (quantised_total / Decimal(months)).quantize(ORE, rounding=ROUND_HALF_UP)
    last = quantised_total - base * (months - 1)
    if last <= ZERO:
        # Tiny amounts where ROUND_HALF_UP pushes (months - 1) * base >= total
        # (for example 1.00 kr over 60 months): floor the monthly base so the
        # final installment remains positive and absorbs the remainder.
        base = (quantised_total / Decimal(months)).quantize(ORE, rounding=ROUND_DOWN)
        last = quantised_total - base * (months - 1)
    return [base] * (months - 1) + [last]


def build_installment_plan(
    start_year: int, start_month: int, months: int, total_amount: Decimal
) -> list[PlannedInstallment]:
    """Generate monthly installments dated the 1st of each covered month."""
    amounts = split_amount(total_amount, months)
    start_ordinal = start_year * 12 + (start_month - 1)
    plan: list[PlannedInstallment] = []
    for index, amount in enumerate(amounts):
        year, zero_month = divmod(start_ordinal + index, 12)
        month = zero_month + 1
        plan.append(
            PlannedInstallment(
                installment_no=index + 1,
                period_year=year,
                period_month=month,
                posting_date=date(year, month, 1),
                amount=amount,
            )
        )
    return plan


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def derive_status(schedule: AccrualSchedule) -> AccrualStatus:
    """Derive overall schedule status from its installment states."""
    statuses = {InstallmentStatus(item.status) for item in schedule.installments}
    if InstallmentStatus.PLANLAGT in statuses:
        return AccrualStatus.AKTIV
    if InstallmentStatus.BOKFORT in statuses:
        if InstallmentStatus.AVBRUTT in statuses or schedule.cancelled_at is not None:
            return AccrualStatus.AVBRUTT
        return AccrualStatus.FULLFORT
    if (
        InstallmentStatus.REVERSERT in statuses
        or schedule.reclassification_reversal_transaction_pk is not None
    ):
        return AccrualStatus.REVERSERT
    return AccrualStatus.AVBRUTT


# --- Resolution and validation ---------------------------------------------------


@dataclass(frozen=True)
class _ResolvedInput:
    kind: AccrualKind
    description: str
    note: str | None
    total_amount: Decimal
    result_account: Account
    balance_account_number: str
    balance_account: Account | None
    balance_account_description: str
    will_create_balance_account: bool
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification_date: date | None
    source_transaction: Transaction | None
    party: Party | None
    dimension_values: tuple[DimensionValue, ...]
    installments: list[PlannedInstallment]


async def _resolve_input(
    db: AsyncSession, *, company: Company, data: AccrualInput
) -> _ResolvedInput:
    description = data.description.strip()
    if not description:
        raise InvalidAccrualError("periodiseringen må ha en beskrivelse")
    if len(description) > MAX_DESCRIPTION:
        raise InvalidAccrualError(f"beskrivelsen kan være høyst {MAX_DESCRIPTION} tegn")
    note = (data.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE:
        raise InvalidAccrualError(f"notatet kan være høyst {MAX_NOTE} tegn")

    start_year, start_month = parse_start_month(data.start_month)
    installments = build_installment_plan(start_year, start_month, data.months, data.total_amount)
    quantised_total = data.total_amount.quantize(ORE)

    accounts = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }

    result_number = data.result_account_number.strip()
    result_account = accounts.get(result_number)
    if result_account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {result_number}")
    if not result_account.is_active:
        raise InactiveAccountError(
            f"konto {result_number} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    if result_number in _FORBIDDEN_RESULT_ACCOUNTS:
        raise InvalidAccrualError(
            f"konto {result_number} kan ikke brukes som resultatkonto for periodisering"
        )
    expected_result_type = (
        AccountType.KOSTNAD
        if data.kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
        else AccountType.INNTEKT
    )
    if result_account.account_type is not expected_result_type:
        expected_label = (
            "kostnadskonto" if expected_result_type is AccountType.KOSTNAD else "inntektskonto"
        )
        raise InvalidAccrualError(
            f"konto {result_number} er ikke en {expected_label}; "
            f"{_KIND_LABELS[data.kind]} må føres mot en {expected_label}"
        )

    balance_number = (data.balance_account_number or "").strip() or DEFAULT_BALANCE_ACCOUNT[
        data.kind
    ]
    expected_balance_type = (
        AccountType.EIENDEL
        if data.kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
        else AccountType.GJELD
    )
    if balance_number in _FORBIDDEN_BALANCE_ACCOUNTS:
        raise InvalidAccrualError(
            f"konto {balance_number} brukes til bank, reskontro, mva eller årsavslutning og "
            "kan ikke brukes som balansekonto for periodisering"
        )
    balance_account = accounts.get(balance_number)
    will_create_balance = False
    if balance_account is not None:
        if not balance_account.is_active:
            raise InactiveAccountError(
                f"konto {balance_number} er deaktivert. "
                "Aktiver den i kontoplanen, eller velg en annen"
            )
        if balance_account.account_type is not expected_balance_type:
            expected_bal_label = (
                "eiendelskonto (for eksempel 1700)"
                if expected_balance_type is AccountType.EIENDEL
                else "gjeldskonto (for eksempel 2970 eller 2900)"
            )
            raise InvalidAccrualError(f"konto {balance_number} er ikke en {expected_bal_label}")
        balance_description = balance_account.description
    elif balance_number in PERIODISERING_ACCOUNTS_BY_NUMBER:
        seed = PERIODISERING_ACCOUNTS_BY_NUMBER[balance_number]
        if seed.account_type is not expected_balance_type:
            expected_bal_label = (
                "eiendelskonto (for eksempel 1700)"
                if expected_balance_type is AccountType.EIENDEL
                else "gjeldskonto (for eksempel 2970 eller 2900)"
            )
            raise InvalidAccrualError(f"konto {balance_number} er ikke en {expected_bal_label}")
        will_create_balance = True
        balance_description = seed.description
    else:
        raise AccountNotFoundError(
            f"kontoplanen har ingen konto {balance_number}. Legg den til under Kontoplan, "
            f"eller bruk standardkonto {DEFAULT_BALANCE_ACCOUNT[data.kind]}"
        )

    source_transaction: Transaction | None = None
    if data.source_transaction_pk is not None:
        source_transaction = await ledger_service.get_voucher(
            db, company=company, voucher_pk=data.source_transaction_pk
        )
        if source_transaction.reverses_transaction_pk is not None:
            raise InvalidAccrualError(
                "kan ikke knytte periodisering til et reverseringsbilag; "
                "velg det opprinnelige bilaget"
            )

    party: Party | None = None
    if data.party_pk is not None:
        party = await parties.get_party(db, company=company, party_pk=data.party_pk)

    dimension_values = await dimensions.resolve(
        db, company=company, value_ids=data.dimension_value_ids
    )

    reclassification_date: date | None = None
    if data.for_omklassifisering:
        if data.reclassification_date is not None:
            reclassification_date = data.reclassification_date
        elif source_transaction is not None:
            reclassification_date = source_transaction.transaction_date
        else:
            reclassification_date = installments[0].posting_date

        last_period = installments[-1]
        if reclassification_date > _month_end(last_period.period_year, last_period.period_month):
            raise InvalidAccrualError(
                "omklassifiseringsdatoen kan ikke være etter siste måned i periodiseringen"
            )

    return _ResolvedInput(
        kind=data.kind,
        description=description,
        note=note,
        total_amount=quantised_total,
        result_account=result_account,
        balance_account_number=balance_number,
        balance_account=balance_account,
        balance_account_description=balance_description,
        will_create_balance_account=will_create_balance,
        start_year=start_year,
        start_month=start_month,
        months=data.months,
        for_omklassifisering=data.for_omklassifisering,
        reclassification_date=reclassification_date,
        source_transaction=source_transaction,
        party=party,
        dimension_values=dimension_values,
        installments=installments,
    )


async def _check_years_readonly(
    db: AsyncSession, company: Company, resolved: _ResolvedInput
) -> list[PreviewWarning]:
    """Inspect financial years for preview without opening any new year."""
    years = {
        row.year: row
        for row in await db.scalars(
            select(FinancialYear).where(FinancialYear.company_id == company.id)
        )
    }
    earliest = min(years) if years else None
    wound_up = company.wound_up_on
    warnings: list[PreviewWarning] = []
    seen: set[tuple[str, int]] = set()

    def inspect_date(day: date, *, label: str, block_closed: bool) -> None:
        if wound_up is not None and day > wound_up:
            key = ("etter_opplosning", day.year)
            if key not in seen:
                seen.add(key)
                warnings.append(
                    PreviewWarning(
                        code="etter_opplosning",
                        blocking=True,
                        message=(
                            f"{label} ({day.isoformat()}) faller etter oppløsningsdatoen "
                            f"{wound_up:%d.%m.%Y}."
                        ),
                    )
                )
            return
        if earliest is not None and day.year < earliest:
            key = ("foer_forste_aar", day.year)
            if key not in seen:
                seen.add(key)
                warnings.append(
                    PreviewWarning(
                        code="foer_forste_aar",
                        blocking=True,
                        message=(
                            f"Selskapets første regnskapsår i Myntos er {earliest}, så "
                            f"{label.lower()} i {day.year} kan ikke bokføres."
                        ),
                    )
                )
            return
        fy = years.get(day.year)
        if fy is not None and fy.closed_at is not None:
            key = ("aar_avsluttet", day.year)
            if key not in seen:
                seen.add(key)
                warnings.append(
                    PreviewWarning(
                        code="aar_avsluttet",
                        blocking=block_closed,
                        message=(
                            f"Regnskapsåret {day.year} er avsluttet. Bilag i {day.year} kan ikke "
                            "bokføres før året eventuelt gjenåpnes under Årsavslutning."
                        ),
                    )
                )
        elif fy is None:
            key = ("aar_ikke_aapnet", day.year)
            if key not in seen:
                seen.add(key)
                warnings.append(
                    PreviewWarning(
                        code="aar_ikke_aapnet",
                        blocking=False,
                        message=(
                            f"Regnskapsåret {day.year} er ikke åpnet ennå og åpnes automatisk "
                            "når terminene i det året bokføres."
                        ),
                    )
                )

    if resolved.for_omklassifisering and resolved.reclassification_date is not None:
        inspect_date(
            resolved.reclassification_date,
            label="Omklassifiseringen",
            block_closed=True,
        )
    for item in resolved.installments:
        inspect_date(
            item.posting_date,
            label=f"Termin {item.installment_no}",
            block_closed=False,
        )
    if resolved.will_create_balance_account:
        warnings.append(
            PreviewWarning(
                code="oppretter_balansekonto",
                blocking=False,
                message=(
                    f"Konto {resolved.balance_account_number} "
                    f"{resolved.balance_account_description} finnes ikke i kontoplanen ennå "
                    "og blir lagt til automatisk når planen opprettes."
                ),
            )
        )
    return warnings


def _reclassification_preview(resolved: _ResolvedInput) -> ReclassificationPreview | None:
    if not resolved.for_omklassifisering or resolved.reclassification_date is None:
        return None
    if resolved.kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD:
        return ReclassificationPreview(
            posting_date=resolved.reclassification_date,
            debit_account_number=resolved.balance_account_number,
            debit_account_description=resolved.balance_account_description,
            credit_account_number=resolved.result_account.account_number,
            credit_account_description=resolved.result_account.description,
            amount=resolved.total_amount,
        )
    return ReclassificationPreview(
        posting_date=resolved.reclassification_date,
        debit_account_number=resolved.result_account.account_number,
        debit_account_description=resolved.result_account.description,
        credit_account_number=resolved.balance_account_number,
        credit_account_description=resolved.balance_account_description,
        amount=resolved.total_amount,
    )


async def preview(db: AsyncSession, *, company: Company, data: AccrualInput) -> AccrualPreview:
    """Preview monthly installments and reclassification entry without storing anything."""
    resolved = await _resolve_input(db, company=company, data=data)
    warnings = await _check_years_readonly(db, company, resolved)
    return AccrualPreview(
        kind=resolved.kind,
        description=resolved.description,
        note=resolved.note,
        total_amount=resolved.total_amount,
        result_account_number=resolved.result_account.account_number,
        result_account_description=resolved.result_account.description,
        balance_account_number=resolved.balance_account_number,
        balance_account_description=resolved.balance_account_description,
        will_create_balance_account=resolved.will_create_balance_account,
        start_year=resolved.start_year,
        start_month=resolved.start_month,
        months=resolved.months,
        for_omklassifisering=resolved.for_omklassifisering,
        reclassification=_reclassification_preview(resolved),
        source_transaction_id=(
            resolved.source_transaction.id if resolved.source_transaction is not None else None
        ),
        source_voucher_no=(
            resolved.source_transaction.transaction_id
            if resolved.source_transaction is not None
            else None
        ),
        party_id=resolved.party.id if resolved.party is not None else None,
        party_name=resolved.party.name if resolved.party is not None else None,
        dimension_value_ids=tuple(v.id for v in resolved.dimension_values),
        installments=resolved.installments,
        warnings=warnings,
    )


# --- Journal and voucher posting helpers ----------------------------------------


async def _accrual_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == ACCRUAL_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=ACCRUAL_JOURNAL_ID,
            description=ACCRUAL_JOURNAL_DESCRIPTION,
            journal_type=ACCRUAL_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _write_explanation(
    db: AsyncSession, company: Company, transaction: Transaction, text: str
) -> None:
    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=transaction.id,
            text=text[:MAX_EXPLANATION],
        )
    )
    await db.flush()


async def _post_pair(
    db: AsyncSession,
    *,
    company: Company,
    journal: Journal,
    posting_date: date,
    voucher_type: str,
    description: str,
    explanation: str,
    debit_account: Account,
    credit_account: Account,
    amount: Decimal,
    result_account_is_debit: bool,
    party: Party | None,
    dimension_values: Sequence[DimensionValue],
    created_by_user_id: int | None,
) -> Transaction:
    """Post one balanced two-line accrual voucher (no VAT) with documentation."""
    financial_year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )
    voucher_text = description.strip()[:255]
    debit_line = TransactionLine(
        record_id="1",
        account=debit_account,
        party=party if result_account_is_debit else None,
        description=voucher_text,
        debit=amount,
        credit=ZERO,
    )
    credit_line = TransactionLine(
        record_id="2",
        account=credit_account,
        party=party if not result_account_is_debit else None,
        description=voucher_text,
        debit=ZERO,
        credit=amount,
    )
    if dimension_values:
        target_line = debit_line if result_account_is_debit else credit_line
        dimensions.allocate(target_line, dimension_values)

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=voucher_text,
        voucher_type=voucher_type,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [debit_line, credit_line]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    await _write_explanation(db, company, transaction, explanation)
    return transaction


def _reclassification_explanation(
    kind: AccrualKind,
    description: str,
    total_amount: Decimal,
    start_year: int,
    start_month: int,
    months: int,
    note: str | None,
) -> str:
    base = (
        f"Periodisering ({_KIND_LABELS[kind]}): {description}. "
        f"Avsetning på {total_amount:.2f} kr fordelt over {months} måneder "
        f"fra {start_year}-{start_month:02d}. "
        "Mva står uendret på opprinnelig bilag i tråd med merverdiavgiftsloven."
    )
    return f"{base} {note}" if note else base


def _release_explanation(
    kind: AccrualKind,
    description: str,
    installment_no: int,
    months: int,
    period_year: int,
    period_month: int,
    note: str | None,
) -> str:
    base = (
        f"Periodisering ({_KIND_LABELS[kind]}): {description}. "
        f"Termin {installment_no} av {months} ({period_year}-{period_month:02d})."
    )
    return f"{base} {note}" if note else base


# --- Create, post, cancel, reverse ----------------------------------------------


async def create_schedule(
    db: AsyncSession,
    *,
    company: Company,
    data: AccrualInput,
    today: date,
    bokfor_forfalte: bool = False,
    created_by_user_id: int | None = None,
) -> AccrualSchedule:
    """Create a schedule, optionally posting the initial deferral and due installments."""
    resolved = await _resolve_input(db, company=company, data=data)

    # Reject schedules whose dates fall outside the company's valid book span
    # (before first financial year or after wound_up_on).
    earliest = await db.scalar(
        select(FinancialYear.year)
        .where(FinancialYear.company_id == company.id)
        .order_by(FinancialYear.year.asc())
        .limit(1)
    )
    wound_up = company.wound_up_on
    for item in resolved.installments:
        if wound_up is not None and item.posting_date > wound_up:
            raise InvalidAccrualError(
                f"selskapet er oppløst {wound_up:%d.%m.%Y}; kan ikke opprette periodisering "
                f"som løper etter oppløsningsdatoen ({item.period_year}-{item.period_month:02d})"
            )
        if earliest is not None and item.period_year < int(earliest):
            raise InvalidAccrualError(
                f"selskapets første regnskapsår i Myntos er {int(earliest)}; "
                f"kan ikke periodisere på {item.period_year}"
            )

    balance_account = resolved.balance_account
    if balance_account is None:
        balance_account = await kontoplan.ensure_seeded_account(
            db, company=company, number=resolved.balance_account_number
        )

    schedule = AccrualSchedule(
        company_id=company.id,
        kind=resolved.kind.value,
        description=resolved.description,
        note=resolved.note,
        total_amount=resolved.total_amount,
        result_account_number=resolved.result_account.account_number,
        balance_account_number=balance_account.account_number,
        start_year=resolved.start_year,
        start_month=resolved.start_month,
        months=resolved.months,
        for_omklassifisering=resolved.for_omklassifisering,
        reclassification_date=resolved.reclassification_date,
        source_transaction_pk=(
            resolved.source_transaction.id if resolved.source_transaction is not None else None
        ),
        party_id=resolved.party.id if resolved.party is not None else None,
        dimension_value_ids=[v.id for v in resolved.dimension_values],
        created_by_user_id=created_by_user_id,
    )
    schedule.installments = [
        AccrualInstallment(
            company_id=company.id,
            installment_no=item.installment_no,
            period_year=item.period_year,
            period_month=item.period_month,
            posting_date=item.posting_date,
            amount=item.amount,
            status=InstallmentStatus.PLANLAGT.value,
        )
        for item in resolved.installments
    ]
    db.add(schedule)
    await db.flush()

    journal: Journal | None = None
    if resolved.for_omklassifisering and resolved.reclassification_date is not None:
        journal = await _accrual_journal(db, company)
        is_cost = resolved.kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
        debit_acc = balance_account if is_cost else resolved.result_account
        credit_acc = resolved.result_account if is_cost else balance_account
        reclass_tx = await _post_pair(
            db,
            company=company,
            journal=journal,
            posting_date=resolved.reclassification_date,
            voucher_type=ACCRUAL_DEFERRAL_VOUCHER_TYPE,
            description=f"Periodisering avsetning: {resolved.description}",
            explanation=_reclassification_explanation(
                resolved.kind,
                resolved.description,
                resolved.total_amount,
                resolved.start_year,
                resolved.start_month,
                resolved.months,
                resolved.note,
            ),
            debit_account=debit_acc,
            credit_account=credit_acc,
            amount=resolved.total_amount,
            # On reclassification: cost credits result_account; income debits result_account.
            result_account_is_debit=not is_cost,
            party=resolved.party,
            dimension_values=resolved.dimension_values,
            created_by_user_id=created_by_user_id,
        )
        schedule.reclassification_transaction_pk = reclass_tx.id
        await db.flush()

    if bokfor_forfalte:
        due = [item for item in schedule.installments if item.posting_date <= today]
        if due:
            await _post_selected_installments(
                db,
                company=company,
                schedule=schedule,
                targets=due,
                result_account=resolved.result_account,
                balance_account=balance_account,
                party=resolved.party,
                dimension_values=resolved.dimension_values,
                journal=journal,
                created_by_user_id=created_by_user_id,
            )

    return schedule


async def get_schedule_row(
    db: AsyncSession, *, company: Company, schedule_id: int
) -> AccrualSchedule:
    """Load one schedule belonging to ``company`` (never ``db.get``)."""
    schedule = await db.scalar(
        select(AccrualSchedule)
        .where(
            AccrualSchedule.id == schedule_id,
            AccrualSchedule.company_id == company.id,
        )
        .options(selectinload(AccrualSchedule.installments))
    )
    if schedule is None:
        raise AccrualScheduleNotFoundError("finner ikke periodiseringsplanen")
    return schedule


async def _resolve_schedule_accounts_and_meta(
    db: AsyncSession, company: Company, schedule: AccrualSchedule
) -> tuple[Account, Account, Party | None, tuple[DimensionValue, ...]]:
    accounts = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    result_account = accounts.get(schedule.result_account_number)
    if result_account is None:
        raise AccountNotFoundError(f"kontoplanen mangler konto {schedule.result_account_number}")
    if not result_account.is_active:
        raise InactiveAccountError(
            f"konto {schedule.result_account_number} er deaktivert. Aktiver den før du bokfører"
        )
    balance_account = accounts.get(schedule.balance_account_number)
    if balance_account is None:
        raise AccountNotFoundError(f"kontoplanen mangler konto {schedule.balance_account_number}")
    if not balance_account.is_active:
        raise InactiveAccountError(
            f"konto {schedule.balance_account_number} er deaktivert. Aktiver den før du bokfører"
        )
    party: Party | None = None
    if schedule.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == schedule.party_id, Party.company_id == company.id)
        )
    dim_values: tuple[DimensionValue, ...] = ()
    if schedule.dimension_value_ids:
        dim_values = await dimensions.resolve(
            db, company=company, value_ids=schedule.dimension_value_ids
        )
    return result_account, balance_account, party, dim_values


async def _post_selected_installments(
    db: AsyncSession,
    *,
    company: Company,
    schedule: AccrualSchedule,
    targets: Sequence[AccrualInstallment],
    result_account: Account,
    balance_account: Account,
    party: Party | None,
    dimension_values: Sequence[DimensionValue],
    journal: Journal | None,
    created_by_user_id: int | None,
) -> list[Transaction]:
    # Pre-check every financial year before posting any installment so a closed
    # year in the middle of a batch fails cleanly with zero partial postings.
    for item in targets:
        await ledger_service.ensure_financial_year(
            db, company, item.period_year, on=item.posting_date
        )

    active_journal = journal or await _accrual_journal(db, company)
    kind = AccrualKind(schedule.kind)
    is_cost = kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
    # Monthly release: cost debits result_account / credits balance_account;
    # deferred revenue debits balance_account / credits result_account.
    debit_acc = result_account if is_cost else balance_account
    credit_acc = balance_account if is_cost else result_account

    posted: list[Transaction] = []
    for item in sorted(targets, key=lambda row: row.installment_no):
        tx = await _post_pair(
            db,
            company=company,
            journal=active_journal,
            posting_date=item.posting_date,
            voucher_type=ACCRUAL_RELEASE_VOUCHER_TYPE,
            description=(
                f"Periodisering ({item.installment_no}/{schedule.months}): {schedule.description}"
            ),
            explanation=_release_explanation(
                kind,
                schedule.description,
                item.installment_no,
                schedule.months,
                item.period_year,
                item.period_month,
                schedule.note,
            ),
            debit_account=debit_acc,
            credit_account=credit_acc,
            amount=item.amount,
            result_account_is_debit=is_cost,
            party=party,
            dimension_values=dimension_values,
            created_by_user_id=created_by_user_id,
        )
        item.status = InstallmentStatus.BOKFORT.value
        item.transaction_pk = tx.id
        item.posted_at = tx.posted_at
        posted.append(tx)
    await db.flush()
    return posted


async def post_installments(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    today: date,
    up_to_date: date | None = None,
    installment_ids: Sequence[int] | None = None,
    created_by_user_id: int | None = None,
) -> tuple[AccrualSchedule, list[Transaction]]:
    """Post due or explicitly chosen unposted installments for one schedule."""
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    by_id = {item.id: item for item in schedule.installments}

    if installment_ids is not None:
        if not installment_ids:
            raise InvalidAccrualError("velg minst en termin som skal bokføres")
        targets: list[AccrualInstallment] = []
        seen_ids: set[int] = set()
        for inst_id in installment_ids:
            if inst_id in seen_ids:
                continue
            seen_ids.add(inst_id)
            item = by_id.get(inst_id)
            if item is None:
                raise InvalidAccrualError(
                    f"termin {inst_id} tilhører ikke denne periodiseringsplanen"
                )
            if item.status != InstallmentStatus.PLANLAGT.value:
                raise InvalidAccrualError(
                    f"termin {item.installment_no} ({item.period_year}-{item.period_month:02d}) "
                    f"har status «{item.status}» og kan ikke bokføres"
                )
            targets.append(item)
    else:
        cutoff = up_to_date or today
        targets = [
            item
            for item in schedule.installments
            if item.status == InstallmentStatus.PLANLAGT.value and item.posting_date <= cutoff
        ]
        if not targets:
            raise AccrualNothingToPostError(
                f"ingen planlagte terminer har forfalt til og med {cutoff.isoformat()}"
            )

    result_account, balance_account, party, dim_values = await _resolve_schedule_accounts_and_meta(
        db, company, schedule
    )
    posted = await _post_selected_installments(
        db,
        company=company,
        schedule=schedule,
        targets=targets,
        result_account=result_account,
        balance_account=balance_account,
        party=party,
        dimension_values=dim_values,
        journal=None,
        created_by_user_id=created_by_user_id,
    )
    return schedule, posted


async def cancel_schedule(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    reason: str | None = None,
) -> AccrualSchedule:
    """Cancel all remaining unposted installments without touching posted vouchers."""
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    cleaned_reason = (reason or "").strip() or None
    if cleaned_reason is not None and len(cleaned_reason) > MAX_CANCEL_REASON:
        raise InvalidAccrualError(f"årsaken til avbrytelse kan være høyst {MAX_CANCEL_REASON} tegn")
    planned = [
        item for item in schedule.installments if item.status == InstallmentStatus.PLANLAGT.value
    ]
    if not planned:
        raise AccrualNotCancellableError(
            "periodiseringsplanen har ingen gjenværende planlagte terminer å avbryte"
        )
    for item in planned:
        item.status = InstallmentStatus.AVBRUTT.value
    schedule.cancelled_at = utc_now()
    schedule.cancel_reason = cleaned_reason
    await db.flush()
    return schedule


async def reverse_schedule(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    explanation: str,
    installment_ids: Sequence[int] | None = None,
    include_reclassification: bool | None = None,
    created_by_user_id: int | None = None,
) -> tuple[AccrualSchedule, list[Transaction]]:
    """Reverse posted accrual vouchers via :func:`posting.build_reversal` with a reason.

    When ``installment_ids`` is omitted, reverses every posted unreversed
    installment plus any unreversed initial reclassification voucher, and also
    cancels any remaining unposted installments so the schedule stops cleanly.
    When ``installment_ids`` is given, reverses only those posted installments
    (plus the reclassification voucher if ``include_reclassification=True``).
    """
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    text = explanation.strip()
    if len(text) < MIN_EXPLANATION:
        raise InvalidAccrualError(
            "skriv en begrunnelse på minst 10 tegn for hvorfor periodiseringsbilagene "
            "tilbakeføres (bokføringsforskriften § 5-12)"
        )
    if len(text) > MAX_EXPLANATION:
        raise InvalidAccrualError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    by_id = {item.id: item for item in schedule.installments}
    full_reversal = installment_ids is None

    target_installments: list[AccrualInstallment] = []
    if installment_ids is not None:
        seen_ids: set[int] = set()
        for inst_id in installment_ids:
            if inst_id in seen_ids:
                continue
            seen_ids.add(inst_id)
            item = by_id.get(inst_id)
            if item is None:
                raise InvalidAccrualError(
                    f"termin {inst_id} tilhører ikke denne periodiseringsplanen"
                )
            if item.status != InstallmentStatus.BOKFORT.value or item.transaction_pk is None:
                raise InvalidAccrualError(
                    f"termin {item.installment_no} ({item.period_year}-{item.period_month:02d}) "
                    "er ikke et bokført bilag som kan tilbakeføres"
                )
            target_installments.append(item)
    else:
        target_installments = [
            item
            for item in schedule.installments
            if item.status == InstallmentStatus.BOKFORT.value and item.transaction_pk is not None
        ]

    want_reclass = (
        include_reclassification if include_reclassification is not None else full_reversal
    )
    reverse_reclass = (
        want_reclass
        and schedule.reclassification_transaction_pk is not None
        and schedule.reclassification_reversal_transaction_pk is None
    )

    if not target_installments and not reverse_reclass:
        raise AccrualNothingToReverseError(
            "det finnes ingen bokførte, ikke-reverserte periodiseringsbilag å tilbakeføre"
        )

    voucher_pks: list[int] = [
        item.transaction_pk for item in target_installments if item.transaction_pk is not None
    ]
    if reverse_reclass and schedule.reclassification_transaction_pk is not None:
        voucher_pks.append(schedule.reclassification_transaction_pk)

    loaded_vouchers = {
        tx.id: tx
        for tx in await db.scalars(
            ledger_service._voucher_query().where(
                Journal.company_id == company.id, Transaction.id.in_(voucher_pks)
            )
        )
    }
    existing_reversals = await ledger_service._reversal_map(db, voucher_pks)

    # Validate every voucher and financial year before posting any reversal.
    for pk in voucher_pks:
        tx = loaded_vouchers.get(pk)
        if tx is None:
            raise AccrualNothingToReverseError("finner ikke bilaget som skal tilbakeføres")
        if pk in existing_reversals:
            raise AlreadyReversedError(f"bilag {tx.transaction_id} er allerede reversert")
        await ledger_service.ensure_financial_year(
            db, company, tx.financial_year, on=tx.gl_posting_date
        )

    async def _post_one_reversal(original: Transaction) -> Transaction:
        reversal = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(
                db, original.journal_id, original.financial_year
            ),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=original.financial_year,
            description=f"Reversering av periodisering {original.transaction_id}",
        )
        reversal.reverses_transaction_pk = original.id
        reversal.created_by_user_id = created_by_user_id
        posting.post(reversal)
        db.add(reversal)
        await db.flush()
        await _write_explanation(db, company, reversal, text)
        return reversal

    reversals: list[Transaction] = []
    for item in sorted(target_installments, key=lambda row: row.installment_no):
        assert item.transaction_pk is not None  # noqa: S101
        rev = await _post_one_reversal(loaded_vouchers[item.transaction_pk])
        item.status = InstallmentStatus.REVERSERT.value
        item.reversal_transaction_pk = rev.id
        item.reversed_at = rev.posted_at
        reversals.append(rev)

    if reverse_reclass and schedule.reclassification_transaction_pk is not None:
        rev = await _post_one_reversal(loaded_vouchers[schedule.reclassification_transaction_pk])
        schedule.reclassification_reversal_transaction_pk = rev.id
        reversals.append(rev)

    if full_reversal:
        had_planned = False
        for item in schedule.installments:
            if item.status == InstallmentStatus.PLANLAGT.value:
                item.status = InstallmentStatus.AVBRUTT.value
                had_planned = True
        if had_planned and schedule.cancelled_at is None:
            schedule.cancelled_at = utc_now()
            schedule.cancel_reason = text[:MAX_CANCEL_REASON]

    await db.flush()
    return schedule, reversals


# --- Reading back ----------------------------------------------------------------


async def _hydrate_schedules(
    db: AsyncSession, company: Company, schedules: Sequence[AccrualSchedule], today: date
) -> list[ScheduleView]:
    if not schedules:
        return []

    account_descriptions = {
        str(number): str(desc)
        for number, desc in await db.execute(
            select(Account.account_number, Account.description).where(
                Account.company_id == company.id
            )
        )
    }

    party_ids = {s.party_id for s in schedules if s.party_id is not None}
    party_names: dict[int, str] = {}
    if party_ids:
        for pk, name in await db.execute(
            select(Party.id, Party.name).where(
                Party.company_id == company.id, Party.id.in_(party_ids)
            )
        ):
            party_names[int(pk)] = str(name)

    tx_pks: set[int] = set()
    for s in schedules:
        for pk in (
            s.reclassification_transaction_pk,
            s.reclassification_reversal_transaction_pk,
            s.source_transaction_pk,
        ):
            if pk is not None:
                tx_pks.add(pk)
        for inst in s.installments:
            if inst.transaction_pk is not None:
                tx_pks.add(inst.transaction_pk)
            if inst.reversal_transaction_pk is not None:
                tx_pks.add(inst.reversal_transaction_pk)

    voucher_nos: dict[int, str] = {}
    if tx_pks:
        for pk, tx_id in await db.execute(
            select(Transaction.id, Transaction.transaction_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company.id, Transaction.id.in_(tx_pks))
        ):
            voucher_nos[int(pk)] = str(tx_id)

    authors = await ledger_service._author_names(db, [s.created_by_user_id for s in schedules])

    views: list[ScheduleView] = []
    for s in schedules:
        installment_views: list[InstallmentView] = []
        posted_count = 0
        remaining_count = 0
        cancelled_count = 0
        reversed_count = 0
        due_count = 0
        posted_amount = ZERO
        remaining_amount = ZERO

        for inst in sorted(s.installments, key=lambda row: row.installment_no):
            st = InstallmentStatus(inst.status)
            if st is InstallmentStatus.BOKFORT:
                posted_count += 1
                posted_amount += inst.amount
            elif st is InstallmentStatus.PLANLAGT:
                remaining_count += 1
                remaining_amount += inst.amount
                if inst.posting_date <= today:
                    due_count += 1
            elif st is InstallmentStatus.AVBRUTT:
                cancelled_count += 1
            elif st is InstallmentStatus.REVERSERT:
                reversed_count += 1

            installment_views.append(
                InstallmentView(
                    id=inst.id,
                    installment_no=inst.installment_no,
                    period_year=inst.period_year,
                    period_month=inst.period_month,
                    posting_date=inst.posting_date,
                    amount=inst.amount,
                    status=st,
                    transaction_id=inst.transaction_pk,
                    voucher_no=(
                        voucher_nos.get(inst.transaction_pk)
                        if inst.transaction_pk is not None
                        else None
                    ),
                    reversal_transaction_id=inst.reversal_transaction_pk,
                    reversal_voucher_no=(
                        voucher_nos.get(inst.reversal_transaction_pk)
                        if inst.reversal_transaction_pk is not None
                        else None
                    ),
                    posted_at=inst.posted_at,
                    reversed_at=inst.reversed_at,
                )
            )

        views.append(
            ScheduleView(
                id=s.id,
                company_id=s.company_id,
                kind=AccrualKind(s.kind),
                status=derive_status(s),
                description=s.description,
                note=s.note,
                total_amount=s.total_amount,
                result_account_number=s.result_account_number,
                result_account_description=account_descriptions.get(s.result_account_number),
                balance_account_number=s.balance_account_number,
                balance_account_description=account_descriptions.get(s.balance_account_number),
                start_year=s.start_year,
                start_month=s.start_month,
                months=s.months,
                for_omklassifisering=s.for_omklassifisering,
                reclassification_date=s.reclassification_date,
                reclassification_transaction_id=s.reclassification_transaction_pk,
                reclassification_voucher_no=(
                    voucher_nos.get(s.reclassification_transaction_pk)
                    if s.reclassification_transaction_pk is not None
                    else None
                ),
                reclassification_reversal_transaction_id=(
                    s.reclassification_reversal_transaction_pk
                ),
                reclassification_reversal_voucher_no=(
                    voucher_nos.get(s.reclassification_reversal_transaction_pk)
                    if s.reclassification_reversal_transaction_pk is not None
                    else None
                ),
                source_transaction_id=s.source_transaction_pk,
                source_voucher_no=(
                    voucher_nos.get(s.source_transaction_pk)
                    if s.source_transaction_pk is not None
                    else None
                ),
                party_id=s.party_id,
                party_name=party_names.get(s.party_id) if s.party_id is not None else None,
                dimension_value_ids=tuple(int(v) for v in (s.dimension_value_ids or [])),
                posted_count=posted_count,
                remaining_count=remaining_count,
                cancelled_count=cancelled_count,
                reversed_count=reversed_count,
                due_count=due_count,
                posted_amount=posted_amount,
                remaining_amount=remaining_amount,
                cancelled_at=s.cancelled_at,
                cancel_reason=s.cancel_reason,
                created_by_id=s.created_by_user_id,
                created_by_name=(
                    authors.get(s.created_by_user_id) if s.created_by_user_id is not None else None
                ),
                created_at=s.created_at,
                installments=installment_views,
            )
        )
    return views


async def list_schedules(
    db: AsyncSession,
    *,
    company: Company,
    today: date,
    status_filter: AccrualStatus | None = None,
) -> list[ScheduleView]:
    """List every accrual schedule for ``company``, newest first."""
    rows = list(
        await db.scalars(
            select(AccrualSchedule)
            .where(AccrualSchedule.company_id == company.id)
            .options(selectinload(AccrualSchedule.installments))
            .order_by(AccrualSchedule.created_at.desc(), AccrualSchedule.id.desc())
        )
    )
    views = await _hydrate_schedules(db, company, rows, today)
    if status_filter is not None:
        return [view for view in views if view.status is status_filter]
    return views


async def get_schedule(
    db: AsyncSession, *, company: Company, schedule_id: int, today: date
) -> ScheduleView:
    """Load one schedule belonging to ``company``, fully hydrated."""
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    return (await _hydrate_schedules(db, company, [schedule], today))[0]
