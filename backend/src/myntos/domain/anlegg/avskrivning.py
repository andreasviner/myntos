"""The year's depreciation voucher: reviewed, then posted, corrected by reversal.

**One voucher per year, in its own journal** (``AVSKR``), dated the year's last
day. Its lines come from the saldo specification (:mod:`.saldo`), one pair per
saldo and account:

- *avskrivning*: debit the depreciation account of the group
  (:data:`~myntos.domain.anlegg.rules.DEPRECIATION_ACCOUNT`), credit the asset
  account. The books follow the tax figures (docs/anlegg.md), so the book value
  on 1200 is the saldo.
- *negativ saldo*: debit the asset account, credit 3895. A negative saldo in
  a, c, d or j is income at least at the group's rate (§ 14-46).
- *gevinst* / *tap*: an asset in e to i (or outside the saldo system) that left
  is cleared off its account against 3880 or 7880. The gevinst- og tapskonto
  behind it is a tax balance and is never posted.

**The choice is stored beside the voucher.** How much to take, up to the
maximum, is the company's (Skatte-ABC D-2-9.1). Next year's saldo is built on
the choice made, so every saldo the voucher saw gets
:class:`~myntos.domain.anlegg.models.FixedAssetDepreciation` rows per account:
the basis it was chosen on, and what was taken. Without the basis, a saldo
deliberately left alone and a saldo that did not exist when the voucher was
posted would look the same, and only the second is a reason to correct it; and
a group that grew after posting would look unchanged.

**Corrected only from here.** A correction reverses the standing voucher and
posts the replacement in one request, linked through
``corrects_transaction_pk``, like the opening balance. The ledger's own
reversal refuses this journal, because a voucher reversed there would leave
the register reading choices that no longer stand, and a later year's voucher
rests on this one's: correcting a year whose successor is posted is refused
until the successor is reversed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.anlegg import rules, saldo
from myntos.domain.anlegg._avskrivning_findings import _findings
from myntos.domain.anlegg._temporary_differences import _gl_depreciation_for_share
from myntos.domain.anlegg.errors import (
    DepreciationExistsError,
    DepreciationNotPostableError,
    LaterYearDepreciatedError,
    NoDepreciationError,
    RegisterYearClosedError,
)
from myntos.domain.anlegg.models import FixedAsset, FixedAssetDepreciation, FixedAssetOpening
from myntos.domain.anlegg.rules import ZERO
from myntos.domain.arsoppgjor._years import reverse_standing_voucher
from myntos.domain.arsoppgjor.findings import Finding, blocking, merknad
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    DEPRECIATION_JOURNAL_DESCRIPTION,
    DEPRECIATION_JOURNAL_ID,
    DEPRECIATION_JOURNAL_TYPE,
    DEPRECIATION_VOUCHER_TYPE,
    KNOWN_ACCOUNTS,
)
from myntos.domain.ledger.errors import CompanyNotFoundError, InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)

_CENT = Decimal("0.01")


# --- Shapes ------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlannedLine:
    """One line of the depreciation voucher, and the saldo it belongs to."""

    account_number: str
    description: str
    debit: Decimal
    credit: Decimal
    saldo_key: str
    kind: str


@dataclass(frozen=True)
class DepreciationVoucher:
    id: int
    voucher_no: str
    year: int
    transaction_date: date
    posted_at: datetime | None
    created_by_user_id: int | None
    is_reversal: bool
    reversed: bool
    corrects_id: int | None
    total: Decimal


@dataclass(frozen=True)
class DepreciationPlan:
    """What the page shows for a year, and what :func:`post` would post."""

    year: int
    specification: saldo.SaldoSpecification
    lines: list[PlannedLine]
    findings: list[Finding]
    standing: DepreciationVoucher | None
    history: list[DepreciationVoucher] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((line.debit for line in self.lines), ZERO)

    @property
    def postable(self) -> bool:
        return not blocking(self.findings)


# --- The journal and what stands -------------------------------------------------------


async def _journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == DEPRECIATION_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=DEPRECIATION_JOURNAL_ID,
            description=DEPRECIATION_JOURNAL_DESCRIPTION,
            journal_type=DEPRECIATION_JOURNAL_TYPE,
        )
        try:
            async with db.begin_nested():
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(stmt.execution_options(populate_existing=True))
            if journal is None:
                raise
    return journal


async def _vouchers(db: AsyncSession, company: Company, year: int | None) -> list[Transaction]:
    query = select(Transaction).join(Journal, Journal.id == Transaction.journal_id)
    query = query.where(
        Journal.company_id == company.id,
        Journal.journal_id == DEPRECIATION_JOURNAL_ID,
        Transaction.voucher_type == DEPRECIATION_VOUCHER_TYPE,
        Transaction.posted_at.is_not(None),
    )
    if year is not None:
        query = query.where(Transaction.financial_year == year)
    return list(await db.scalars(query.order_by(Transaction.id)))


async def _standing(db: AsyncSession, company: Company, year: int) -> Transaction | None:
    """The year's voucher that counts: posted, not a reversal, not reversed."""
    reversal = aliased(Transaction, name="depreciation_reversal")
    found: Transaction | None = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id == DEPRECIATION_JOURNAL_ID,
            Transaction.voucher_type == DEPRECIATION_VOUCHER_TYPE,
            Transaction.financial_year == year,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id)
            .where(
                reversal.reverses_transaction_pk == Transaction.id,
                reversal.posted_at.is_not(None),
            )
            .exists(),
        )
        .order_by(Transaction.id.desc())
        .limit(1)
    )
    return found


