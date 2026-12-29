"""Database validation, preview evaluation, and transactional booking for cash-flow import."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.domain.ledger import cashflow, kontoplan, landbruk, period_locks, posting, vatstatus
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection, CashFlowType, types_for
from myntos.domain.ledger.cashflow import requires_bilag as cashflow_requires_bilag
from myntos.domain.ledger.chart import (
    CREDIT_CARD_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    RECEIVABLES_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import InvalidCashFlowImportError, LedgerError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Party,
    PartyType,
    TaxCode,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod

from .catalogue import _company_active_catalogue
from .constants import (
    _SAFT_LONG_TEXT_MAX,
    _XML_ILLEGAL_CTRL_RE,
    MAX_IMPORT_BYTES,
    MAX_IMPORT_ROWS,
    _name_key,
)
from .ledger_checks import (
    _existing_cashflow_signatures,
    _PartyIndex,
    _unallocated_subledger_balance,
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


@dataclass(frozen=True)
class _ValidatedImportRow:
    """One read-only validated row staged for transactional booking."""

    row_number: int
    occurred_on: date
    resolved_direction: CashFlowDirection
    entry_type: CashFlowType
    account_override: str | None
    effective_account: str
    tax_code: str
    voucher_desc: str
    clean_party: str
    cleaned_orgnr: str | None
    expected_party_type: PartyType
    payment_method: PaymentMethod
    gross_amount: Decimal
    explicit_vat: Decimal | None
    preview_net: Decimal
    preview_vat: Decimal
    vat_free_amount: Decimal
    needs_bilag: bool
    is_possible_dup: bool
    is_high_vat: bool
    is_reverse_charge: bool
    is_reverse_charge_deductible: bool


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

    on_today = today or oslo_today()
    segments = landbruk.segments_for(company)
    # Keep all segment types (without filtering by organisation_form) so AS/ASA
    # companies typing "Uttak til eier" or "Owner withdrawal" reach _check_entry
    # and receive the statutory refusal rather than a generic unknown-category error.
    all_segment_types = list(types_for(segments=segments))
    (
        _reg_today,
        active_by_num,
        active_acct_types,
        _active_types_today,
        _allowed_today,
    ) = await _company_active_catalogue(db, company=company, on_date=on_today)
    active_types_all_dates = [
        t
        for t in types_for(segments=segments, organisation_form=company.organisation_form)
        if t.account_number in active_acct_types
    ]

    # Load existing parties scoped strictly to this company in deterministic ID
    # order, keyed by party_type so customer and supplier subledgers never
    # cross-match and distinct orgnrs with the same name never silently merge.
    parties = list(
        await db.scalars(
            select(Party).where(Party.company_id == company.id).order_by(Party.id.asc())
        )
    )
    party_index = _PartyIndex(parties)
    tax_codes_by_code: dict[str, TaxCode] = {
        tc.code: tc
        for tc in await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    }

    # Pre-scan valid dates to check existing vouchers in one query.
    parsed_dates: set[date] = {c.occurred_on for c in candidates if c.occurred_on is not None}
    existing_sigs = await _existing_cashflow_signatures(db, company=company, dates=parsed_dates)
    remaining_unallocated_subledger: dict[str, Decimal] = {}

    staged: list[CashFlowImportRowOutcome | _ValidatedImportRow] = []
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
            organisation_form=company.organisation_form,
            raw_vat=cand.raw_vat,
            company=company,
            occurred_on=probe_date,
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
            staged.append(_err(cand.date_error or "dato mangler"))
            continue
        occurred_on = cand.occurred_on

        # 2. Direction & payment method
        if cand.direction_error is not None:
            error_count += 1
            staged.append(_err(cand.direction_error))
            continue

        if cand.method_error is not None:
            error_count += 1
            staged.append(_err(cand.method_error))
            continue
        payment_method = cand.payment_method

        # 3. Amount
        if cand.amount_error is not None:
            error_count += 1
            staged.append(_err(cand.amount_error))
            continue

        # 4. Category
        if cat_err is not None or best_entry is None:
            error_count += 1
            staged.append(_err(cat_err or "ugyldig kategori"))
            continue
        entry_type = best_entry
        account_override = best_acct_override
        effective_account = account_override or entry_type.account_number
        resolved_direction = entry_type.direction

        # Credit card guard: paying a credit card bill or settling customer
        # receivables (1500) cannot be booked via credit card, and deactivated
        # payment accounts (e.g. 2385 switched off) are refused.
        if payment_method is PaymentMethod.KREDITTKORT and effective_account == CREDIT_CARD_ACCOUNT:
            error_count += 1
            staged.append(
                _err(
                    "betaling av kredittkort må føres via bankkonto eller kontant, "
                    "ikke kredittkort",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue
        if payment_method is PaymentMethod.KREDITTKORT and effective_account == RECEIVABLES_ACCOUNT:
            error_count += 1
            staged.append(
                _err(
                    "innbetaling på kundefordring må føres via bankkonto eller kontant, "
                    "ikke kredittkort",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue
        if payment_method.account_number not in active_by_num:
            error_count += 1
            staged.append(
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
            staged.append(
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
            staged.append(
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
        db_tax = tax_codes_by_code.get(tax_code)
        if db_tax is None:
            error_count += 1
            staged.append(
                _err(
                    f"mva-koden {tax_code!r} finnes ikke for dette selskapet",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                )
            )
            continue

        # Check dissolution, closed year, pre-books year, and monthly period lock
        # BEFORE posting.rate_on (matching record_cash_flow's ensure_financial_year
        # precedence) and BEFORE subledger unallocated-balance consumption so
        # pre-books dates report period_outside_books instead of NoTaxRateError.
        period_err = await period_locks.check_date_postable_readonly(db, company, occurred_on)
        if period_err is not None:
            error_count += 1
            staged.append(
                _err(
                    period_err,
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=(
                        INPUT_VAT_ACCOUNT
                        if seed_tax is not None and seed_tax.vat_only
                        else effective_account
                    ),
                    t_code=tax_code,
                )
            )
            continue

        try:
            tax_rate = posting.rate_on(db_tax, occurred_on)
        except (LedgerError, posting.PostingError) as err:
            error_count += 1
            staged.append(
                _err(
                    str(err),
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                )
            )
            continue
        if cand.gross_input is not None:
            gross_amount = cand.gross_input
        else:
            assert cand.net_input is not None  # noqa: S101
            if seed_tax is not None and (seed_tax.reverse_charge or seed_tax.vat_only):
                gross_amount = cand.net_input
            elif cand.explicit_vat_input is not None:
                gross_amount = quantize_money(cand.net_input + cand.explicit_vat_input)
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
                staged.append(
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

        if seed_tax is not None and seed_tax.vat_only:
            effective_account = INPUT_VAT_ACCOUNT

        # 7. Text safety & length (SAF-T XML 1.0 bounds)
        if len(clean_party) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            staged.append(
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
            try:
                # Pass raw_orgnr directly to validate_orgnr (accepts bare 9 digits,
                # spaces, and Norwegian NO...MVA spellings) instead of stripping all
                # non-digits, which would coerce foreign VAT IDs (e.g. "DE 910 000 004")
                # or junk strings into a Norwegian organisasjonsnummer.
                cleaned_orgnr = validate_orgnr(cand.raw_orgnr)
            except LedgerError:
                error_count += 1
                staged.append(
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

        expected_party_type = (
            PartyType.KUNDE
            if entry_type.books_as is CashFlowDirection.INN
            else PartyType.LEVERANDOR
        )
        matched_party_name = party_index.match_preview_name(
            expected_party_type, name=clean_party, orgnr=cleaned_orgnr
        )

        if cashflow.is_subledger_settlement(entry_type):
            will_have_party = matched_party_name is not None or bool(
                clean_party and create_missing_parties
            )
            if not will_have_party:
                if effective_account not in remaining_unallocated_subledger:
                    sub_acct = active_by_num.get(effective_account)
                    if sub_acct is None:
                        remaining_unallocated_subledger[effective_account] = ZERO
                    else:
                        remaining_unallocated_subledger[
                            effective_account
                        ] = await _unallocated_subledger_balance(
                            db,
                            company=company,
                            account_id=sub_acct.id,
                            account_number=effective_account,
                        )
                if remaining_unallocated_subledger[effective_account] < gross_amount:
                    sub_msg = (
                        "konto 1500 (Kundefordringer) krever at du velger kunde, eller "
                        "avstemmer banklinjen mot en åpen kundefaktura"
                        if effective_account == RECEIVABLES_ACCOUNT
                        else "konto 2400 (Leverandørgjeld) krever at du velger leverandør, eller "
                        "avstemmer banklinjen mot en åpen leverandørfaktura"
                    )
                    error_count += 1
                    staged.append(
                        _err(
                            sub_msg,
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
                remaining_unallocated_subledger[effective_account] -= gross_amount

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

        if matched_party_name is None and clean_party and create_missing_parties:
            party_index.record_planned(expected_party_type, name=clean_party, orgnr=cleaned_orgnr)

        if dry_run:
            if matched_party_name is not None:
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

            staged.append(
                CashFlowImportRowOutcome(
                    row_number=row_no,
                    occurred_on=occurred_on,
                    direction=resolved_direction,
                    type_code=entry_type.code,
                    type_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    description=voucher_desc,
                    party_name=matched_party_name or (clean_party or None),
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

        staged.append(
            _ValidatedImportRow(
                row_number=row_no,
                occurred_on=occurred_on,
                resolved_direction=resolved_direction,
                entry_type=entry_type,
                account_override=account_override,
                effective_account=effective_account,
                tax_code=tax_code,
                voucher_desc=voucher_desc,
                clean_party=clean_party,
                cleaned_orgnr=cleaned_orgnr,
                expected_party_type=expected_party_type,
                payment_method=payment_method,
                gross_amount=gross_amount,
                explicit_vat=explicit_vat,
                preview_net=preview_net,
                preview_vat=preview_vat,
                vat_free_amount=vat_free_amount,
                needs_bilag=needs_bilag,
                is_possible_dup=is_possible_dup,
                is_high_vat=is_high_vat,
                is_reverse_charge=is_reverse_charge,
                is_reverse_charge_deductible=is_reverse_charge_deductible,
            )
        )

    if dry_run:
        outcomes = [item for item in staged if isinstance(item, CashFlowImportRowOutcome)]
        return CashFlowImportResult(
            dry_run=True,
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

    # Canonical lock order: pre-lock and pre-open ONLY the distinct FinancialYear
    # rows needed by validated bookable rows, in ascending year order, strictly
    # BEFORE any per-row record_cash_flow acquires Journal(KASSE) FOR UPDATE.
    # If any staged row needs an unseeded on-demand account (which triggers
    # kontoplan.create_account -> FinancialYear FOR SHARE across all open years),
    # include every open FinancialYear in the same ascending pre-lock pass so no
    # later row can acquire an earlier FinancialYear lock after Journal FOR UPDATE.
    open_date_by_year: dict[int, date] = {}
    needs_account_seeding = False
    for staged_item in staged:
        if isinstance(staged_item, _ValidatedImportRow):
            prev_day = open_date_by_year.get(staged_item.occurred_on.year)
            if prev_day is None or staged_item.occurred_on < prev_day:
                open_date_by_year[staged_item.occurred_on.year] = staged_item.occurred_on
            if not needs_account_seeding and any(
                num is not None and active_by_num.get(num) is None
                for num in (
                    staged_item.entry_type.account_number,
                    staged_item.account_override,
                    staged_item.payment_method.account_number,
                )
            ):
                needs_account_seeding = True
    lock_years: set[int] = set(open_date_by_year)
    if needs_account_seeding:
        lock_years.update(
            await db.scalars(
                select(FinancialYear.year).where(
                    FinancialYear.company_id == company.id,
                    FinancialYear.closed_at.is_(None),
                )
            )
        )
    if lock_years:
        for fy_year in sorted(lock_years):
            locked = await db.scalar(
                select(FinancialYear.id)
                .where(
                    FinancialYear.company_id == company.id,
                    FinancialYear.year == fy_year,
                )
                .with_for_update(read=True)
            )
            if locked is not None or fy_year not in open_date_by_year:
                continue
            try:
                async with db.begin_nested():
                    await ledger_service.ensure_financial_year(
                        db, company, fy_year, on=open_date_by_year[fy_year]
                    )
            except LedgerError:
                pass

    outcomes = []
    for staged_item in staged:
        if isinstance(staged_item, CashFlowImportRowOutcome):
            outcomes.append(staged_item)
            continue

        row_item = staged_item
        live_party = party_index.match_live(
            row_item.expected_party_type,
            name=row_item.clean_party,
            orgnr=row_item.cleaned_orgnr,
        )

        # Book inside a per-row savepoint so one failing row never rolls back valid ones.
        created_party_in_sp: Party | None = None
        seeded_farm_account_in_sp: tuple[str, Account] | None = None
        try:
            async with db.begin_nested():
                # Ensure unseeded farm-addon secondary accounts (e.g. 4457 Kalk,
                # 3430 Arealtilskudd grovfôr) exist before record_cash_flow when
                # used via a general category such as annen_kostnad/annen_inntekt.
                override_no = row_item.account_override
                if (
                    override_no is not None
                    and override_no in LANDBRUK_ACCOUNTS_BY_NUMBER
                    and override_no in active_by_num
                    and active_by_num[override_no] is None
                ):
                    seeded_acct = await kontoplan.ensure_seeded_account(
                        db, company=company, number=override_no
                    )
                    seeded_farm_account_in_sp = (override_no, seeded_acct)

                party = live_party
                if party is None and row_item.clean_party and create_missing_parties:
                    party = await party_service.create_party(
                        db,
                        company=company,
                        party_type=row_item.expected_party_type,
                        name=row_item.clean_party,
                        orgnr=row_item.cleaned_orgnr,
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
                    type_code=row_item.entry_type.code,
                    occurred_on=row_item.occurred_on,
                    gross_amount=row_item.gross_amount,
                    description=row_item.voucher_desc,
                    tax_code=row_item.tax_code,
                    vat_amount=row_item.explicit_vat,
                    payment_method=row_item.payment_method,
                    party_pk=party.id if party is not None else None,
                    account_number=row_item.account_override,
                    created_by_user_id=created_by_user_id,
                )

            if seeded_farm_account_in_sp is not None:
                acct_no, acct_obj = seeded_farm_account_in_sp
                active_by_num[acct_no] = acct_obj
            if created_party_in_sp is not None:
                party_index.record_created(created_party_in_sp)

            valid_count += 1
            booked_count += 1
            if row_item.is_possible_dup:
                duplicate_warning_count += 1
            if row_item.is_high_vat:
                high_vat_warning_count += 1
            if row_item.needs_bilag:
                missing_bilag_count += 1
            if row_item.resolved_direction is CashFlowDirection.INN:
                total_in += row_item.gross_amount
                if row_item.payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card -= row_item.gross_amount
            else:
                total_out += row_item.gross_amount
                if row_item.payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card += row_item.gross_amount
            if row_item.is_reverse_charge_deductible:
                total_reverse_charge_vat += row_item.preview_vat
                reverse_charge_count += 1
            else:
                total_vat += row_item.preview_vat

            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_item.row_number,
                    occurred_on=row_item.occurred_on,
                    direction=row_item.resolved_direction,
                    type_code=row_item.entry_type.code,
                    type_label=row_item.entry_type.label,
                    account_number=row_item.effective_account,
                    tax_code=row_item.tax_code,
                    description=row_item.voucher_desc,
                    party_name=party.name if party is not None else (row_item.clean_party or None),
                    party_action=party_action,
                    payment_method=row_item.payment_method,
                    net_amount=row_item.preview_net,
                    vat_amount=row_item.preview_vat,
                    gross_amount=row_item.gross_amount,
                    requires_bilag=row_item.needs_bilag,
                    possible_duplicate=row_item.is_possible_dup,
                    status="booked",
                    message=f"bokført som bilag {tx.transaction_id}",
                    explicit_vat_amount=row_item.explicit_vat,
                    vat_free_amount=row_item.vat_free_amount,
                    high_vat_warning=row_item.is_high_vat,
                    reverse_charge=row_item.is_reverse_charge,
                    reverse_charge_deductible=row_item.is_reverse_charge_deductible,
                    voucher_id=tx.id,
                    voucher_no=tx.transaction_id,
                )
            )
        except (LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_item.row_number,
                    occurred_on=row_item.occurred_on,
                    direction=row_item.resolved_direction,
                    type_code=row_item.entry_type.code,
                    type_label=row_item.entry_type.label,
                    account_number=row_item.effective_account,
                    tax_code=row_item.tax_code,
                    description=row_item.voucher_desc,
                    party_name=row_item.clean_party or None,
                    party_action="error",
                    payment_method=row_item.payment_method,
                    net_amount=ZERO,
                    vat_amount=ZERO,
                    gross_amount=row_item.gross_amount,
                    requires_bilag=row_item.needs_bilag,
                    possible_duplicate=False,
                    status="error",
                    message=str(err),
                    explicit_vat_amount=row_item.explicit_vat,
                    vat_free_amount=ZERO,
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

    _headers, indexed_rows = await asyncio.to_thread(_extract_rows_with_numbers, raw_bytes)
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
