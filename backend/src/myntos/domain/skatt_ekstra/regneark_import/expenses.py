"""Expenses and unpaid supplier bills CSV / Excel (``.xlsx``) importer."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.errors import ExchangeRateUnavailableError, FakturaError
from myntos.domain.faktura.models import DEFAULT_PAYMENT_TERM_DAYS, SUPPORTED_CURRENCIES
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowType
from myntos.domain.ledger.chart import NO_VAT_CODE, TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import InvalidOrgnrError, LedgerError
from myntos.domain.ledger.models import Account, Company, Party, PartyType
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.skatt_ekstra._common import PostIoCompanyVerifier, parse_tabular_rows
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering import _clean_orgnr_input
from myntos.domain.skatt_ekstra.regneark_import._expense_helpers import (
    ExpenseImportOutcome as ExpenseImportOutcome,
)
from myntos.domain.skatt_ekstra.regneark_import._expense_helpers import (
    ExpenseSpreadsheetImportResult as ExpenseSpreadsheetImportResult,
)
from myntos.domain.skatt_ekstra.regneark_import._expense_helpers import (
    _expense_error_outcome,
    _resolve_expense_vat_split,
)
from myntos.domain.skatt_ekstra.regneark_import._expense_prefetch import (
    prefetch_fx_and_prelock_expense_targets,
)
from myntos.domain.skatt_ekstra.regneark_import.common import (
    _check_date_postable_readonly,
    _fold_text,
    _name_key,
    _normalize_row,
    _parse_checked_decimal,
    _parse_payment_method,
    _pick,
    _validate_raw_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _EXPENSE_HEADERS,
    _SAFT_LONG_TEXT_MAX,
    _SAFT_SOURCE_DOC_MAX,
    MAX_SPREADSHEET_ROWS,
)
from myntos.domain.skatt_ekstra.regneark_import.expense_rules import (
    _available_expense_types,
    _map_explicit_input_vat_code,
    _normalize_input_vat_code,
    _parse_expense_status,
    _resolve_expense_category,
)
from myntos.saft.formats.common import parse_date


async def import_expenses_spreadsheet(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_status: Literal["betalt", "ubetalt"] = "betalt",
    default_category: str | None = None,
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> ExpenseSpreadsheetImportResult:
    """Import plain-language expenses (paid) and supplier bills (unpaid on 2400) from CSV/Excel."""
    if default_status not in ("betalt", "ubetalt"):
        raise InvalidMigrationDataError("default_status må være 'betalt' eller 'ubetalt'")
    _validate_raw_spreadsheet(raw_bytes)

    available = _available_expense_types(company)
    by_code = {t.code: t for t in available}
    by_label_folded = {_fold_text(t.label): t for t in available}
    by_account: dict[str, CashFlowType] = {}
    for entry in available:
        by_account.setdefault(entry.account_number, entry)

    chosen_default_code = (default_category or "annen_kostnad").strip()
    if chosen_default_code not in by_code:
        if chosen_default_code in CASH_FLOW_TYPES:
            raise InvalidMigrationDataError(
                f"kategorien {chosen_default_code!r} kan ikke brukes som utgiftskategori"
            )
        raise InvalidMigrationDataError(f"ukjent standardkategori: {chosen_default_code!r}")
    fallback_type = by_code[chosen_default_code]

    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("utgifter", "kostnader", "expenses", "leverandor", "bills"),
        expected_headers=_EXPENSE_HEADERS,
        max_rows=MAX_SPREADSHEET_ROWS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")
    if len(rows) > MAX_SPREADSHEET_ROWS:
        raise InvalidMigrationDataError(
            f"Filen har {len(rows)} rader, som overstiger grensen på "
            f"{MAX_SPREADSHEET_ROWS} rader per import"
        )

    company_accounts = {
        a.account_number: a
        for a in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    existing_suppliers = list(
        await db.scalars(
            select(Party).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
            )
        )
    )
    supp_by_orgnr: dict[str, Party] = {p.orgnr: p for p in existing_suppliers if p.orgnr}
    supp_by_name: dict[str, Party] = {_name_key(p.name): p for p in existing_suppliers}

    # Pre-fetch FX rates outside DB tx and pre-lock matched supplier Party rows
    # + FinancialYear rows in canonical order before the per-row savepoint loop.
    prefetched_fx_by_key: dict[tuple[str, date], tuple[Decimal, date]] = {}
    prefetched_fx_err_by_key: dict[tuple[str, date], str] = {}
    if not dry_run:
        (
            prefetched_fx_by_key,
            prefetched_fx_err_by_key,
        ) = await prefetch_fx_and_prelock_expense_targets(
            db,
            company=company,
            rows=rows,
            default_status=default_status,
            existing_suppliers=existing_suppliers,
            supp_by_orgnr=supp_by_orgnr,
            supp_by_name=supp_by_name,
            company_accounts=company_accounts,
            post_io_verify=post_io_verify,
        )

    outcomes: list[ExpenseImportOutcome] = []
    valid_count = 0
    booked_paid_count = 0
    registered_unpaid_count = 0
    error_count = 0
    grand_net = ZERO
    grand_vat = ZERO
    grand_gross = ZERO
    valid_currencies: set[str] = set()
    grand_net_nok = ZERO
    grand_vat_nok = ZERO
    grand_gross_nok = ZERO
    all_have_nok = True

    for idx, raw_row in enumerate(rows, start=1):
        row = _normalize_row(raw_row)
        raw_date = _pick(
            row,
            "dato",
            "fakturadato",
            "bilagsdato",
            "utgiftsdato",
            "kjopsdato",
            "date",
            "expense_date",
            "invoice_date",
            "bill_date",
            "transaksjonsdato",
        )
        raw_due = _pick(row, "forfallsdato", "forfall", "due_date")
        inv_no = _pick(
            row,
            "fakturanr",
            "fakturanummer",
            "faktura_nr",
            "bilagsnr",
            "bilagsnummer",
            "kvitteringsnr",
            "invoice_no",
            "invoice_number",
            "bill_no",
            "ref",
            "referanse",
            "reference",
        )
        supplier_name = _pick(
            row,
            "leverandor",
            "leverandornavn",
            "supplier",
            "supplier_name",
            "vendor",
            "vendor_name",
            "motpart",
            "butikk",
            "merchant",
            "selger",
            "navn",
        )
        raw_orgnr = _pick(
            row,
            "orgnr",
            "org_nr",
            "organisasjonsnummer",
            "organisasjonsnr",
            "leverandor_orgnr",
            "supplier_orgnr",
        )
        description = _pick(
            row,
            "beskrivelse",
            "tekst",
            "formal",
            "description",
            "memo",
            "notat",
            "vare",
            "tjeneste",
            "item",
        )
        raw_cat = _pick(
            row,
            "kategori",
            "type",
            "utgiftstype",
            "kostnadstype",
            "category",
            "expense_type",
            "konto",
            "kontonr",
            "account",
            "account_number",
        )
        raw_gross = _pick(
            row,
            "belop",
            "belop_inkl_mva",
            "inkl_mva",
            "brutto",
            "bruttobelop",
            "sum",
            "total",
            "totalbelop",
            "amount",
            "gross_amount",
            "gross",
        )
        raw_net = _pick(
            row, "netto", "nettobelop", "belop_eks_mva", "eks_mva", "net_amount", "net", "grunnlag"
        )
        raw_vat_amt = _pick(row, "mva_belop", "mvabelop", "vat_amount", "tax_amount")
        raw_vat = _pick(
            row,
            "mva",
            "mva_kode",
            "mvakode",
            "mva_sats",
            "mvasats",
            "vat",
            "vat_code",
            "vat_rate",
            "tax_code",
            "tax_rate",
        )
        raw_status = _pick(row, "status", "betalt", "paid", "betalingsstatus")
        raw_method = _pick(row, "betalt_via", "betalingsmate", "betalingsmetode", "payment_method")
        currency = (_pick(row, "valuta", "currency", "currency_code") or "NOK").strip().upper()

        def _make_error(
            msg: str,
            *,
            row_idx: int = idx,
            inv: str = inv_no,
            supp: str = supplier_name,
            desc_text: str = description,
            curr: str = currency,
            exp_date: date | None = None,
            d_date: date | None = None,
            cat: CashFlowType = fallback_type,
            acct: str | None = None,
            t_code: str = NO_VAT_CODE,
            mode_val: Literal["betalt", "ubetalt"] = default_status,
        ) -> ExpenseImportOutcome:
            return _expense_error_outcome(
                row_number=row_idx,
                invoice_number=inv,
                supplier_name=supp,
                description=desc_text,
                currency=curr,
                message=msg,
                expense_date=exp_date,
                due_date=d_date,
                category=cat,
                account_number=acct,
                tax_code=t_code,
                payment_mode=mode_val,
            )

        expense_date = parse_date(raw_date) if raw_date else None
        if expense_date is None:
            error_count += 1
            outcomes.append(
                _make_error(f"ugyldig dato: {raw_date!r}" if raw_date else "dato mangler")
            )
            continue

        payment_mode = _parse_expense_status(raw_status, default_status)
        if payment_mode is None:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"ugyldig status: {raw_status!r} (bruk betalt eller ubetalt)",
                    exp_date=expense_date,
                )
            )
            continue

        due_date: date | None = None
        if raw_due:
            due_date = parse_date(raw_due)
            if due_date is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig forfallsdato: {raw_due!r}",
                        exp_date=expense_date,
                        mode_val=payment_mode,
                    )
                )
                continue
        elif payment_mode == "ubetalt":
            due_date = expense_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)

        if payment_mode == "ubetalt" and due_date is not None and due_date < expense_date:
            error_count += 1
            outcomes.append(
                _make_error(
                    "forfallsdato kan ikke være før fakturadato",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue

        if currency not in SUPPORTED_CURRENCIES:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"valutaen {currency!r} støttes ikke",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue
        if payment_mode == "betalt" and currency != "NOK":
            error_count += 1
            outcomes.append(
                _make_error(
                    "betalte utgifter må oppgis i NOK "
                    "(eller registreres som ubetalt leverandørfaktura)",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue

        entry_type, account_override, cat_err = _resolve_expense_category(
            raw_cat,
            available=available,
            by_code=by_code,
            by_label_folded=by_label_folded,
            by_account=by_account,
            company_accounts=company_accounts,
            fallback=fallback_type,
        )
        if cat_err is not None:
            error_count += 1
            outcomes.append(
                _make_error(
                    cat_err,
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    mode_val=payment_mode,
                )
            )
            continue
        effective_account = account_override or entry_type.account_number

        cleaned_orgnr: str | None = None
        if raw_orgnr:
            digits = _clean_orgnr_input(raw_orgnr)
            if digits is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig organisasjonsnummer: {raw_orgnr!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            try:
                cleaned_orgnr = validate_orgnr(digits)
            except InvalidOrgnrError as err:
                error_count += 1
                outcomes.append(
                    _make_error(
                        str(err),
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue

        # Parse amounts (gross, or net + optional vat_amount / vat rate)
        gross_amount: Decimal | None = None
        net_input: Decimal | None = None
        vat_input: Decimal | None = None

        if raw_gross:
            gross_amount = _parse_checked_decimal(
                raw_gross, max_decimals=2, max_value=_MAX_MONEY_AMOUNT
            )
            if gross_amount is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig beløp: {raw_gross!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            gross_amount = quantize_money(gross_amount)
        elif raw_net:
            net_input = _parse_checked_decimal(raw_net, max_decimals=2, max_value=_MAX_MONEY_AMOUNT)
            if net_input is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig nettobeløp: {raw_net!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            net_input = quantize_money(net_input)
        else:
            error_count += 1
            outcomes.append(
                _make_error(
                    "beløp mangler",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    mode_val=payment_mode,
                )
            )
            continue

        if raw_vat_amt:
            vat_input = _parse_checked_decimal(
                raw_vat_amt, max_decimals=2, allow_zero=True, max_value=_MAX_MONEY_AMOUNT
            )
            if vat_input is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig mva-beløp: {raw_vat_amt!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            vat_input = quantize_money(vat_input)

        is_vat_only_hint = raw_vat.strip() in {"14", "15"}
        if (
            vat_input is not None
            and vat_input > ZERO
            and gross_amount is not None
            and (vat_input > gross_amount if is_vat_only_hint else vat_input >= gross_amount)
        ):
            error_count += 1
            outcomes.append(
                _make_error(
                    f"mva-beløpet ({vat_input:.2f}) må være lavere enn totalbeløpet "
                    f"({gross_amount:.2f})",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    mode_val=payment_mode,
                )
            )
            continue

        inferred_ratio: Decimal | None = None
        if vat_input is not None:
            if vat_input == ZERO:
                inferred_ratio = ZERO
            elif net_input is not None and net_input > ZERO:
                inferred_ratio = vat_input / net_input
            elif gross_amount is not None and gross_amount > vat_input:
                inferred_ratio = vat_input / (gross_amount - vat_input)

        tax_code, vat_err = _normalize_input_vat_code(
            raw_vat,
            company=company,
            expense_date=expense_date,
            entry_type=entry_type,
            inferred_from_amounts=inferred_ratio,
        )
        if vat_err is not None or tax_code is None:
            error_count += 1
            outcomes.append(
                _make_error(
                    vat_err or "ugyldig mva-kode",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    mode_val=payment_mode,
                )
            )
            continue

        # Derive gross_amount when only net was provided.
        seed_tax = TAX_CODES_BY_CODE.get(tax_code)
        tax_rate = seed_tax.rate if seed_tax is not None else ZERO
        if gross_amount is None and net_input is not None:
            if seed_tax is not None and (seed_tax.reverse_charge or seed_tax.vat_only):
                # Reverse-charge (86/87) and VAT-only (14/15) entries carry the
                # invoice/tax base directly; never add vat_input on top of net_input.
                gross_amount = net_input
            elif vat_input is not None:
                gross_amount = quantize_money(net_input + vat_input)
            elif tax_code == NO_VAT_CODE and raw_vat.strip():
                # Unregistered company wrote netto + explicit supplier VAT code/rate
                # (e.g. "25%" or SAF-T code "1"): include the non-deductible VAT paid
                # to the supplier so total cost matches actual bank outflow.
                nominal_code = _map_explicit_input_vat_code(raw_vat)
                nominal_tax = TAX_CODES_BY_CODE.get(nominal_code) if nominal_code else None
                if (
                    nominal_tax is not None
                    and nominal_tax.rate > ZERO
                    and not nominal_tax.reverse_charge
                    and not nominal_tax.vat_only
                ):
                    gross_amount = quantize_money(
                        net_input + posting.compute_tax(net_input, nominal_tax.rate)
                    )
                else:
                    gross_amount = net_input
            else:
                gross_amount = quantize_money(net_input + posting.compute_tax(net_input, tax_rate))

        assert gross_amount is not None  # noqa: S101 - checked above
        if gross_amount > _MAX_MONEY_AMOUNT:
            error_count += 1
            outcomes.append(
                _make_error(
                    "beløpet er for stort",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        vat_split, split_err = _resolve_expense_vat_split(
            gross_amount=gross_amount,
            vat_input=vat_input,
            tax_code=tax_code,
            tax_rate=tax_rate,
            seed_tax=seed_tax,
            payment_mode=payment_mode,
        )
        if split_err is not None or vat_split is None:
            error_count += 1
            outcomes.append(
                _make_error(
                    split_err or "ugyldig mva-beløp",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        preview_net = vat_split.preview_net
        preview_vat = vat_split.preview_vat
        explicit_vat_override = vat_split.explicit_vat_override
        unpaid_split_lines = vat_split.unpaid_split_lines

        # Match supplier party
        matched_supplier: Party | None = None
        if cleaned_orgnr is not None:
            matched_supplier = supp_by_orgnr.get(cleaned_orgnr)
        if matched_supplier is None and supplier_name:
            matched_supplier = supp_by_name.get(_name_key(supplier_name))

        if payment_mode == "ubetalt":
            if not supplier_name:
                error_count += 1
                outcomes.append(
                    _make_error(
                        "leverandørnavn mangler (påkrevd for ubetalt leverandørfaktura)",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue
            if matched_supplier is None and not create_missing_parties:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"leverandøren «{supplier_name}» finnes ikke i kontaktregisteret",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue

        # Validate period & tax rate in dry_run too so users never get surprised at import time.
        period_err = await _check_date_postable_readonly(db, company, expense_date)
        if period_err is not None:
            error_count += 1
            outcomes.append(
                _make_error(
                    period_err,
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue

        resolved_inv_no = inv_no or (
            f"IMP-{expense_date:%Y%m%d}-{idx}" if payment_mode == "ubetalt" else None
        )
        if resolved_inv_no is not None and len(resolved_inv_no) > _SAFT_SOURCE_DOC_MAX:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"fakturanummeret er lengre enn {_SAFT_SOURCE_DOC_MAX} tegn "
                    "(maksgrense for SourceDocumentID i SAF-T Financial)",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        if len(supplier_name) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"leverandørnavnet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        row_desc = description or (
            f"{supplier_name}, {entry_type.label}" if supplier_name else entry_type.label
        )
        if (
            supplier_name
            and supplier_name.lower() not in row_desc.lower()
            and payment_mode == "betalt"
        ):
            voucher_desc = f"{supplier_name}: {row_desc}"[:255]
        else:
            voucher_desc = row_desc[:255]

        if dry_run:
            # Verify the resolved account is not deactivated and tax_code has a rate on date.
            acct_obj = company_accounts.get(effective_account)
            if acct_obj is not None and not acct_obj.is_active:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"konto {effective_account} er deaktivert i kontoplanen",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue
            try:
                db_tax = await ledger_service._resolve_tax_code(db, company, tax_code)
                posting.rate_on(db_tax, expense_date)
            except (LedgerError, posting.PostingError) as err:
                error_count += 1
                outcomes.append(
                    _make_error(
                        str(err),
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue

            if matched_supplier is not None:
                party_action = "existing"
            elif supplier_name and create_missing_parties:
                party_action = "will_create"
            else:
                party_action = "none"

            valid_count += 1
            valid_currencies.add(currency)
            grand_net += preview_net
            grand_vat += preview_vat
            grand_gross += gross_amount
            if currency == "NOK":
                grand_net_nok += preview_net
                grand_vat_nok += preview_vat
                grand_gross_nok += gross_amount
            else:
                all_have_nok = False
            outcomes.append(
                ExpenseImportOutcome(
                    row_number=idx,
                    expense_date=expense_date,
                    due_date=due_date,
                    invoice_number=resolved_inv_no,
                    supplier_name=matched_supplier.name if matched_supplier else supplier_name,
                    party_action=party_action,
                    description=row_desc[:255],
                    category_code=entry_type.code,
                    category_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    currency=currency,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    payment_mode=payment_mode,
                    status="preview",
                    message=(
                        "klar for bokføring (betalt)"
                        if payment_mode == "betalt"
                        else "klar for leverandørfaktura (2400)"
                    ),
                )
            )
            continue

        # Book inside a per-row savepoint.
        created_supplier_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                supplier = matched_supplier
                if supplier is None and supplier_name and create_missing_parties:
                    supplier = await party_service.create_party(
                        db,
                        company=company,
                        party_type=PartyType.LEVERANDOR,
                        name=supplier_name,
                        orgnr=cleaned_orgnr,
                    )
                    created_supplier_in_sp = supplier
                    party_action = "created"
                elif supplier is not None:
                    party_action = "existing"
                else:
                    party_action = "none"

                if payment_mode == "betalt":
                    tx = await ledger_service.record_cash_flow(
                        db,
                        company=company,
                        type_code=entry_type.code,
                        occurred_on=expense_date,
                        gross_amount=gross_amount,
                        description=voucher_desc,
                        tax_code=tax_code,
                        vat_amount=explicit_vat_override,
                        payment_method=_parse_payment_method(raw_method),
                        party_pk=supplier.id if supplier is not None else None,
                        created_by_user_id=created_by_user_id,
                        account_number=account_override,
                    )
                    voucher_id = tx.id
                    voucher_no = tx.transaction_id
                    sup_inv_id: int | None = None
                    outcome_status = "booked_paid"
                    outcome_msg = f"bokført som betalt (bilag {voucher_no})"
                    row_fx_rate: Decimal | None = Decimal("1") if currency == "NOK" else None
                else:
                    assert supplier is not None  # noqa: S101 - enforced above
                    assert due_date is not None  # noqa: S101 - defaulted above
                    assert resolved_inv_no is not None  # noqa: S101 - defaulted above
                    fx_rate: Decimal | None = None
                    fx_rate_date: date | None = None
                    if currency != "NOK":
                        fx_err_msg = prefetched_fx_err_by_key.get((currency, expense_date))
                        if fx_err_msg is not None:
                            raise ExchangeRateUnavailableError(fx_err_msg)
                        cached_fx = prefetched_fx_by_key.get((currency, expense_date))
                        if cached_fx is not None:
                            fx_rate, fx_rate_date = cached_fx
                    sup_lines = (
                        [
                            SupplierInvoiceLineInput(
                                type_code=entry_type.code,
                                gross_amount=part_gross,
                                tax_code=part_code,
                                account_number=account_override,
                                description=f"{row_desc[:240]}{part_suffix}"[:255],
                            )
                            for part_gross, part_code, part_suffix in unpaid_split_lines
                        ]
                        if unpaid_split_lines is not None
                        else [
                            SupplierInvoiceLineInput(
                                type_code=entry_type.code,
                                gross_amount=gross_amount,
                                tax_code=tax_code,
                                account_number=account_override,
                                description=row_desc[:255],
                            )
                        ]
                    )
                    sup_inv = await leverandor_service.register_supplier_invoice(
                        db,
                        company=company,
                        party_id=supplier.id,
                        invoice_number=resolved_inv_no,
                        invoice_date=expense_date,
                        due_date=due_date,
                        lines=sup_lines,
                        description=voucher_desc,
                        currency=currency,
                        exchange_rate=fx_rate,
                        exchange_rate_date=fx_rate_date,
                        created_by_user_id=created_by_user_id,
                    )
                    voucher_id = sup_inv.transaction_pk
                    voucher_no = sup_inv.transaction.transaction_id
                    sup_inv_id = sup_inv.id
                    outcome_status = "registered_unpaid"
                    outcome_msg = f"registrert ubetalt på 2400 (bilag {voucher_no})"
                    row_fx_rate = Decimal("1") if currency == "NOK" else fx_rate

            if created_supplier_in_sp is not None:
                if created_supplier_in_sp.orgnr:
                    supp_by_orgnr[created_supplier_in_sp.orgnr] = created_supplier_in_sp
                supp_by_name[_name_key(created_supplier_in_sp.name)] = created_supplier_in_sp

            valid_count += 1
            if payment_mode == "betalt":
                booked_paid_count += 1
            else:
                registered_unpaid_count += 1
            valid_currencies.add(currency)
            grand_net += preview_net
            grand_vat += preview_vat
            grand_gross += gross_amount
            if row_fx_rate is not None:
                grand_net_nok += quantize_money(preview_net * row_fx_rate)
                grand_vat_nok += quantize_money(preview_vat * row_fx_rate)
                grand_gross_nok += quantize_money(gross_amount * row_fx_rate)
            else:
                all_have_nok = False

            outcomes.append(
                ExpenseImportOutcome(
                    row_number=idx,
                    expense_date=expense_date,
                    due_date=due_date,
                    invoice_number=resolved_inv_no,
                    supplier_name=supplier.name if supplier is not None else supplier_name,
                    party_action=party_action,
                    description=row_desc[:255],
                    category_code=entry_type.code,
                    category_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    currency=currency,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    payment_mode=payment_mode,
                    status=outcome_status,
                    message=outcome_msg,
                    voucher_id=voucher_id,
                    voucher_no=voucher_no,
                    supplier_invoice_id=sup_inv_id,
                )
            )
        except (LeverandorError, FakturaError, LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                _make_error(
                    str(err),
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )

    # Never sum raw amounts across incompatible currencies (e.g. NOK + EUR).
    if len(valid_currencies) <= 1:
        res_net, res_vat, res_gross = grand_net, grand_vat, grand_gross
    elif all_have_nok:
        res_net, res_vat, res_gross = grand_net_nok, grand_vat_nok, grand_gross_nok
    else:
        res_net, res_vat, res_gross = ZERO, ZERO, ZERO

    return ExpenseSpreadsheetImportResult(
        dry_run=dry_run,
        default_status=default_status,
        total_rows=len(rows),
        valid_count=valid_count,
        booked_paid_count=booked_paid_count,
        registered_unpaid_count=registered_unpaid_count,
        error_count=error_count,
        total_net=res_net,
        total_vat=res_vat,
        total_gross=res_gross,
        rows=tuple(outcomes),
    )