async def _history(db: AsyncSession, company: Company, year: int) -> list[DepreciationVoucher]:
    vouchers = await _vouchers(db, company, year)
    if not vouchers:
        return []
    reversed_pks = {v.reverses_transaction_pk for v in vouchers if v.reverses_transaction_pk}
    # .all() first: a Result has keys(), and dict() would take it for a mapping.
    totals = dict(
        (
            await db.execute(
                select(TransactionLine.transaction_pk, func.sum(TransactionLine.debit))
                .join(Account, Account.id == TransactionLine.account_id)
                .where(
                    Account.company_id == company.id,
                    TransactionLine.transaction_pk.in_([v.id for v in vouchers]),
                )
                .group_by(TransactionLine.transaction_pk)
            )
        )
        .tuples()
        .all()
    )
    return [
        DepreciationVoucher(
            id=v.id,
            voucher_no=v.transaction_id,
            year=v.financial_year,
            transaction_date=v.transaction_date,
            posted_at=v.posted_at,
            created_by_user_id=v.created_by_user_id,
            is_reversal=v.reverses_transaction_pk is not None,
            reversed=v.id in reversed_pks,
            corrects_id=v.corrects_transaction_pk,
            total=Decimal(str(totals.get(v.id) or 0)).quantize(_CENT),
        )
        for v in vouchers
    ]


async def _posted_record(
    db: AsyncSession, company: Company, voucher_pk: int
) -> tuple[dict[str, Decimal], dict[tuple[str, str], Decimal]]:
    """What the standing voucher chose per saldo, and the basis it was chosen on.

    Every saldo the voucher saw has a basis row, so a saldo with no
    depreciation row was left alone on purpose (chosen: nothing), and a saldo
    with no basis row did not exist when it was posted.
    """
    chosen: dict[str, Decimal] = {}
    basis: dict[tuple[str, str], Decimal] = {}
    for row in await db.scalars(
        select(FixedAssetDepreciation).where(
            FixedAssetDepreciation.company_id == company.id,
            FixedAssetDepreciation.transaction_pk == voucher_pk,
        )
    ):
        if row.kind == saldo.BASIS:
            chosen.setdefault(row.saldo_key, ZERO)
            basis[(row.saldo_key, row.account_number)] = row.amount
        elif row.kind in (saldo.DEPRECIATION, saldo.NEGATIVE_SALDO):
            chosen[row.saldo_key] = chosen.get(row.saldo_key, ZERO) + row.amount
    return chosen, basis


# --- Lines -------------------------------------------------------------------------------


