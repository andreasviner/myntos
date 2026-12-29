"""Chart, party, dimension, bank-account, and VAT-rate setup helpers for SAF-T moves."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor import opening
from myntos.domain.arsoppgjor.findings import Finding, merknad
from myntos.domain.ledger import dimensions, kontoplan, parties
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import (
    AccountInUseError,
    DuplicatePartyError,
    InvalidAccountNumberError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    DimensionValue,
    FinancialYear,
    Journal,
    PartyType,
    Transaction,
)
from myntos.saft import codes
from myntos.saft.mapping import AccountMappingChoice
from myntos.saft.opening_import import (
    AccountToAdd,
    PartyToAdd,
    bank_accounts_named,
    target_account,
)
from myntos.saft.reader import SaftBalances, SaftEntries
from myntos.saft.voucher_import import (
    DimensionToAdd,
    is_placeholder_tax_code,
    resolve_tax_code,
)

_RATE = Decimal("0.000001")


def _merge_accounts(groups: Sequence[Sequence[AccountToAdd]]) -> list[AccountToAdd]:
    merged: dict[str, AccountToAdd] = {}
    for group in groups:
        for add in group:
            known = merged.get(add.number)
            if known is None:
                merged[add.number] = add
                continue
            sources = tuple(dict.fromkeys(known.source_accounts + add.source_accounts))
            merged[add.number] = AccountToAdd(
                number=known.number,
                description=known.description,
                account_type=known.account_type,
                grouping_category=known.grouping_category,
                grouping_code=known.grouping_code,
                source_accounts=sources,
                is_bank_account=known.is_bank_account or add.is_bank_account,
            )
    return sorted(merged.values(), key=lambda add: add.number)


def _party_key(add: PartyToAdd) -> tuple[PartyType, str]:
    if add.orgnr:
        return add.party_type, f"orgnr:{add.orgnr}"
    norm = "".join(ch for ch in add.name.lower() if ch.isalnum())
    if norm:
        return add.party_type, f"navn:{norm}"
    return add.party_type, f"id:{add.source_id}"


def _merge_parties(groups: Sequence[Sequence[PartyToAdd]]) -> list[PartyToAdd]:
    merged: dict[tuple[PartyType, str], PartyToAdd] = {}
    numbers: set[tuple[PartyType, str]] = set()
    for group in groups:
        for add in group:
            key = _party_key(add)
            if key in merged:
                continue
            wanted = add.party_id
            # Each year's proposal took the old program's number when it was
            # free in Myntos; two years could each have found the same number
            # free for two different parties.
            if wanted is not None and (add.party_type, wanted) in numbers:
                wanted = None
            if wanted is not None:
                numbers.add((add.party_type, wanted))
            merged[key] = PartyToAdd(
                party_type=add.party_type,
                name=add.name,
                orgnr=add.orgnr,
                party_id=wanted,
                address_line=add.address_line,
                postal_code=add.postal_code,
                city=add.city,
                source_id=add.source_id,
            )
    return sorted(merged.values(), key=lambda add: (add.party_type.value, add.name.lower()))


def _merge_dimensions(groups: Sequence[Sequence[DimensionToAdd]]) -> list[DimensionToAdd]:
    merged: dict[tuple[str, str], DimensionToAdd] = {}
    for group in groups:
        for add in group:
            merged.setdefault((add.code, add.value), add)
    return sorted(merged.values(), key=lambda add: (add.code, add.value.zfill(12)))


async def _add_accounts(
    db: AsyncSession,
    company: Company,
    to_add: Sequence[AccountToAdd],
    *,
    created: date,
    user_id: int | None,
) -> None:
    open_years = list(
        await db.scalars(
            select(FinancialYear.year).where(
                FinancialYear.company_id == company.id, FinancialYear.closed_at.is_(None)
            )
        )
    )
    for add in to_add:
        pair = (add.grouping_category, add.grouping_code)
        # The file's pair was checked against one year's list. A pair the list
        # dropped or added in another open year is not forced on that year: the
        # account takes Myntos's default there, as any new account does.
        usable = all(codes.is_choosable_grouping(year, *pair) for year in open_years)
        created_account = await kontoplan.create_account(
            db,
            company=company,
            number=add.number,
            description=add.description,
            account_type=add.account_type,
            grouping=pair if usable else None,
            created_by_user_id=user_id,
            today=created,
        )
        if add.is_bank_account and not kontoplan.counts_as_bank(created_account):
            try:
                kontoplan.check_may_be_bank(created_account)
            except (AccountInUseError, InvalidAccountNumberError):
                pass
            else:
                created_account.is_bank_account = True
                await db.flush()


async def _add_parties(db: AsyncSession, company: Company, to_add: Sequence[PartyToAdd]) -> None:
    for add in to_add:
        try:
            async with db.begin_nested():
                await parties.create_party(
                    db,
                    company=company,
                    party_type=add.party_type,
                    name=add.name,
                    orgnr=add.orgnr,
                    party_id=add.party_id,
                    address_line=add.address_line,
                    postal_code=add.postal_code,
                    city=add.city,
                )
        except DuplicatePartyError:
            # The old program's number was taken after all; the party gets the
            # next free one, as any new party does.
            await parties.create_party(
                db,
                company=company,
                party_type=add.party_type,
                name=add.name,
                orgnr=add.orgnr,
                address_line=add.address_line,
                postal_code=add.postal_code,
                city=add.city,
            )


async def _add_dimensions(
    db: AsyncSession,
    company: Company,
    to_add: Sequence[DimensionToAdd],
    *,
    preview: bool = False,
) -> None:
    made: dict[str, int] = {}
    for add in to_add:
        dimension_pk = add.dimension_id or made.get(add.code)
        if dimension_pk is None:
            existing = await db.scalar(
                select(DimensionType).where(
                    DimensionType.company_id == company.id, DimensionType.code == add.code
                )
            )
            dimension = existing or await dimensions.create_dimension(
                db, company=company, code=add.code, description=add.dimension_description
            )
            dimension_pk = dimension.id
            made[add.code] = dimension_pk
        if preview:
            # Preview runs in a rolled-back transaction: validate and insert
            # directly without taking an exclusive ``DimensionType FOR UPDATE``
            # row lock that would stall concurrent live writes.
            code = dimensions.validate_value(add.value)
            name = dimensions._validate_description(add.description, "verdien")
            dim = await dimensions.get_dimension(
                db, company=company, dimension_pk=dimension_pk, populate_existing=True
            )
            if any(v.value.casefold() == code.casefold() for v in dim.values):
                continue
            val = DimensionValue(
                dimension_type_id=dim.id, value=code, description=name, is_active=True
            )
            db.add(val)
            await db.flush()
            dim.values.append(val)
        else:
            await dimensions.create_value(
                db,
                company=company,
                dimension_pk=dimension_pk,
                value=add.value,
                description=add.description,
            )


async def _mark_bank_accounts(
    db: AsyncSession,
    company: Company,
    files: Sequence[SaftBalances],
    *,
    may_chart: bool,
    account_mappings: Mapping[str, AccountMappingChoice] | None = None,
    mutate: bool = True,
) -> tuple[list[Finding], set[str]]:
    """Mark the accounts the files or mapping name as the company's bank, and say so.

    Returns ``(findings, marked_numbers)`` so the review can show which accounts
    count as bank accounts. When ``mutate`` is False (preview mode), computes the
    same findings and ``marked`` set without updating existing ``Account`` rows.
    """
    named: dict[str, str] = {}
    for balances in files:
        for number, bank in bank_accounts_named(
            balances, account_mappings=account_mappings
        ).items():
            named.setdefault(number, bank)
    explicit_bank_targets: set[str] = {
        choice.target_number
        for choice in (account_mappings or {}).values()
        if choice.is_bank_account is True and choice.target_number not in kontoplan.PAYMENT_ACCOUNTS
    }
    wanted_numbers = set(named) | explicit_bank_targets
    if not wanted_numbers:
        return [], set()
    accounts = {
        account.account_number: account
        for account in await db.scalars(
            select(Account).where(
                Account.company_id == company.id, Account.account_number.in_(wanted_numbers)
            )
        )
    }
    found: list[Finding] = []
    marked: set[str] = set()
    for number in sorted(wanted_numbers):
        account = accounts.get(number)
        if account is None:
            continue
        if kontoplan.counts_as_bank(account):
            marked.add(number)
            continue
        try:
            kontoplan.check_may_be_bank(account)
        except (AccountInUseError, InvalidAccountNumberError):
            continue
        bank_digits = named.get(number)
        what = (
            f"Konto {number} {account.description} er bankkontoen "
            f"{format_bank_account(bank_digits)}"
            if bank_digits is not None
            else f"Konto {number} {account.description} er valgt som bankkonto"
        )
        if may_chart:
            if mutate:
                account.is_bank_account = True
            marked.add(number)
            if bank_digits is not None:
                found.append(
                    merknad(
                        "bankkonto_merket",
                        f"{what}, og er merket som bankkonto: oversikten regner pengene der "
                        "med i banken, sammen med 1920. Bilagene står der det gamle programmet "
                        "førte dem, og nye betalinger føres på 1920. Merkingen kan tas av under "
                        "Kontoplan.",
                    )
                )
        else:
            found.append(
                merknad(
                    "bankkonto_utenfor_1920",
                    f"{what}. Be en administrator eller eier merke den som bankkonto under "
                    "Kontoplan, så regner oversikten pengene der med i banken.",
                )
            )
    if mutate:
        await db.flush()
    return found, marked


def record_observed_rates(entries: SaftEntries, seen: dict[str, set[Decimal]]) -> None:
    """Accumulate standard VAT rates used in ``entries`` into ``seen``, as fractions."""
    file_codes = entries.balances.tax_codes or {}
    for transaction in entries.transactions:
        for line in transaction.lines:
            for tax in line.taxes:
                standard, _, mapped_to_na = resolve_tax_code(tax.code, file_codes)
                if is_placeholder_tax_code(standard) or (
                    mapped_to_na and standard not in TAX_CODES_BY_CODE
                ):
                    continue
                if (
                    not tax.percentage.is_finite()
                    or tax.percentage < Decimal("0")
                    or tax.percentage >= Decimal("100000")
                ):
                    continue
                seen.setdefault(standard, set()).add((tax.percentage / 100).quantize(_RATE))


async def _has_books_before(db: AsyncSession, company: Company, year: int) -> bool:
    found = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.gl_posting_date < date(year, 1, 1),
        )
        .limit(1)
    )
    return found is not None


def _moved(
    lines: Sequence[opening.OpeningLineInput], moves: dict[str, str]
) -> list[opening.OpeningLineInput]:
    """The opening lines with the accounts the replaced balance had moved, moved again."""
    if not moves:
        return list(lines)
    moved: list[opening.OpeningLineInput] = []
    for line in lines:
        token = (line.description or "").split(" ", 1)[0]
        target = moves.get(token)
        if line.party_pk is None and target is not None and target_account(token) != target:
            adjusted = opening.OpeningLineInput(
                account_number=target,
                debit=line.debit,
                credit=line.credit,
                party_pk=line.party_pk,
                description=line.description,
            )
            moved.append(adjusted)
        else:
            moved.append(line)
    return moved
