"""Input resolution, read-only financial year inspection, and schedule preview."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import dimensions, parties, period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PERIODISERING_ACCOUNTS_BY_NUMBER
from myntos.domain.ledger.dimensions import DimensionNotFoundError
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    PartyNotFoundError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Party,
    Transaction,
)
from myntos.domain.periodisering.errors import InvalidAccrualError
from myntos.domain.periodisering.models import AccrualKind
from myntos.domain.periodisering.service.planning import (
    _FORBIDDEN_BALANCE_ACCOUNTS,
    _FORBIDDEN_RESULT_ACCOUNTS,
    _KIND_LABELS,
    DEFAULT_BALANCE_ACCOUNT,
    MAX_DESCRIPTION,
    MAX_NOTE,
    ORE,
    AccrualInput,
    AccrualPreview,
    PreviewWarning,
    ReclassificationPreview,
    _is_valid_pg_int32,
    _month_end,
    _reject_control_chars,
    _ResolvedInput,
    build_installment_plan,
    parse_start_month,
)


async def _resolve_input(
    db: AsyncSession, *, company: Company, data: AccrualInput
) -> _ResolvedInput:
    _reject_control_chars(data.description)
    _reject_control_chars(data.result_account_number)
    _reject_control_chars(data.balance_account_number)
    _reject_control_chars(data.start_month)
    _reject_control_chars(data.note, multiline=True)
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
        if not _is_valid_pg_int32(data.source_transaction_pk):
            raise VoucherNotFoundError("finner ikke bilaget")
        source_transaction = await ledger_service.get_voucher(
            db, company=company, voucher_pk=data.source_transaction_pk
        )
        if source_transaction.reverses_transaction_pk is not None:
            raise InvalidAccrualError(
                "kan ikke knytte periodisering til et reverseringsbilag; "
                "velg det opprinnelige bilaget"
            )
        reversed_source = await ledger_service._reversal_map(
            db, [source_transaction.id], company_id=company.id
        )
        if source_transaction.id in reversed_source:
            raise InvalidAccrualError(
                "kan ikke knytte periodisering til et reversert bilag; velg et gyldig bilag"
            )

    party: Party | None = None
    if data.party_pk is not None:
        if not _is_valid_pg_int32(data.party_pk):
            raise PartyNotFoundError("finner ikke kunden eller leverandøren")
        party = await parties.get_party(db, company=company, party_pk=data.party_pk)

    if any(not _is_valid_pg_int32(vid) for vid in data.dimension_value_ids):
        raise DimensionNotFoundError("finner ikke verdien")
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
    dates_to_check: list[date] = [item.posting_date for item in resolved.installments]
    if resolved.for_omklassifisering and resolved.reclassification_date is not None:
        dates_to_check.append(resolved.reclassification_date)
    locked_periods: set[tuple[int, int]] = set()
    for ym in sorted({(d.year, d.month) for d in dates_to_check}):
        if await period_locks.is_period_locked(db, company=company, year=ym[0], month=ym[1]):
            locked_periods.add(ym)

    warnings: list[PreviewWarning] = []
    seen: set[tuple[str, int]] = set()
    seen_periods: set[tuple[str, int, int]] = set()

    def inspect_date(day: date, *, label: str, block_closed: bool) -> None:
        if wound_up is not None and (day.year > wound_up.year or day > wound_up):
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
        elif (day.year, day.month) in locked_periods:
            pkey = ("periode_laast", day.year, day.month)
            if pkey not in seen_periods:
                seen_periods.add(pkey)
                warnings.append(
                    PreviewWarning(
                        code="periode_laast",
                        blocking=block_closed,
                        message=(
                            f"Perioden {day.year:04d}-{day.month:02d} er låst. Bilag i denne "
                            "måneden kan ikke bokføres før perioden eventuelt låses opp under "
                            "Periodelås."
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
