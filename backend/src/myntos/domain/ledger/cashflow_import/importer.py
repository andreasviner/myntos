"""Database validation, preview evaluation, and transactional booking for cash-flow import."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import landbruk, period_locks, posting, vatstatus
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection, CashFlowType, types_for
from myntos.domain.ledger.cashflow import requires_bilag as cashflow_requires_bilag
from myntos.domain.ledger.chart import CREDIT_CARD_ACCOUNT, TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import InvalidCashFlowImportError, LedgerError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod

from .catalogue import _company_active_catalogue
from .constants import (
    _NON_DIGITS_RE,
    _SAFT_LONG_TEXT_MAX,
    _XML_ILLEGAL_CTRL_RE,
    MAX_IMPORT_BYTES,
    MAX_IMPORT_ROWS,
    _name_key,
)
from .parsing import (
    _candidate_from_input,
    _candidate_from_spreadsheet_row,
    _extract_rows_with_numbers,
    _resolve_category,
    _resolve_tax_code,
)
from .types import (
    CashFlowImportResult,
    CashFlowImportRowInput,
    CashFlowImportRowOutcome,
    _RowCandidate,
)


async def _check_date_postable(db: AsyncSession, company: Company, on: date) -> str | None:
    """Read-only date guard mirroring ``record_cash_flow`` for accurate previews."""
    wound_up = company.wound_up_on
    if wound_up is not None and (on.year > wound_up.year or on > wound_up):
        return (
            f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
            "det går ikke an å føre etter det"
        )
    existing = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if existing is not None:
        if existing.closed_at is not None:
            return f"regnskapsåret {on.year} er avsluttet"
    else:
        earliest = await db.scalar(
            select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
        )
        if earliest is not None and on.year < int(earliest):
            return (
                f"selskapets første regnskapsår i Myntos er {int(earliest)}; "
                f"det går ikke an å føre på {on.year}"
            )
    if await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month):
        return (
            f"perioden {on.year:04d}-{on.month:02d} er låst. Lås den opp under Periodelås "
            "før du bokfører i denne måneden"
        )
    return None


async def _existing_cashflow_signatures(
    db: AsyncSession,
    *,
    company: Company,
    dates: set[date],
) -> set[tuple[date, CashFlowDirection, Decimal, str]]:
    """Return ``(date, direction, gross_amount, lowered_desc)`` for existing standing vouchers."""
    if not dates:
        return set()
    min_date, max_date = min(dates), max(dates)
    reversed_ids = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.is_not(None),
            )
        )
    )
    txs = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date >= min_date,
                Transaction.transaction_date <= max_date,
                Transaction.reverses_transaction_pk.is_(None),
            )
            .options(selectinload(Transaction.lines))
        )
    )
    bank_accounts = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.is_bank_account.is_(True) | Account.account_number.in_(("1900", "1920")),
            )
        )
    )
    card_account_ids = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
    )
    sigs: set[tuple[date, CashFlowDirection, Decimal, str]] = set()
    for tx in txs:
        if tx.id in reversed_ids:
            continue
        cash_delta = ZERO
        has_cash_line = False
        for line in tx.lines:
            if line.account_id in bank_accounts:
                has_cash_line = True
                cash_delta += line.debit - line.credit
        if not has_cash_line and card_account_ids:
            for line in tx.lines:
                if line.account_id in card_account_ids:
                    has_cash_line = True
                    cash_delta += line.debit - line.credit
        if not has_cash_line or cash_delta == ZERO:
            continue
        direction = CashFlowDirection.INN if cash_delta > ZERO else CashFlowDirection.UT
        sigs.add(
            (
                tx.transaction_date,
                direction,
                quantize_money(abs(cash_delta)),
                _name_key(tx.description),
            )
        )
    return sigs


async def _evaluate_and_book_candidates(
    db: AsyncSession,
    *,
    company: Company,
    candidates: Sequence[_RowCandidate],
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    if not candidates:
        raise InvalidCashFlowImportError(
            "Filen inneholder ingen betalingsrader under kolonneoverskriftene"
        )
    if len(candidates) > MAX_IMPORT_ROWS:
        raise InvalidCashFlowImportError(
            f"Filen har {len(candidates)} rader, som er over grensen på {MAX_IMPORT_ROWS} rader "
            "per opplasting. Del filen opp og last inn i flere omganger."
        )

    on_today = today or date.today()
    segments = landbruk.segments_for(company)
    all_segment_types = list(types_for(segments=segments))
    (
        _reg_today,
        active_by_num,
        active_acct_types,
        _active_types_today,
        _allowed_today,
    ) = await _company_active_catalogue(db, company=company, on_date=on_today)
    active_types_all_dates = [t for t in all_segment_types if t.account_number in active_acct_types]

    # Load existing parties scoped strictly to this company.
    parties = list(await db.scalars(select(Party).where(Party.company_id == company.id)))
    party_by_orgnr: dict[str, Party] = {p.orgnr: p for p in parties if p.orgnr}
    party_by_name: dict[str, Party] = {_name_key(p.name): p for p in parties}

    # Pre-scan valid dates to check existing vouchers in one query.
    parsed_dates: set[date] = {c.occurred_on for c in candidates if c.occurred_on is not None}
    existing_sigs = await _existing_cashflow_signatures(db, company=company, dates=parsed_dates)

    outcomes: list[CashFlowImportRowOutcome] = []
    valid_count = 0
    booked_count = 0
    error_count = 0
    duplicate_warning_count = 0
    high_vat_warning_count = 0
    missing_bilag_count = 0
    total_in = ZERO
    total_out = ZERO
    total_vat = ZERO
    total_reverse_charge_vat = ZERO
    reverse_charge_count = 0
    total_credit_card = ZERO

    for cand in candidates:
        row_no = cand.row_number
        clean_desc = _XML_ILLEGAL_CTRL_RE.sub("", cand.raw_desc).strip()
        clean_party = _XML_ILLEGAL_CTRL_RE.sub("", cand.raw_party).strip()

        # Best-effort category resolution even on rows with date/amount errors so
        # the interactive browser preview keeps every valid field pre-filled.
        probe_date = cand.occurred_on or on_today
        registered_on_probe = vatstatus.registered_on(company, probe_date)
        active_for_probe = [
            t
            for t in active_types_all_dates
            if registered_on_probe or t.code not in vatstatus.REGISTERED_ONLY_TYPES
        ]
        best_entry, best_acct_override, cat_err = _resolve_category(
            cand.raw_category,
            cand.raw_account,
            direction=cand.direction,
            registered=registered_on_probe,
            active_types=active_for_probe,
            all_segment_types=all_segment_types,
            active_account_types=active_acct_types,
            segments=segments,
        )

        def _err(
            msg: str,
            *,
            rn: int = row_no,
            occ: date | None = cand.occurred_on,
            direction_val: CashFlowDirection | None = cand.direction,
            entry: CashFlowType | None = best_entry,
            acct: str | None = best_acct_override,
            t_code: str | None = None,
            desc: str = clean_desc[:_SAFT_LONG_TEXT_MAX],
            party: str | None = clean_party or None,
            method: PaymentMethod = cand.payment_method,
            gross: Decimal = cand.gross_input or ZERO,
            explicit_vat: Decimal | None = cand.explicit_vat_input,
        ) -> CashFlowImportRowOutcome:
            return CashFlowImportRowOutcome(
                row_number=rn,
                occurred_on=occ,
                direction=direction_val or (entry.direction if entry else None),
                type_code=entry.code if entry else None,
                type_label=entry.label if entry else None,
                account_number=acct or (entry.account_number if entry else None),
                tax_code=t_code,
                description=desc,
                party_name=party,
                party_action="error",
                payment_method=method,
                net_amount=ZERO,
                vat_amount=ZERO,
                gross_amount=gross,
                requires_bilag=cashflow_requires_bilag(entry.code) if entry else False,
                possible_duplicate=False,
                status="error",
                message=msg,
                explicit_vat_amount=explicit_vat,
                vat_free_amount=ZERO,
            )

        # 1. Date
        if cand.date_error is not None or cand.occurred_on is None:
            error_count += 1
            outcomes.append(_err(cand.date_error or "dato mangler"))
            continue
        occurred_on = cand.occurred_on

        # 2. Direction & payment method
        if cand.direction_error is not None:
            error_count += 1
            outcomes.append(_err(cand.direction_error))
            continue

        if cand.method_error is not None:
            error_count += 1
            outcomes.append(_err(cand.method_error))
            continue
        payment_method = cand.payment_method

        # 3. Amount
        if cand.amount_error is not None:
            error_count += 1
            outcomes.append(_err(cand.amount_error))
            continue

        # 4. Category
        if cat_err is not None or best_entry is None:
            error_count += 1
            outcomes.append(_err(cat_err or "ugyldig kategori"))
            continue
        entry_type = best_entry
        account_override = best_acct_override
        effective_account = account_override or entry_type.account_number
        resolved_direction = entry_type.direction

        # Credit card guard: paying a credit card bill cannot be paid by credit card,
        # and deactivated payment accounts (e.g. 2385 switched off) are refused.
        if payment_method is PaymentMethod.KREDITTKORT and effective_account == CREDIT_CARD_ACCOUNT:
            error_count += 1
            outcomes.append(
                _err(
                    "betaling av kredittkort må føres via bankkonto eller kontant, "
                    "ikke kredittkort",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue
        if payment_method.account_number not in active_by_num:
            error_count += 1
            outcomes.append(
                _err(
                    f"konto {payment_method.account_number} er deaktivert. Aktiver den i "
                    "kontoplanen, eller velg en annen betalingsmåte",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue

        # 5. VAT code
        tax_code, vat_err = _resolve_tax_code(
            cand.raw_vat,
            company=company,
            occurred_on=occurred_on,
            entry_type=entry_type,
        )
        if vat_err is not None or tax_code is None:
            error_count += 1
            outcomes.append(
                _err(
                    vat_err or "ugyldig mva-kode",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue

        # 6. Derive exact net / VAT / gross (honoring explicit partial VAT override)
        if cand.explicit_vat_error is not None:
            error_count += 1
            outcomes.append(
                _err(
                    cand.explicit_vat_error,
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                )
            )
            continue

        seed_tax = TAX_CODES_BY_CODE.get(tax_code)
        tax_rate = seed_tax.rate if seed_tax is not None else ZERO
        if cand.gross_input is not None:
            gross_amount = cand.gross_input
        else:
            assert cand.net_input is not None  # noqa: S101
            if seed_tax is not None and (seed_tax.reverse_charge or seed_tax.vat_only):
                gross_amount = cand.net_input
            else:
                gross_amount = quantize_money(
                    cand.net_input + posting.compute_tax(cand.net_input, tax_rate)
                )

        explicit_vat = cand.explicit_vat_input
        # Foreign invoices subject to reverse charge (e.g. code 86/87/88/89, 81-84,
        # 91-92) print 0 % / 0.00 VAT on the invoice itself, so users naturally enter
        # 0 in the optional VAT amount column. Treat 0 as no override so Myntos
        # calculates the statutory reverse-charge VAT automatically instead of
        # failing the row.
        if explicit_vat == ZERO and seed_tax is not None and seed_tax.reverse_charge:
            explicit_vat = None
        vat_free_amount = ZERO
        if explicit_vat is not None:
            try:
                taxable_net, preview_vat, vat_free_amount = ledger_service.resolve_explicit_vat(
                    gross_amount,
                    tax_rate,
                    tax_code=tax_code,
                    seed=seed_tax,
                    vat_amount=explicit_vat,
                )
            except LedgerError as err:
                error_count += 1
                outcomes.append(
                    _err(
                        str(err),
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue
            if seed_tax is not None and seed_tax.vat_only:
                preview_net = ZERO
            else:
                preview_net = taxable_net + vat_free_amount
        elif seed_tax is not None and seed_tax.vat_only:
            preview_net, preview_vat = ZERO, gross_amount
        elif seed_tax is not None and seed_tax.reverse_charge:
            preview_net, preview_vat = gross_amount, posting.compute_tax(gross_amount, tax_rate)
        else:
            preview_net, preview_vat = posting.split_gross(gross_amount, tax_rate)

        # 7. Text safety & length (SAF-T XML 1.0 bounds)
        if len(clean_party) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                _err(
                    f"motpartens navn er lengre enn {_SAFT_LONG_TEXT_MAX} tegn",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )
            continue

        if clean_desc:
            voucher_desc = clean_desc[:_SAFT_LONG_TEXT_MAX]
        elif clean_party:
            voucher_desc = f"{clean_party}: {entry_type.label}"[:_SAFT_LONG_TEXT_MAX]
        else:
            voucher_desc = entry_type.label[:_SAFT_LONG_TEXT_MAX]

        # 8. Optional orgnr check & party match
        cleaned_orgnr: str | None = None
        if cand.raw_orgnr:
            digits = _NON_DIGITS_RE.sub("", cand.raw_orgnr)
            try:
                cleaned_orgnr = validate_orgnr(digits)
            except LedgerError:
                error_count += 1
                outcomes.append(
                    _err(
                        f"ugyldig organisasjonsnummer {cand.raw_orgnr!r}",
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        desc=voucher_desc,
                        party=clean_party or None,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue

        matched_party: Party | None = None
        if cleaned_orgnr is not None:
            matched_party = party_by_orgnr.get(cleaned_orgnr)
        if matched_party is None and clean_party:
            matched_party = party_by_name.get(_name_key(clean_party))

        # 9. Period lock / closed year / tax rate verification
        period_err = await _check_date_postable(db, company, occurred_on)
        if period_err is not None:
            error_count += 1
            outcomes.append(
                _err(
                    period_err,
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    desc=voucher_desc,
                    party=clean_party or None,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )
            continue

        needs_bilag = cashflow_requires_bilag(entry_type.code)
        is_possible_dup = (
            occurred_on,
            resolved_direction,
            gross_amount,
            _name_key(voucher_desc),
        ) in existing_sigs

        is_rounding_vat = ledger_service.is_vat_rounding_adjustment(gross_amount, vat_free_amount)
        is_high_vat = vat_free_amount < ZERO and not is_rounding_vat
        # Deductible reverse-charge codes (81, 83, 86, 88, 91) post matching output
        # (+2700) and input (-2710) VAT so net VAT payable is 0 kr. Summing them
        # into total_vat made Excel previews look as if extra VAT was being owed on
        # foreign invoices, so they are accumulated separately instead.
        is_reverse_charge = seed_tax is not None and seed_tax.reverse_charge
        is_reverse_charge_deductible = (
            seed_tax is not None
            and seed_tax.reverse_charge
            and seed_tax.deductible
            and preview_vat > ZERO
        )

        if dry_run:
            try:
                db_tax = await ledger_service._resolve_tax_code(db, company, tax_code)
                posting.rate_on(db_tax, occurred_on)
            except (LedgerError, posting.PostingError) as err:
                error_count += 1
                outcomes.append(
                    _err(
                        str(err),
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        desc=voucher_desc,
                        party=clean_party or None,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue

            if matched_party is not None:
                party_action = "existing"
            elif clean_party and create_missing_parties:
                party_action = "will_create"
            else:
                party_action = "none"

            valid_count += 1
            if is_possible_dup:
                duplicate_warning_count += 1
            if is_high_vat:
                high_vat_warning_count += 1
            if needs_bilag:
                missing_bilag_count += 1
            if resolved_direction is CashFlowDirection.INN:
                total_in += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card -= gross_amount
            else:
                total_out += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card += gross_amount
            if is_reverse_charge_deductible:
                total_reverse_charge_vat += preview_vat
                reverse_charge_count += 1
            else:
                total_vat += preview_vat

            if is_possible_dup:
                preview_msg = "mulig duplikat av allerede bokført betaling"
            elif is_high_vat:
                preview_msg = (
                    "høy mva: overstiger vanlig sats for beløpet, avgiftsfritt fradrag "
                    "føres på egen linje. Sjekk mot fakturaen"
                )
            elif is_rounding_vat:
                preview_msg = "øresavrunding, justeres automatisk uten mva"
            elif vat_free_amount > ZERO:
                preview_msg = "delvis mva, splittes automatisk i to linjer"
            else:
                preview_msg = "klar for bokføring"

            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_no,
                    occurred_on=occurred_on,
                    direction=resolved_direction,
                    type_code=entry_type.code,
                    type_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    description=voucher_desc,
                    party_name=matched_party.name if matched_party else (clean_party or None),
                    party_action=party_action,
                    payment_method=payment_method,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    requires_bilag=needs_bilag,
                    possible_duplicate=is_possible_dup,
                    status="preview",
                    message=preview_msg,
                    explicit_vat_amount=explicit_vat,
                    vat_free_amount=vat_free_amount,
                    high_vat_warning=is_high_vat,
                    reverse_charge=is_reverse_charge,
                    reverse_charge_deductible=is_reverse_charge_deductible,
                )
            )
            continue

        # Book inside a per-row savepoint so one failing row never rolls back valid ones.
        created_party_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                party = matched_party
                if party is None and clean_party and create_missing_parties:
                    party_type = (
                        PartyType.KUNDE
                        if entry_type.books_as is CashFlowDirection.INN
                        else PartyType.LEVERANDOR
                    )
                    party = await party_service.create_party(
                        db,
                        company=company,
                        party_type=party_type,
                        name=clean_party,
                        orgnr=cleaned_orgnr,
                    )
                    created_party_in_sp = party
                    party_action = "created"
                elif party is not None:
                    party_action = "existing"
                else:
                    party_action = "none"

                tx = await ledger_service.record_cash_flow(
                    db,
                    company=company,
                    type_code=entry_type.code,
                    occurred_on=occurred_on,
                    gross_amount=gross_amount,
                    description=voucher_desc,
                    tax_code=tax_code,
                    vat_amount=explicit_vat,
                    payment_method=payment_method,
                    party_pk=party.id if party is not None else None,
                    account_number=account_override,
                    created_by_user_id=created_by_user_id,
                )

            if created_party_in_sp is not None:
                if created_party_in_sp.orgnr:
                    party_by_orgnr[created_party_in_sp.orgnr] = created_party_in_sp
                party_by_name[_name_key(created_party_in_sp.name)] = created_party_in_sp

            valid_count += 1
            booked_count += 1
            if is_possible_dup:
                duplicate_warning_count += 1
            if is_high_vat:
                high_vat_warning_count += 1
            if needs_bilag:
                missing_bilag_count += 1
            if resolved_direction is CashFlowDirection.INN:
                total_in += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card -= gross_amount
            else:
                total_out += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card += gross_amount
            if is_reverse_charge_deductible:
                total_reverse_charge_vat += preview_vat
                reverse_charge_count += 1
            else:
                total_vat += preview_vat

            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_no,
                    occurred_on=occurred_on,
                    direction=resolved_direction,
                    type_code=entry_type.code,
                    type_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    description=voucher_desc,
                    party_name=party.name if party is not None else (clean_party or None),
                    party_action=party_action,
                    payment_method=payment_method,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    requires_bilag=needs_bilag,
                    possible_duplicate=is_possible_dup,
                    status="booked",
                    message=f"bokført som bilag {tx.transaction_id}",
                    explicit_vat_amount=explicit_vat,
                    vat_free_amount=vat_free_amount,
                    high_vat_warning=is_high_vat,
                    reverse_charge=is_reverse_charge,
                    reverse_charge_deductible=is_reverse_charge_deductible,
                    voucher_id=tx.id,
                    voucher_no=tx.transaction_id,
                )
            )
        except (LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                _err(
                    str(err),
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    desc=voucher_desc,
                    party=clean_party or None,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )

    return CashFlowImportResult(
        dry_run=dry_run,
        total_rows=len(candidates),
        valid_count=valid_count,
        booked_count=booked_count,
        error_count=error_count,
        duplicate_warning_count=duplicate_warning_count,
        missing_bilag_count=missing_bilag_count,
        total_in=total_in,
        total_out=total_out,
        net=total_in - total_out,
        total_vat=total_vat,
        rows=tuple(outcomes),
        total_credit_card=total_credit_card,
        high_vat_warning_count=high_vat_warning_count,
        total_reverse_charge_vat=total_reverse_charge_vat,
        reverse_charge_count=reverse_charge_count,
    )


async def import_cashflow_spreadsheet(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    """Preview or post payments in and out from an Excel (``.xlsx``) or CSV file."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidCashFlowImportError("Filen er tom")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise InvalidCashFlowImportError("Filen er større enn 5 MB")

    _headers, indexed_rows = _extract_rows_with_numbers(raw_bytes)
    candidates = [_candidate_from_spreadsheet_row(row_no, row) for row_no, row in indexed_rows]
    return await _evaluate_and_book_candidates(
        db,
        company=company,
        candidates=candidates,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
        today=today,
    )


async def import_cashflow_rows(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[CashFlowImportRowInput],
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    """Preview or post reviewed/adjusted cash-flow import rows submitted as JSON."""
    if not rows:
        raise InvalidCashFlowImportError("Listen inneholder ingen betalingsrader å importere")
    candidates = [_candidate_from_input(item) for item in rows]
    return await _evaluate_and_book_candidates(
        db,
        company=company,
        candidates=candidates,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
        today=today,
    )
