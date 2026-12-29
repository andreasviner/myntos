"""Review findings and ledger reconciliation checks for annual depreciation.

Split out of :mod:`myntos.domain.anlegg.avskrivning` to keep each module
focused and under the modularity limit.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.anlegg import rules, saldo
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.anlegg.register import ASSET_ACCOUNT_PREFIXES
from myntos.domain.anlegg.rules import ZERO, Saldogruppe
from myntos.domain.arsoppgjor.findings import Finding, blocking, feil, merknad
from myntos.domain.ledger.chart import (
    DEPRECIATION_JOURNAL_ID,
    IMPORT_JOURNAL_ID,
    KNOWN_ACCOUNTS,
    OPENING_JOURNAL_ID,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)

if TYPE_CHECKING:
    from myntos.domain.anlegg.avskrivning import PlannedLine

_CENT = Decimal("0.01")
_MAX_ANLEGG_AMOUNT = Decimal("999999999999.99")


def _is_valid_choice_amount(value: Decimal) -> bool:
    if not isinstance(value, Decimal) or not value.is_finite():
        return False
    if value < ZERO or value > _MAX_ANLEGG_AMOUNT:
        return False
    try:
        return value == value.quantize(_CENT)
    except InvalidOperation:
        return False


def _current_basis(spec: saldo.SaldoSpecification) -> dict[tuple[str, str], Decimal]:
    return {
        (s.key, share.account_number): share.basis
        for s in spec.saldi
        for share in s.accounts
        if share.basis != ZERO
    }


def _comparable(lines: list[PlannedLine]) -> list[tuple[str, Decimal, Decimal]]:
    return sorted((line.account_number, line.debit, line.credit) for line in lines)


async def _voucher_lines(
    db: AsyncSession, company: Company, voucher_pk: int
) -> list[tuple[str, Decimal, Decimal]]:
    rows = await db.execute(
        select(Account.account_number, TransactionLine.debit, TransactionLine.credit)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Account.company_id == company.id,
            TransactionLine.transaction_pk == voucher_pk,
        )
    )
    return sorted((number, debit, credit) for number, debit, credit in rows.tuples())


async def _ledger_by_account(
    db: AsyncSession, company: Company, year: int, exclude_pk: int | None
) -> dict[str, Decimal]:
    """Debit minus credit per asset account, every posted voucher up to ``year``.

    The year's own standing depreciation is left out, so the balance compares
    with the saldo's basis, which is before the year's depreciation.
    """
    query = (
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.financial_year <= year,
        )
        .group_by(Account.account_number)
    )
    if exclude_pk is not None:
        query = query.where(
            Transaction.id != exclude_pk,
            # A reversal of the standing voucher cannot exist, but a voucher
            # and its reversal both left out keep the sum honest either way.
            func.coalesce(Transaction.reverses_transaction_pk, 0) != exclude_pk,
        )
    return {
        number: Decimal(str(debit)) - Decimal(str(credit))
        for number, debit, credit in (await db.execute(query)).tuples()
    }


async def _unregistered_purchases(
    db: AsyncSession, company: Company, year: int, assets: list[FixedAsset]
) -> list[str]:
    """Vouchers in ``year`` that debit an asset account and no asset in the register explains.

    An asset explains a voucher by naming it (``transaction_pk``), or by being
    on the same account, delivered the same year, at the same cost: a person
    who typed the asset in by hand has registered the purchase all the same.
    """
    linked = {a.transaction_pk for a in assets if a.transaction_pk is not None}
    typed = {
        (a.account_number, a.cost)
        for a in assets
        if a.transaction_pk is None and a.acquired_on.year == year
    }
    reversal = aliased(Transaction, name="purchase_reversal")
    rows = await db.execute(
        select(
            Transaction.id,
            Transaction.transaction_id,
            Account.account_number,
            TransactionLine.debit,
        )
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id.not_in(
                (DEPRECIATION_JOURNAL_ID, OPENING_JOURNAL_ID, IMPORT_JOURNAL_ID)
            ),
            Transaction.financial_year == year,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id)
            .where(
                reversal.reverses_transaction_pk == Transaction.id,
                reversal.posted_at.is_not(None),
            )
            .exists(),
            TransactionLine.debit > 0,
        )
        .order_by(Transaction.id)
    )
    found: list[str] = []
    for pk, voucher_no, number, debit in rows.tuples():
        if not number.startswith(ASSET_ACCOUNT_PREFIXES) or pk in linked:
            continue
        if (number, debit) in typed:
            continue
        label = f"{voucher_no} ({number})"
        if label not in found:
            found.append(label)
    return found


async def _findings(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    today: date,
    financial_year: FinancialYear | None,
    spec: saldo.SaldoSpecification,
    lines: list[PlannedLine],
    standing: Transaction | None,
    posted_basis: dict[tuple[str, str], Decimal],
    choices: Mapping[str, Decimal] | None,
) -> list[Finding]:
    findings: list[Finding] = []
    year_rules = rules.rules_for(year)
    wound_up = company.wound_up_on
    first = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
    )
    if wound_up is not None and year > wound_up.year:
        findings.append(
            feil(
                "etter_opplosning",
                f"Selskapet er oppløst {wound_up:%d.%m.%Y}, så avskrivninger for {year} kan "
                "ikke føres.",
            )
        )
    elif financial_year is None and (first is None or year < int(first)):
        findings.append(
            feil("ingen_regnskapsaar", f"Selskapet har ikke noe regnskapsår {year} i Myntos.")
        )
    elif financial_year is None:
        # A later year is opened on demand, as for any voucher, once there is
        # something to post in it; until then it ends on 31 December (or wound_up_on).
        end_date = (
            min(date(year, 12, 31), wound_up)
            if wound_up is not None and wound_up.year == year
            else date(year, 12, 31)
        )
        if today <= end_date:
            findings.append(
                feil(
                    "aaret_er_ikke_over",
                    f"Regnskapsåret {year} varer til {end_date:%d.%m.%Y}. Avskrivningene føres "
                    "når året er over, fordi kjøp og salg fram til årsskiftet endrer saldoen.",
                )
            )
    elif financial_year.closed_at is not None:
        findings.append(
            feil(
                "aaret_er_avsluttet",
                f"Regnskapsåret {year} er avsluttet, og et avsluttet år tar ikke imot bilag. "
                "Gjenåpne det under Årsavslutning hvis avskrivningene må føres eller rettes.",
            )
        )
    else:
        end_date = (
            min(financial_year.end_date, wound_up)
            if wound_up is not None and wound_up.year == year
            else financial_year.end_date
        )
        if today <= end_date:
            findings.append(
                feil(
                    "aaret_er_ikke_over",
                    f"Regnskapsåret {year} varer til {end_date:%d.%m.%Y}. "
                    "Avskrivningene føres når året er over, fordi kjøp og salg fram til "
                    "årsskiftet endrer saldoen.",
                )
            )
    if year_rules is None:
        findings.append(
            feil(
                "satser_mangler",
                f"Myntos har satsene og beløpsgrensene fra inntektsåret "
                f"{rules.earliest_year()}, og regner ikke ut avskrivninger for {year}.",
            )
        )
    elif year > rules.CONFIRMED_THROUGH:
        findings.append(
            merknad(
                "satser_ikke_bekreftet",
                f"Satsene for {year} er ikke kontrollert mot loven ennå. Myntos bruker satsene "
                f"fra {rules.CONFIRMED_THROUGH}; sjekk at de ikke er endret i statsbudsjettet.",
            )
        )
    if year < spec.start_year:
        findings.append(
            feil(
                "for_registerets_start",
                f"Anleggsregisteret begynner i {spec.start_year}. Avskrivningene for {year} ble "
                "ført i det gamle programmet.",
            )
        )

    assets = list(await db.scalars(select(FixedAsset).where(FixedAsset.company_id == company.id)))
    for asset in assets:
        group = Saldogruppe(asset.saldogruppe)
        if (
            group not in rules.COLLECTIVE | rules.PER_BUILDING
            and asset.acquired_on.year < spec.start_year
            and asset.opening_value is None
        ):
            findings.append(
                feil(
                    "mangler_inngaende_verdi",
                    f"«{asset.description}» ble levert før {spec.start_year}, det første året "
                    "registeret dekker, og har ingen skattemessig verdi ved inngangen til året. "
                    "Oppgi den på driftsmidlet.",
                )
            )

    accounts_by_number = {
        a.account_number: a
        for a in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    missing = sorted(
        {line.account_number for line in lines} - set(accounts_by_number) - set(KNOWN_ACCOUNTS)
    )
    for number in missing:
        findings.append(
            feil(
                "ukjent_konto",
                f"Konto {number} finnes ikke i kontoplanen. Legg den til, eller flytt "
                "driftsmidlene som står på den til en konto som finnes.",
            )
        )
    for number in sorted({line.account_number for line in lines}):
        acc = accounts_by_number.get(number)
        if acc is not None and not acc.is_active:
            findings.append(
                feil(
                    "inaktiv_konto",
                    f"Konto {number} er deaktivert i kontoplanen. "
                    "Aktiver den før avskrivningene bokføres.",
                )
            )

    overflowed = any(
        abs(amt) > _MAX_ANLEGG_AMOUNT
        for s in spec.saldi
        for share in s.accounts
        for amt in (share.basis, share.depreciation, share.income, share.settled_gain)
    ) or any(
        abs(line.debit) > _MAX_ANLEGG_AMOUNT or abs(line.credit) > _MAX_ANLEGG_AMOUNT
        for line in lines
    )
    if overflowed:
        findings.append(
            feil(
                "belop_for_stort",
                "Samlet saldobeløp eller avskrivningsbeløp er for stort til å bokføres.",
            )
        )

    if spec.unposted_years:
        years = ", ".join(str(y) for y in spec.unposted_years)
        findings.append(
            merknad(
                "tidligere_aar_uten_avskrivning",
                f"Det er ikke ført avskrivninger fra registeret for {years}. Saldoen er da "
                "regnet uten avskrivning de årene; før dem først hvis de skulle vært tatt.",
            )
        )

    if choices:
        by_key = {s.key: s for s in spec.saldi}
        for key, value in choices.items():
            found = by_key.get(key)
            if not _is_valid_choice_amount(value):
                findings.append(
                    feil("ugyldig_valg", f"Beløpet for saldo {key} er ikke et gyldig kronebeløp.")
                )
            elif found is None:
                findings.append(feil("ukjent_saldo", f"Det finnes ingen saldo {key} i {year}."))
            elif found.max_depreciation > ZERO and value > found.max_depreciation:
                findings.append(
                    feil(
                        "over_maks",
                        f"{found.label}: høyst {found.max_depreciation} kan avskrives i {year}.",
                    )
                )
            elif found.min_income > ZERO and not found.min_income <= value <= -found.basis:
                findings.append(
                    feil(
                        "under_minstebelop",
                        f"{found.label}: minst {found.min_income} og høyst {-found.basis} av "
                        "den negative saldoen skal inntektsføres.",
                    )
                )
            elif found.max_depreciation == ZERO and found.min_income == ZERO:
                findings.append(
                    feil("ingen_valg", f"{found.label}: her er det ingenting å velge i {year}.")
                )

    ledger = await _ledger_by_account(
        db, company, year, standing.id if standing is not None else None
    )
    basis_by_account: dict[str, Decimal] = {}
    for s in spec.saldi:
        for share in s.accounts:
            if share.account_number:
                basis_by_account[share.account_number] = (
                    basis_by_account.get(share.account_number, ZERO)
                    + share.basis
                    + share.grant_clawback
                )
    for number, basis in sorted(basis_by_account.items()):
        booked = ledger.get(number, ZERO)
        if booked != basis:
            findings.append(
                merknad(
                    "konto_avviker",
                    f"Konto {number} står med {booked} i regnskapet, men registeret har "
                    f"{basis} på den før årets avskrivning. Det kan være et kjøp som ikke er "
                    "registrert, et salg ført på en annen konto, eller en inngående saldo som "
                    "ikke stemmer med balansen.",
                )
            )

    unregistered = await _unregistered_purchases(db, company, year, assets)
    if unregistered:
        findings.append(
            merknad(
                "kjop_ikke_i_registeret",
                "Disse bilagene fører noe på en konto for anleggsmidler uten at det står i "
                "registeret: " + ", ".join(unregistered) + ". Registrer driftsmidlet, og knytt "
                "det til bilaget.",
            )
        )

    if year_rules is not None:
        small = [
            a.description
            for a in assets
            if a.acquired_on.year == year
            and a.opening_value is None
            and Saldogruppe(a.saldogruppe) in rules.SALDO_GROUPS
            and a.cost < year_rules.capitalisation_limit
        ]
        if small:
            findings.append(
                merknad(
                    "under_belopsgrensen",
                    f"Kostet under {year_rules.capitalisation_limit:,.0f}".replace(",", " ")
                    + " kroner: "
                    + ", ".join(f"«{d}»" for d in small)
                    + ". Slike kjøp kan også føres som kostnad med en gang (skatteloven § 14-40 "
                    "annet ledd). Påkostning på et driftsmiddel som avskrives, skal likevel "
                    "på saldo.",
                )
            )

    if standing is not None:
        # Out of date when the voucher would come out different, or when a
        # saldo's basis moved under it: a choice of 10 000 out of 20 000 is
        # still a lawful voucher once a new machine joins the group, but it was
        # not made on the saldo the group has now.
        recorded = {k: v for k, v in posted_basis.items() if v != ZERO}
        if _comparable(lines) != await _voucher_lines(db, company, standing.id) or (
            recorded != _current_basis(spec)
        ):
            findings.append(
                merknad(
                    "avskrivning_utdatert",
                    f"Avskrivningene for {year} er ført, men registeret gir ikke lenger det "
                    "samme bilaget. Rett dem hvis endringen i registeret er riktig.",
                )
            )
    elif not lines and not blocking(findings):
        findings.append(
            feil("ingenting_a_fore", f"Registeret har ingen avskrivning å føre for {year}.")
        )
    return findings