def _lines(
    year: int,
    saldi: tuple[saldo.SaldoYear, ...],
    *,
    assets: Sequence[FixedAsset] = (),
    openings: Sequence[FixedAssetOpening] = (),
    start_year: int | None = None,
) -> list[PlannedLine]:
    lines: list[PlannedLine] = []
    for s in saldi:
        expense = rules.DEPRECIATION_ACCOUNT.get(s.saldogruppe)
        for share in s.accounts:
            gl_dep = _gl_depreciation_for_share(
                s, share, year=year, assets=assets, openings=openings, start_year=start_year
            )
            if gl_dep > ZERO and expense is not None:
                text = f"Avskrivning {year}: {s.label}"
                lines += [
                    PlannedLine(expense, text, gl_dep, ZERO, s.key, saldo.DEPRECIATION),
                    PlannedLine(
                        share.account_number,
                        text,
                        ZERO,
                        gl_dep,
                        s.key,
                        saldo.DEPRECIATION,
                    ),
                ]
            if share.income > ZERO:
                text = f"Inntektsføring av negativ saldo {year}: {s.label}"
                lines += [
                    PlannedLine(
                        share.account_number, text, share.income, ZERO, s.key, saldo.NEGATIVE_SALDO
                    ),
                    PlannedLine(
                        rules.NEGATIVE_SALDO_INCOME_ACCOUNT,
                        text,
                        ZERO,
                        share.income,
                        s.key,
                        saldo.NEGATIVE_SALDO,
                    ),
                ]
            # Subtract § 14-44 tax-only 5-year grant clawback from GL clearing so
            # the asset account clears using actual disposal_proceeds (no phantom debit).
            gl_settled_gain = share.settled_gain - share.grant_clawback
            if gl_settled_gain > ZERO:
                text = f"Gevinst ved avgang {year}: {s.label}"
                lines += [
                    PlannedLine(
                        share.account_number, text, gl_settled_gain, ZERO, s.key, saldo.GAIN
                    ),
                    PlannedLine(rules.GAIN_ACCOUNT, text, ZERO, gl_settled_gain, s.key, saldo.GAIN),
                ]
            elif gl_settled_gain < ZERO:
                loss = -gl_settled_gain
                text = f"Tap ved avgang {year}: {s.label}"
                lines += [
                    PlannedLine(rules.LOSS_ACCOUNT, text, loss, ZERO, s.key, saldo.LOSS),
                    PlannedLine(share.account_number, text, ZERO, loss, s.key, saldo.LOSS),
                ]
    return lines


# --- The plan ----------------------------------------------------------------------------


async def plan(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    today: date,
    choices: Mapping[str, Decimal] | None = None,
) -> DepreciationPlan:
    """The year's saldi and the voucher Myntos would post now.

    Without ``choices`` a year already posted is shown with the choices its
    voucher made, so the plan and the standing voucher agree unless the
    register changed since; a year not posted is shown at the maximum the law
    allows, and the minimum for a negative saldo. ``choices`` (saldo key to
    amount) overrides either, per saldo.
    """
    financial_year = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
        .execution_options(populate_existing=True)
    )
    standing = await _standing(db, company, year)
    effective: dict[str, Decimal] = {}
    posted_basis: dict[tuple[str, str], Decimal] = {}
    if standing is not None:
        posted_choices, posted_basis = await _posted_record(db, company, standing.id)
        effective.update(posted_choices)
    if choices:
        effective.update(choices)
    rolled = await saldo.roll_forward(db, company, year, choices=effective or None, proposal=True)
    if rolled is None:
        # Before the register, or before the first year with rates: the
        # specification says so with no saldi, and the findings say why.
        spec = await saldo.specification(db, company=company, year=year)
    else:
        spec = saldo.SaldoSpecification(
            company_id=company.id,
            year=year,
            start_year=rolled.register.start_year,
            rules_from_year=rolled.year_rules.from_year,
            rates_confirmed=year <= rules.CONFIRMED_THROUGH,
            posted=standing is not None,
            saldi=tuple(rolled.saldi),
            gain_loss_account=rolled.gain_loss,
            unposted_years=rolled.unposted_years,
        )
    lines = _lines(
        year,
        spec.saldi,
        assets=rolled.register.assets if rolled is not None else (),
        openings=rolled.register.openings if rolled is not None else (),
        start_year=spec.start_year,
    )
    findings = await _findings(
        db,
        company,
        year=year,
        today=today,
        financial_year=financial_year,
        spec=spec,
        lines=lines,
        standing=standing,
        posted_basis=posted_basis,
        choices=choices,
    )
    history = await _history(db, company, year)
    return DepreciationPlan(
        year=year,
        specification=spec,
        lines=lines,
        findings=findings,
        standing=next((v for v in history if standing is not None and v.id == standing.id), None),
        history=history,
    )


