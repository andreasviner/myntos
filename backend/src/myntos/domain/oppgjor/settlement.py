"""Preview and booking of payment-service settlements.

Supports Vipps MobilePay, Stripe, Klarna, Zettle, SumUp, and Shopify Payments.

Converts a normalized :class:`~myntos.domain.oppgjor.parsers.ParsedSettlement`
(or reviewed settlement summary) into an immutable balanced double-entry voucher
in journal ``BILAG`` (voucher_type ``betalingsoppgjor``):

- **Debit** ``payout_account`` (``1920`` Bank or ``1580`` Fordringer på
  kortselskap og betalingsformidlere when ``use_clearing_account=True``):
  ``net_payout`` (flipped to **Credit** if refunds/fees exceed gross sales).
- **Debit** ``fee_account`` (``7770`` Bank- og kortgebyr, VAT code ``0`` because
  payment intermediation is exempt from VAT under merverdiavgiftsloven § 3-6):
  ``fees`` (flipped to **Credit** on a rare net fee rebate).
- **Credit** ``income_account`` (``3000``/``3010``/``3020``/``3100``) net of VAT
  carrying full SAF-T ``TaxInformation`` + **Credit** ``2700`` output VAT for
  ``gross_sales - refunds`` (both flipped to **Debit** when refunds exceed gross
  sales, keeping the MVA-melding and account ``2700`` aligned to the øre).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import exists, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.identity.models import User
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    NO_VAT_CODE,
    OPPGJOR_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    PAYMENT_CLEARING_ACCOUNT,
    PAYMENT_FEE_ACCOUNT,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
)
from myntos.domain.oppgjor.common import (
    ZERO,
    BookedOppgjorVoucher,
    PlannedVoucherLine,
    _reject_nul,
    check_computed_money,
    check_money,
    clean_source_document_id,
    default_income_account,
    load_accounts_by_number,
    load_tax_codes_by_code,
    lock_company_for_oppgjor,
    period_warnings,
    post_oppgjor_voucher,
    resolve_account_booking,
    resolve_account_preview,
    validate_sales_tax_code,
)
from myntos.domain.oppgjor.errors import DuplicateSettlementError, InvalidOppgjorError
from myntos.domain.oppgjor.parsers import ParsedSettlement, PaymentProvider

ALLOWED_PAYOUT_BASE_ACCOUNTS: frozenset[str] = frozenset(
    {BANK_ACCOUNT, PAYMENT_CLEARING_ACCOUNT, CASH_ACCOUNT}
)


@dataclass(frozen=True)
class SettlementInput:
    """Reviewed settlement totals ready to preview or post."""

    provider: PaymentProvider
    settlement_reference: str
    settlement_date: date
    gross_sales: Decimal
    refunds: Decimal = ZERO
    fees: Decimal = ZERO
    tax_code: str | None = None
    income_account: str | None = None
    payout_account: str = BANK_ACCOUNT
    fee_account: str = PAYMENT_FEE_ACCOUNT
    use_clearing_account: bool = False
    description: str | None = None


@dataclass(frozen=True)
class SettlementPreview:
    """Balanced double-entry preview of a payment-service settlement."""

    provider: PaymentProvider
    settlement_reference: str
    settlement_date: date
    description: str
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    net_sales_gross: Decimal
    net_sales_ex_vat: Decimal
    vat_amount: Decimal
    fees: Decimal
    net_payout: Decimal
    tax_code: str
    income_account: str
    payout_account: str
    fee_account: str
    total_debit: Decimal
    total_credit: Decimal
    lines: tuple[PlannedVoucherLine, ...]
    warnings: tuple[str, ...]
    will_create_accounts: tuple[str, ...]


def _coerce_input(
    source: ParsedSettlement | SettlementInput,
    *,
    tax_code: str | None,
    income_account: str | None,
    payout_account: str,
    fee_account: str,
    use_clearing_account: bool,
    description: str | None,
) -> tuple[SettlementInput, tuple[str, ...]]:
    if isinstance(source, ParsedSettlement):
        return (
            SettlementInput(
                provider=source.provider,
                settlement_reference=source.settlement_reference,
                settlement_date=source.settlement_date,
                gross_sales=source.gross_sales,
                refunds=source.refunds,
                fees=source.fees,
                tax_code=tax_code,
                income_account=income_account,
                payout_account=payout_account,
                fee_account=fee_account,
                use_clearing_account=use_clearing_account,
                description=description,
            ),
            source.warnings,
        )
    return (
        SettlementInput(
            provider=source.provider,
            settlement_reference=source.settlement_reference,
            settlement_date=source.settlement_date,
            gross_sales=source.gross_sales,
            refunds=source.refunds,
            fees=source.fees,
            tax_code=tax_code if tax_code is not None else source.tax_code,
            income_account=income_account if income_account is not None else source.income_account,
            payout_account=(
                payout_account if payout_account != BANK_ACCOUNT else source.payout_account
            ),
            fee_account=fee_account if fee_account != PAYMENT_FEE_ACCOUNT else source.fee_account,
            use_clearing_account=use_clearing_account or source.use_clearing_account,
            description=description if description is not None else source.description,
        ),
        (),
    )


def _settlement_description(data: SettlementInput, ref: str | None) -> str:
    if data.description and data.description.strip():
        return data.description.strip()[:255]
    label = data.provider.label
    if ref:
        return f"Betalingsoppgjør {label} {ref} ({data.settlement_date:%d.%m.%Y})"[:255]
    return f"Betalingsoppgjør {label} ({data.settlement_date:%d.%m.%Y})"[:255]


async def _plan_settlement(
    db: AsyncSession,
    company: Company,
    source: ParsedSettlement | SettlementInput,
    *,
    tax_code: str | None,
    income_account: str | None,
    payout_account: str,
    fee_account: str,
    use_clearing_account: bool,
    description: str | None,
    for_booking: bool,
) -> tuple[SettlementPreview, dict[str, Account], dict[str, TaxCode]]:
    data, parser_warnings = _coerce_input(
        source,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
    )

    gross_sales = check_money(data.gross_sales, label="bruttosalg", allow_zero=True)
    refunds = check_money(data.refunds, label="refusjoner", allow_zero=True)
    # Allow negative fees only if passed from a ParsedSettlement fee-rebate edge case.
    if not isinstance(data.fees, Decimal) or not data.fees.is_finite():
        raise InvalidOppgjorError("gebyrer må være et gyldig desimaltall")
    if abs(data.fees.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    fee_exp = data.fees.as_tuple().exponent
    if not isinstance(fee_exp, int) or fee_exp < -2:
        raise InvalidOppgjorError("gebyrer kan ikke ha brøkdeler av et øre")
    fees = data.fees.quantize(Decimal("0.01"))
    if isinstance(source, SettlementInput) and fees < ZERO:
        raise InvalidOppgjorError("gebyrer kan ikke være negative")

    net_sales_gross = check_computed_money(gross_sales - refunds)
    net_payout = check_computed_money(net_sales_gross - fees)

    if net_sales_gross == ZERO and fees == ZERO:
        raise InvalidOppgjorError(
            "oppgjøret går i null (salg, refusjoner og gebyrer utligner hverandre) og har "
            "ingenting å bokføre"
        )

    for raw_text in (
        data.tax_code,
        data.income_account,
        data.payout_account,
        data.fee_account,
        data.description,
    ):
        _reject_nul(raw_text)

    ref = clean_source_document_id(data.settlement_reference, label="oppgjørsreferanse")
    base_desc = _settlement_description(data, ref)

    registered = vatstatus.registered_on(company, data.settlement_date)
    effective_tax_code = (
        data.tax_code.strip()
        if data.tax_code is not None and data.tax_code.strip()
        else ("3" if registered else NO_VAT_CODE)
    )

    accounts = await load_accounts_by_number(db, company, populate_existing=for_booking)
    wanted_codes = {effective_tax_code, NO_VAT_CODE}
    tax_codes = await load_tax_codes_by_code(
        db, company, wanted_codes, populate_existing=for_booking
    )

    tax, rate = validate_sales_tax_code(
        company, effective_tax_code, data.settlement_date, tax_codes
    )

    warnings: list[str] = list(parser_warnings)
    if not for_booking:
        warnings.extend(await period_warnings(db, company, data.settlement_date))
    will_create: list[str] = []

    def note_create(number: str, created: bool) -> None:
        if created and number not in will_create:
            will_create.append(number)

    # Payout account: 1580 when use_clearing_account=True, else payout_account (default 1920).
    effective_payout_num = (
        PAYMENT_CLEARING_ACCOUNT
        if data.use_clearing_account
        else (data.payout_account or BANK_ACCOUNT).strip()
    )
    existing_payout = accounts.get(effective_payout_num)
    is_allowed_payout = effective_payout_num in ALLOWED_PAYOUT_BASE_ACCOUNTS or (
        existing_payout is not None and kontoplan.counts_as_bank(existing_payout)
    )
    if not is_allowed_payout:
        raise InvalidOppgjorError(
            f"utbetalingskonto {effective_payout_num} må være 1920 (Bank), 1580 "
            "(Fordringer betalingsformidler), 1900 eller en konto merket som bankkonto"
        )

    payout_expected_types = (
        frozenset({AccountType.EIENDEL, AccountType.GJELD})
        if existing_payout is not None and kontoplan.counts_as_bank(existing_payout)
        else frozenset({AccountType.EIENDEL})
    )
    if for_booking:
        payout_acc = await resolve_account_booking(
            db,
            company,
            accounts,
            effective_payout_num,
            expected_types=payout_expected_types,
            allow_locked=True,
            allow_known_seed=True,
            role_label="utbetalingskonto",
        )
        payout_desc = payout_acc.description
    else:
        effective_payout_num, payout_desc, created = resolve_account_preview(
            accounts,
            effective_payout_num,
            expected_types=payout_expected_types,
            allow_locked=True,
            allow_known_seed=True,
            role_label="utbetalingskonto",
        )
        note_create(effective_payout_num, created)

    # Income account.
    effective_income_num = (data.income_account or "").strip() or default_income_account(
        tax.code, accounts
    )
    if for_booking:
        income_acc = await resolve_account_booking(
            db,
            company,
            accounts,
            effective_income_num,
            expected_types=frozenset({AccountType.INNTEKT}),
            allow_locked=False,
            allow_known_seed=True,
            role_label="salgskonto",
        )
        income_desc = income_acc.description
    else:
        effective_income_num, income_desc, created = resolve_account_preview(
            accounts,
            effective_income_num,
            expected_types=frozenset({AccountType.INNTEKT}),
            allow_locked=False,
            allow_known_seed=True,
            role_label="salgskonto",
        )
        note_create(effective_income_num, created)

    # Fee account (default 7770, always VAT code 0).
    effective_fee_num = (data.fee_account or PAYMENT_FEE_ACCOUNT).strip()
    if for_booking:
        fee_acc = await resolve_account_booking(
            db,
            company,
            accounts,
            effective_fee_num,
            expected_types=frozenset({AccountType.KOSTNAD}),
            allow_locked=False,
            allow_known_seed=True,
            role_label="gebyrkonto",
        )
        fee_desc = fee_acc.description
    else:
        effective_fee_num, fee_desc, created = resolve_account_preview(
            accounts,
            effective_fee_num,
            expected_types=frozenset({AccountType.KOSTNAD}),
            allow_locked=False,
            allow_known_seed=True,
            role_label="gebyrkonto",
        )
        note_create(effective_fee_num, created)

    planned: list[PlannedVoucherLine] = []

    # Line 1: Net payout to bank (1920) or clearing (1580).
    if net_payout > ZERO:
        planned.append(
            PlannedVoucherLine(
                account_number=effective_payout_num,
                account_description=payout_desc,
                description=f"Utbetaling fra {data.provider.label}, {base_desc}"[:255],
                debit=net_payout,
                credit=ZERO,
            )
        )
    elif net_payout < ZERO:
        planned.append(
            PlannedVoucherLine(
                account_number=effective_payout_num,
                account_description=payout_desc,
                description=(f"Trekk fra {data.provider.label} (refusjoner/gebyr), {base_desc}")[
                    :255
                ],
                debit=ZERO,
                credit=-net_payout,
            )
        )

    # Line 2: Payment service fee (7770, VAT code 0: financial services exempt from VAT).
    if fees != ZERO:
        tax_zero = tax_codes.get(NO_VAT_CODE)
        if tax_zero is None:
            raise InvalidOppgjorError("selskapet mangler mva-kode 0 for gebyrlinjen")
        if fees > ZERO:
            planned.append(
                PlannedVoucherLine(
                    account_number=effective_fee_num,
                    account_description=fee_desc,
                    description=f"Transaksjonsgebyr {data.provider.label} (mva-fritt)"[:255],
                    debit=fees,
                    credit=ZERO,
                    tax_code=NO_VAT_CODE,
                    tax_rate=ZERO,
                    tax_base=fees,
                    debit_tax_amount=ZERO,
                    credit_tax_amount=ZERO,
                )
            )
        else:
            rebate = -fees
            planned.append(
                PlannedVoucherLine(
                    account_number=effective_fee_num,
                    account_description=fee_desc,
                    description=f"Gebyrrefusjon {data.provider.label} (mva-fritt)"[:255],
                    debit=ZERO,
                    credit=rebate,
                    tax_code=NO_VAT_CODE,
                    tax_rate=ZERO,
                    tax_base=rebate,
                    debit_tax_amount=ZERO,
                    credit_tax_amount=ZERO,
                )
            )

    # Lines 3 & 4: Net sales revenue + output VAT (2700). Flips to Debit when refunds > gross sales.
    net_sales_ex_vat = ZERO
    vat_amount = ZERO
    if net_sales_gross != ZERO:
        abs_gross = abs(net_sales_gross)
        abs_net, abs_vat = posting.split_gross(abs_gross, rate)
        if abs_net == ZERO:
            abs_net, abs_vat = abs_gross, ZERO

        is_positive_sale = net_sales_gross > ZERO
        net_sales_ex_vat = abs_net if is_positive_sale else -abs_net
        vat_amount = abs_vat if is_positive_sale else -abs_vat

        pct_text = f"{(rate * Decimal(100)).normalize():f}".replace(".", ",")
        sale_label = (
            f"Salg via {data.provider.label} (mva-kode {tax.code}, {pct_text} %)"
            if is_positive_sale
            else f"Netto refusjoner via {data.provider.label} (mva-kode {tax.code}, {pct_text} %)"
        )
        planned.append(
            PlannedVoucherLine(
                account_number=effective_income_num,
                account_description=income_desc,
                description=sale_label[:255],
                debit=ZERO if is_positive_sale else abs_net,
                credit=abs_net if is_positive_sale else ZERO,
                tax_code=tax.code,
                tax_rate=rate,
                tax_base=abs_net,
                debit_tax_amount=ZERO if is_positive_sale else abs_vat,
                credit_tax_amount=abs_vat if is_positive_sale else ZERO,
            )
        )
        if abs_vat > ZERO:
            if for_booking:
                vat_acc = await resolve_account_booking(
                    db,
                    company,
                    accounts,
                    OUTPUT_VAT_ACCOUNT,
                    expected_types=frozenset({AccountType.GJELD}),
                    allow_locked=True,
                    allow_known_seed=True,
                    role_label="mva-konto",
                )
                vat_desc = vat_acc.description
            else:
                _, vat_desc, created = resolve_account_preview(
                    accounts,
                    OUTPUT_VAT_ACCOUNT,
                    expected_types=frozenset({AccountType.GJELD}),
                    allow_locked=True,
                    allow_known_seed=True,
                    role_label="mva-konto",
                )
                note_create(OUTPUT_VAT_ACCOUNT, created)
            planned.append(
                PlannedVoucherLine(
                    account_number=OUTPUT_VAT_ACCOUNT,
                    account_description=vat_desc,
                    description=(
                        f"Utgående mva {pct_text} % (kode {tax.code}), {data.provider.label}"
                    )[:255],
                    debit=ZERO if is_positive_sale else abs_vat,
                    credit=abs_vat if is_positive_sale else ZERO,
                )
            )

    if len(planned) < 2:
        raise InvalidOppgjorError("oppgjøret må gi minst to konteringslinjer for å kunne bokføres")

    total_debit = check_computed_money(sum((ln.debit for ln in planned), start=ZERO))
    total_credit = check_computed_money(sum((ln.credit for ln in planned), start=ZERO))
    if total_debit != total_credit:
        raise InvalidOppgjorError(
            f"bilaget er ikke i balanse: debet {total_debit} mot kredit {total_credit}"
        )

    preview = SettlementPreview(
        provider=data.provider,
        settlement_reference=ref or "",
        settlement_date=data.settlement_date,
        description=base_desc,
        currency="NOK",
        gross_sales=gross_sales,
        refunds=refunds,
        net_sales_gross=net_sales_gross,
        net_sales_ex_vat=net_sales_ex_vat,
        vat_amount=vat_amount,
        fees=fees,
        net_payout=net_payout,
        tax_code=tax.code,
        income_account=effective_income_num,
        payout_account=effective_payout_num,
        fee_account=effective_fee_num,
        total_debit=total_debit,
        total_credit=total_credit,
        lines=tuple(planned),
        warnings=tuple(warnings),
        will_create_accounts=tuple(will_create),
    )
    return preview, accounts, tax_codes


async def preview_settlement(
    db: AsyncSession,
    company: Company,
    parsed: ParsedSettlement | SettlementInput,
    *,
    tax_code: str | None = None,
    income_account: str | None = None,
    payout_account: str = BANK_ACCOUNT,
    fee_account: str = PAYMENT_FEE_ACCOUNT,
    use_clearing_account: bool = False,
    description: str | None = None,
) -> SettlementPreview:
    """Preview balanced double-entry lines for a payment settlement without storing anything."""
    preview, _, _ = await _plan_settlement(
        db,
        company,
        parsed,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
        for_booking=False,
    )
    return preview


def _voucher_matches_provider(voucher: Transaction, provider: PaymentProvider) -> bool:
    """True when a posted settlement voucher belongs to ``provider``."""
    label_cf = provider.label.casefold()
    desc_cf = (voucher.description or "").casefold()
    # Match against the fixed line prefixes generated by _plan_settlement (before
    # any user-supplied base_desc/reference, so e.g. a Stripe reference containing
    # "VIPPS" can never falsely match Vipps), legacy "<label> ..." lines, or the
    # default voucher header "Betalingsoppgjør <label> ...".
    line_prefixes = (
        f"utbetaling fra {label_cf},",
        f"trekk fra {label_cf} ",
        f"transaksjonsgebyr {label_cf} ",
        f"gebyrrefusjon {label_cf} ",
        f"salg via {label_cf} ",
        f"netto refusjoner via {label_cf} ",
        f"{label_cf} ",
    )
    vat_suffix = f", {label_cf}"
    for line in voucher.lines:
        line_cf = (line.description or "").casefold()
        if (
            line_cf == label_cf
            or line_cf.startswith(line_prefixes)
            or (line_cf.startswith("utgående mva ") and line_cf.endswith(vat_suffix))
        ):
            return True
    header_prefix = f"betalingsoppgjør {label_cf}"
    if desc_cf == header_prefix:
        return True
    if desc_cf.startswith(header_prefix):
        next_ch = desc_cf[len(header_prefix)]
        return next_ch in {" ", ",", "-", "(", ":"}
    return False


async def _find_standing_duplicate_settlement(
    db: AsyncSession,
    *,
    company: Company,
    provider: PaymentProvider,
    reference: str,
    settlement_date: date | None = None,
    lock_journal: bool = True,
) -> Transaction | None:
    """Return an unreversed settlement voucher for ``(company, provider, reference)``."""
    if lock_journal:
        # Canonical lock order: Company -> FinancialYear -> BILAG journal.
        await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
        if settlement_date is not None:
            from myntos.domain.ledger import service as ledger_service

            await ledger_service.ensure_financial_year(
                db, company, settlement_date.year, on=settlement_date
            )
        await db.scalar(
            select(Journal.id)
            .where(Journal.company_id == company.id, Journal.journal_id == OPPGJOR_JOURNAL_ID)
            .with_for_update()
        )
    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    candidates = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.voucher_type == PAYMENT_SETTLEMENT_VOUCHER_TYPE,
                func.lower(func.trim(Transaction.source_document_id)) == reference.lower(),
                not_(
                    exists(
                        select(rev.id)
                        .join(rev_journal, rev_journal.id == rev.journal_id)
                        .where(
                            rev_journal.company_id == company.id,
                            rev.reverses_transaction_pk == Transaction.id,
                            rev.posted_at.is_not(None),
                        )
                    )
                ),
            )
            .options(selectinload(Transaction.lines))
            .order_by(Transaction.id.desc())
            .execution_options(populate_existing=True)
        )
    )
    for voucher in candidates:
        if _voucher_matches_provider(voucher, provider):
            return voucher
    return None


async def book_settlement(
    db: AsyncSession,
    company: Company,
    user: User,
    parsed: ParsedSettlement | SettlementInput,
    *,
    tax_code: str | None = None,
    income_account: str | None = None,
    payout_account: str = BANK_ACCOUNT,
    fee_account: str = PAYMENT_FEE_ACCOUNT,
    use_clearing_account: bool = False,
    description: str | None = None,
    agent_key_id: int | None = None,
) -> BookedOppgjorVoucher:
    """Post an immutable balanced payment settlement voucher in journal ``BILAG``."""
    data, _ = _coerce_input(
        parsed,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
    )
    # Validate inputs read-only before acquiring locks or seeding accounts,
    # then always lock Company -> FinancialYear -> Journal(BILAG) (even when
    # settlement_reference is empty) before duplicate checks and posting.
    await _plan_settlement(
        db,
        company,
        parsed,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
        for_booking=False,
    )
    await lock_company_for_oppgjor(db, company, data.settlement_date)
    ref = clean_source_document_id(data.settlement_reference, label="oppgjørsreferanse")
    if ref:
        existing = await _find_standing_duplicate_settlement(
            db,
            company=company,
            provider=data.provider,
            reference=ref,
            settlement_date=data.settlement_date,
            lock_journal=False,
        )
        if existing is not None:
            raise DuplicateSettlementError(
                f"Oppgjøret {ref} fra {data.provider.label} er allerede bokført "
                f"(bilag {existing.transaction_id}). Reverser det eksisterende bilaget først "
                "dersom du vil bokføre oppgjøret på nytt."
            )
    preview, accounts, tax_codes = await _plan_settlement(
        db,
        company,
        parsed,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
        for_booking=True,
    )
    return await post_oppgjor_voucher(
        db,
        company=company,
        user_id=user.id,
        agent_key_id=agent_key_id,
        settlement_date=preview.settlement_date,
        description=preview.description,
        voucher_type=PAYMENT_SETTLEMENT_VOUCHER_TYPE,
        source_document_id=preview.settlement_reference or None,
        planned_lines=preview.lines,
        accounts=accounts,
        tax_codes=tax_codes,
    )