# --- Posting -----------------------------------------------------------------------------


async def _refuse_if_later_posted(db: AsyncSession, company: Company, year: int) -> None:
    reversal = aliased(Transaction, name="later_reversal")
    later = await db.scalar(
        select(func.min(Transaction.financial_year))
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id == DEPRECIATION_JOURNAL_ID,
            Transaction.voucher_type == DEPRECIATION_VOUCHER_TYPE,
            Transaction.financial_year > year,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id)
            .where(
                reversal.reverses_transaction_pk == Transaction.id,
                reversal.posted_at.is_not(None),
            )
            .exists(),
        )
    )
    if later is not None:
        raise LaterYearDepreciatedError(
            f"avskrivningene for {int(later)} er ført, og saldoen de bygger på kommer fra "
            f"{year}. Reverser {int(later)} først"
        )


async def _reverse(
    db: AsyncSession, *, company: Company, voucher_pk: int, created_by_user_id: int | None
) -> Transaction:
    return await reverse_standing_voucher(
        db,
        company=company,
        voucher_pk=voucher_pk,
        description_prefix="Reversering av avskrivninger",
        created_by_user_id=created_by_user_id,
    )


async def post(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    today: date,
    choices: Mapping[str, Decimal] | None = None,
    correct: bool = False,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post the year's depreciation, or with ``correct`` replace the standing voucher.

    The plan runs again here, on what is about to be posted, so the button the
    page enabled and the rule enforced here are the same rule.
    """
    # Canonical lock order: Company -> FinancialYear -> Journal (matching
    # closing.close_year, reopen_year, and anlegg.register.set_openings).
    # Refresh both rows with populate_existing=True after acquiring FOR UPDATE
    # so plan() observes the latest committed closed_at / wound_up_on state.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    checked = await plan(db, company=company, year=year, today=today, choices=choices)
    problems = blocking(checked.findings)
    if problems:
        raise DepreciationNotPostableError(
            "avskrivningene kan ikke føres slik registeret står. Se funnene", problems
        )
    standing = checked.standing
    if standing is not None and not correct:
        raise DepreciationExistsError(
            f"avskrivningene for {year} er allerede ført. Retting gjøres ved å reversere dem og "
            "føre nye, som et eget valg"
        )
    if standing is None and correct:
        raise NoDepreciationError(f"det er ingen førte avskrivninger for {year} å rette")
    await _refuse_if_later_posted(db, company, year)
    financial_year = await ledger_service.ensure_financial_year(db, company, year)
    end = financial_year.end_date
    if company.wound_up_on is not None and company.wound_up_on.year == year:
        end = min(end, company.wound_up_on)
    await ledger_service.ensure_financial_year(db, company, year, on=end)
    await period_locks.require_period_open(db, company=company, on=end)

    # Imported here: kontoplan reaches arsoppgjor.closing, which reaches this
    # module for its findings, and a top-level import would close the circle.
    from myntos.domain.ledger import kontoplan

    accounts: dict[str, Account] = {}
    for number in sorted({line.account_number for line in checked.lines}):
        if number in KNOWN_ACCOUNTS:
            account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        else:
            found_account = await db.scalar(
                select(Account).where(
                    Account.company_id == company.id, Account.account_number == number
                )
            )
            if found_account is None:  # the plan's ukjent_konto, raced by a deletion
                raise DepreciationNotPostableError(f"konto {number} finnes ikke", [])
            account = found_account
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {account.account_number} er deaktivert. "
                "Aktiver den i kontoplanen før bokføring"
            )
        accounts[number] = account

    if standing is not None:
        await _reverse(
            db, company=company, voucher_pk=standing.id, created_by_user_id=created_by_user_id
        )
    journal = await _journal(db, company)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, year),
        financial_year=year,
        period=end.month,
        transaction_date=end,
        gl_posting_date=end,
        description=f"Avskrivninger {year}",
        voucher_type=DEPRECIATION_VOUCHER_TYPE,
        corrects_transaction_pk=standing.id if standing is not None else None,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [
        TransactionLine(
            record_id=str(number),
            account=accounts[line.account_number],
            description=line.description[:255],
            debit=line.debit,
            credit=line.credit,
        )
        for number, line in enumerate(checked.lines, start=1)
    ]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    rows: list[FixedAssetDepreciation] = []
    for s_ in checked.specification.saldi:
        for share in s_.accounts:
            # The basis is recorded for every saldo the voucher saw, zero and
            # negative included: it is what says a later change to the register
            # has moved the saldo under the voucher (avskrivning_utdatert).
            rows.append(
                _row(company, year, transaction, s_, share.account_number, saldo.BASIS, share.basis)
            )
            for kind, amount in (
                (saldo.DEPRECIATION, share.depreciation),
                (saldo.NEGATIVE_SALDO, share.income),
                (saldo.GAIN, max(share.settled_gain, ZERO)),
                (saldo.LOSS, max(-share.settled_gain, ZERO)),
            ):
                if amount > ZERO:
                    rows.append(
                        _row(company, year, transaction, s_, share.account_number, kind, amount)
                    )
    db.add_all(rows)
    await db.flush()
    return transaction


def _row(
    company: Company,
    year: int,
    transaction: Transaction,
    s: saldo.SaldoYear,
    account_number: str,
    kind: str,
    amount: Decimal,
) -> FixedAssetDepreciation:
    return FixedAssetDepreciation(
        company_id=company.id,
        year=year,
        transaction_pk=transaction.id,
        saldo_key=s.key,
        saldogruppe=s.saldogruppe.value,
        account_number=account_number,
        kind=kind,
        amount=amount,
    )


async def reverse(
    db: AsyncSession, *, company: Company, year: int, created_by_user_id: int | None = None
) -> Transaction:
    """Withdraw the year's depreciation without replacing it."""
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    financial_year = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if financial_year is not None and financial_year.closed_at is not None:
        raise RegisterYearClosedError(
            f"regnskapsåret {year} er avsluttet. Gjenåpne det under Årsavslutning først"
        )
    standing = await _standing(db, company, year)
    if standing is None:
        raise NoDepreciationError(f"det er ingen førte avskrivninger for {year} å reversere")
    await _refuse_if_later_posted(db, company, year)
    return await _reverse(
        db, company=company, voucher_pk=standing.id, created_by_user_id=created_by_user_id
    )


# --- What the year-end close says ---------------------------------------------------------


async def closing_findings(
    db: AsyncSession, *, company: Company, year: int, today: date
) -> list[Finding]:
    """Merknader for the year-end review: depreciation not posted, or posted and out of date.

    Merknader, not feil: a company may keep its driftsmidler elsewhere, or
    have none worth depreciating this year, and the close is still right.
    """
    has_register = await db.scalar(
        select(func.count()).select_from(FixedAsset).where(FixedAsset.company_id == company.id)
    ) or await db.scalar(
        select(func.count())
        .select_from(FixedAssetOpening)
        .where(FixedAssetOpening.company_id == company.id)
    )
    if not has_register:
        return []
    found = await plan(db, company=company, year=year, today=today)
    if found.standing is None and found.lines:
        return [
            merknad(
                "avskrivning_ikke_fort",
                f"Anleggsregisteret har avskrivninger for {year} som ikke er ført "
                f"({found.total} kr). Før dem under Anlegg før året avsluttes; et avsluttet "
                "år tar ikke imot flere bilag.",
            )
        ]
    return [f for f in found.findings if f.code == "avskrivning_utdatert"]
