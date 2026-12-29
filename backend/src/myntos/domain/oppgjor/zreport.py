"""Daily cash settlement (dagsoppgjør / Z-report) preview and booking.

A Norwegian cash register (kassasystemforskriften / bokføringsforskriften § 5-3)
closes each trading day with a numbered Z-report breaking gross sales down by
VAT rate and matching them against the day's payment methods (cash, card,
Vipps, gift cards). This module converts a Z-report into a balanced, immutable
double-entry voucher in journal ``BILAG`` (voucher_type ``dagsoppgjor``):

- **Debit** payment accounts:
  - ``kontant`` -> ``1900`` Kontanter
  - ``bankkort`` -> ``1580`` Fordringer på kortselskap (or ``1920`` Bank)
  - ``vipps`` -> ``1580`` Fordringer på kortselskap (or ``1920`` Bank)
  - ``gavekort`` -> ``2900`` Forskudd fra kunder (redeemed gift cards)
- **Credit** sales revenue accounts (net of VAT, carrying full SAF-T
  ``TaxInformation`` so the MVA-melding picks up every øre) + **Credit** ``2700``
  Utgående merverdiavgift per taxed rate.
- **Cash variance (kassedifferanse)**: when ``total_payments != total_sales`` and
  ``allow_variance`` is enabled within tolerance (or with an explicit written
  ``variance_reason``), a shortage debits ``7790`` (VAT code ``0``) and an
  overage credits ``3900`` (VAT code ``0``). Otherwise raises
  :class:`UnbalancedZReportError`.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import exists, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.identity.models import User
from myntos.domain.ledger import posting
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CASH_VARIANCE_EXPENSE_ACCOUNT,
    CASH_VARIANCE_INCOME_ACCOUNT,
    GIFT_CARD_LIABILITY_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    PAYMENT_CLEARING_ACCOUNT,
    Z_REPORT_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import Account, AccountType, Company, Journal, TaxCode, Transaction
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
from myntos.domain.oppgjor.errors import (
    DuplicateSettlementError,
    InvalidOppgjorError,
    UnbalancedZReportError,
)

#: Default maximum automatic kassedifferanse allowed without an explicit written reason.
DEFAULT_VARIANCE_TOLERANCE = Decimal("100.00")

#: Maximum lines in a single Z-report submission.
MAX_ZREPORT_LINES = 25

#: Accounts permitted on the payment side of a Z-report.
ALLOWED_ZREPORT_PAYMENT_ACCOUNTS: frozenset[str] = frozenset(
    {
        PAYMENT_CLEARING_ACCOUNT,
        CASH_ACCOUNT,
        BANK_ACCOUNT,
        GIFT_CARD_LIABILITY_ACCOUNT,
    }
)


class ZReportPaymentMethod(enum.StrEnum):
    """Payment channel recorded on a cash-register Z-report."""

    KONTANT = "kontant"
    BANKKORT = "bankkort"
    VIPPS = "vipps"
    GAVEKORT = "gavekort"
    ANNET = "annet"

    @property
    def default_account(self) -> str:
        if self is ZReportPaymentMethod.KONTANT:
            return CASH_ACCOUNT
        if self is ZReportPaymentMethod.GAVEKORT:
            return GIFT_CARD_LIABILITY_ACCOUNT
        return PAYMENT_CLEARING_ACCOUNT

    @property
    def label(self) -> str:
        return {
            ZReportPaymentMethod.KONTANT: "Kontant",
            ZReportPaymentMethod.BANKKORT: "Bankkort",
            ZReportPaymentMethod.VIPPS: "Vipps",
            ZReportPaymentMethod.GAVEKORT: "Gavekort (innløst)",
            ZReportPaymentMethod.ANNET: "Annen betaling",
        }[self]


@dataclass(frozen=True)
class ZReportSaleLine:
    """Gross sales bucket for one VAT code on the Z-report."""

    tax_code: str
    gross_amount: Decimal
    income_account: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class ZReportPaymentLine:
    """Settled total for one payment method on the Z-report."""

    method: ZReportPaymentMethod
    amount: Decimal
    account_number: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class ZReportPayload:
    """Input describing one daily cash settlement (dagsoppgjør / Z-rapport)."""

    settlement_date: date
    sales_lines: Sequence[ZReportSaleLine]
    payment_lines: Sequence[ZReportPaymentLine]
    z_number: str | None = None
    description: str = ""
    allow_variance: bool = True
    variance_tolerance: Decimal = DEFAULT_VARIANCE_TOLERANCE
    variance_reason: str | None = None
    allow_duplicate: bool = False


@dataclass(frozen=True)
class ZReportPreview:
    """Balanced double-entry preview of a Z-report, storing nothing in the database."""

    settlement_date: date
    z_number: str | None
    description: str
    total_sales_gross: Decimal
    total_sales_net: Decimal
    total_vat: Decimal
    total_payments: Decimal
    variance: Decimal
    variance_account: str | None
    total_debit: Decimal
    total_credit: Decimal
    is_balanced: bool
    lines: tuple[PlannedVoucherLine, ...]
    warnings: tuple[str, ...]
    will_create_accounts: tuple[str, ...]


def _z_description(payload: ZReportPayload, z_number: str | None) -> str:
    text = payload.description.strip()
    if text:
        return text[:255]
    if z_number:
        return f"Dagsoppgjør {z_number} ({payload.settlement_date:%d.%m.%Y})"[:255]
    return f"Dagsoppgjør {payload.settlement_date:%d.%m.%Y}"


def _payment_account_number(line: ZReportPaymentLine) -> str:
    number = (line.account_number or "").strip() or line.method.default_account
    if number not in ALLOWED_ZREPORT_PAYMENT_ACCOUNTS:
        allowed_text = ", ".join(sorted(ALLOWED_ZREPORT_PAYMENT_ACCOUNTS))
        raise InvalidOppgjorError(
            f"betalingskonto {number} er ikke tillatt for dagsoppgjør. Velg en av: {allowed_text}"
        )
    return number


def _validate_structure(payload: ZReportPayload) -> tuple[str | None, Decimal]:
    if not payload.sales_lines:
        raise InvalidOppgjorError("dagsoppgjøret må ha minst en salgslinje")
    if len(payload.sales_lines) > MAX_ZREPORT_LINES:
        raise InvalidOppgjorError(f"dagsoppgjøret kan ha høyst {MAX_ZREPORT_LINES} salgslinjer")
    if not payload.payment_lines:
        raise InvalidOppgjorError("dagsoppgjøret må ha minst en betalingslinje")
    if len(payload.payment_lines) > MAX_ZREPORT_LINES:
        raise InvalidOppgjorError(f"dagsoppgjøret kan ha høyst {MAX_ZREPORT_LINES} betalingslinjer")
    _reject_nul(payload.description)
    _reject_nul(payload.variance_reason)
    for sale in payload.sales_lines:
        _reject_nul(sale.tax_code)
        _reject_nul(sale.income_account)
        _reject_nul(sale.description)
    for pay in payload.payment_lines:
        _reject_nul(pay.account_number)
        _reject_nul(pay.description)
    z_number = clean_source_document_id(payload.z_number, label="Z-rapportnummer")
    tolerance = check_money(
        payload.variance_tolerance, label="grense for kassedifferanse", allow_zero=True
    )
    return z_number, tolerance


async def _find_standing_duplicate_z_report(
    db: AsyncSession,
    *,
    company: Company,
    settlement_date: date,
    z_number: str | None,
    total_debit: Decimal,
    lock_journal: bool = False,
) -> Transaction | None:
    """Return an unreversed Z-report voucher matching ``(company, date, z_number)``."""
    if lock_journal:
        await lock_company_for_oppgjor(db, company, settlement_date)
    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    stmt = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            Transaction.voucher_type == Z_REPORT_VOUCHER_TYPE,
            Transaction.transaction_date == settlement_date,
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
    if z_number is not None:
        stmt = stmt.where(func.lower(func.trim(Transaction.source_document_id)) == z_number.lower())
        found: Transaction | None = await db.scalar(stmt.limit(1))
        return found
    stmt = stmt.where(Transaction.source_document_id.is_(None))
    for candidate in await db.scalars(stmt):
        cand_debit = sum((ln.debit or ZERO for ln in candidate.lines), ZERO)
        if cand_debit == total_debit:
            return candidate
    return None


async def _plan_z_report(
    db: AsyncSession,
    company: Company,
    payload: ZReportPayload,
    *,
    for_booking: bool,
    include_preview_checks: bool = True,
) -> tuple[ZReportPreview, dict[str, Account], dict[str, TaxCode]]:
    z_number, tolerance = _validate_structure(payload)
    base_desc = _z_description(payload, z_number)

    accounts = await load_accounts_by_number(db, company, populate_existing=for_booking)
    wanted_codes = {line.tax_code.strip() for line in payload.sales_lines} | {NO_VAT_CODE}
    tax_codes = await load_tax_codes_by_code(
        db, company, wanted_codes, populate_existing=for_booking
    )

    warnings: list[str] = []
    if not for_booking and include_preview_checks:
        warnings.extend(await period_warnings(db, company, payload.settlement_date))
    will_create: list[str] = []

    def note_create(number: str, created: bool) -> None:
        if created and number not in will_create:
            will_create.append(number)

    planned: list[PlannedVoucherLine] = []
    total_payments = ZERO
    total_sales_gross = ZERO
    total_sales_net = ZERO
    total_vat = ZERO

    # 1. Payment side (Debit payment accounts: 1900, 1580, 1920, 2900).
    for idx, pay in enumerate(payload.payment_lines, start=1):
        amount = check_money(pay.amount, label=f"betalingslinje {idx}")
        acc_num = _payment_account_number(pay)
        expected_types = (
            frozenset({AccountType.GJELD})
            if acc_num == GIFT_CARD_LIABILITY_ACCOUNT
            else frozenset({AccountType.EIENDEL})
        )
        if for_booking:
            acc = await resolve_account_booking(
                db,
                company,
                accounts,
                acc_num,
                expected_types=expected_types,
                allow_locked=True,
                allow_known_seed=True,
                role_label="betalingskonto",
            )
            acc_desc = acc.description
        else:
            acc_num, acc_desc, created = resolve_account_preview(
                accounts,
                acc_num,
                expected_types=expected_types,
                allow_locked=True,
                allow_known_seed=True,
                role_label="betalingskonto",
            )
            note_create(acc_num, created)

        line_desc = (pay.description or "").strip() or f"{base_desc} - {pay.method.label}"
        planned.append(
            PlannedVoucherLine(
                account_number=acc_num,
                account_description=acc_desc,
                description=line_desc[:255],
                debit=amount,
                credit=ZERO,
            )
        )
        total_payments = check_computed_money(total_payments + amount)

    # 2. Sales side (Credit revenue accounts net of VAT + Credit 2700 output VAT).
    vat_acc_desc: str | None = None
    for idx, sale in enumerate(payload.sales_lines, start=1):
        gross = check_money(sale.gross_amount, label=f"salgslinje {idx}")
        tax, rate = validate_sales_tax_code(
            company, sale.tax_code, payload.settlement_date, tax_codes
        )
        income_num = (sale.income_account or "").strip() or default_income_account(
            tax.code, accounts
        )
        if for_booking:
            inc_acc = await resolve_account_booking(
                db,
                company,
                accounts,
                income_num,
                expected_types=frozenset({AccountType.INNTEKT}),
                allow_locked=False,
                allow_known_seed=True,
                role_label="salgskonto",
            )
            inc_desc = inc_acc.description
        else:
            income_num, inc_desc, created = resolve_account_preview(
                accounts,
                income_num,
                expected_types=frozenset({AccountType.INNTEKT}),
                allow_locked=False,
                allow_known_seed=True,
                role_label="salgskonto",
            )
            note_create(income_num, created)

        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            net, vat = gross, ZERO

        pct_text = f"{(rate * Decimal(100)).normalize():f}".replace(".", ",")
        sale_desc = (
            sale.description or ""
        ).strip() or f"{base_desc} - salg mva-kode {tax.code} ({pct_text} %)"
        planned.append(
            PlannedVoucherLine(
                account_number=income_num,
                account_description=inc_desc,
                description=sale_desc[:255],
                debit=ZERO,
                credit=net,
                tax_code=tax.code,
                tax_rate=rate,
                tax_base=net,
                debit_tax_amount=ZERO,
                credit_tax_amount=vat,
            )
        )
        if vat > ZERO:
            if vat_acc_desc is None:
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
                    vat_acc_desc = vat_acc.description
                else:
                    _, vat_acc_desc, created = resolve_account_preview(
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
                    account_description=vat_acc_desc,
                    description=f"Utgående mva {pct_text} % (kode {tax.code}), {base_desc}"[:255],
                    debit=ZERO,
                    credit=vat,
                )
            )

        total_sales_gross = check_computed_money(total_sales_gross + gross)
        total_sales_net = check_computed_money(total_sales_net + net)
        total_vat = check_computed_money(total_vat + vat)

    # 3. Cash variance (kassedifferanse).
    variance = check_computed_money(total_payments - total_sales_gross)
    variance_account: str | None = None
    if variance != ZERO:
        if not payload.allow_variance:
            raise UnbalancedZReportError(
                f"dagsoppgjøret går ikke opp: betalinger ({total_payments} kr) avviker fra "
                f"salg ({total_sales_gross} kr) med {variance} kr. Rett tallene eller tillat "
                "kassedifferanse"
            )
        reason = (payload.variance_reason or "").strip()
        if abs(variance) > tolerance and not reason:
            raise UnbalancedZReportError(
                f"kassedifferansen på {variance} kr overstiger grensen på {tolerance} kr. "
                "Kontroller opptellingen, eller oppgi en skriftlig begrunnelse for avviket"
            )

        tax_zero = tax_codes.get(NO_VAT_CODE)
        if tax_zero is None:
            raise InvalidOppgjorError("selskapet mangler mva-kode 0 for kassedifferanse")

        if variance < ZERO:
            shortage = -variance
            variance_account = CASH_VARIANCE_EXPENSE_ACCOUNT
            if for_booking:
                var_acc = await resolve_account_booking(
                    db,
                    company,
                    accounts,
                    variance_account,
                    expected_types=frozenset({AccountType.KOSTNAD}),
                    allow_locked=False,
                    allow_known_seed=True,
                    role_label="kassedifferansekonto",
                )
                var_desc = var_acc.description
            else:
                variance_account, var_desc, created = resolve_account_preview(
                    accounts,
                    variance_account,
                    expected_types=frozenset({AccountType.KOSTNAD}),
                    allow_locked=False,
                    allow_known_seed=True,
                    role_label="kassedifferansekonto",
                )
                note_create(variance_account, created)
            line_text = f"Kassedifferanse (manko), {base_desc}"
            if reason:
                line_text = f"{line_text}: {reason}"
            planned.append(
                PlannedVoucherLine(
                    account_number=variance_account,
                    account_description=var_desc,
                    description=line_text[:255],
                    debit=shortage,
                    credit=ZERO,
                    tax_code=NO_VAT_CODE,
                    tax_rate=ZERO,
                    tax_base=shortage,
                    debit_tax_amount=ZERO,
                    credit_tax_amount=ZERO,
                )
            )
            warnings.append(
                f"Kassamanko på {shortage} kr føres til debet på konto {variance_account} "
                f"({var_desc}, mva-kode 0)."
            )
        else:
            overage = variance
            variance_account = CASH_VARIANCE_INCOME_ACCOUNT
            if for_booking:
                var_acc = await resolve_account_booking(
                    db,
                    company,
                    accounts,
                    variance_account,
                    expected_types=frozenset({AccountType.INNTEKT}),
                    allow_locked=False,
                    allow_known_seed=True,
                    role_label="kassedifferansekonto",
                )
                var_desc = var_acc.description
            else:
                variance_account, var_desc, created = resolve_account_preview(
                    accounts,
                    variance_account,
                    expected_types=frozenset({AccountType.INNTEKT}),
                    allow_locked=False,
                    allow_known_seed=True,
                    role_label="kassedifferansekonto",
                )
                note_create(variance_account, created)
            line_text = f"Kassedifferanse (overskudd), {base_desc}"
            if reason:
                line_text = f"{line_text}: {reason}"
            planned.append(
                PlannedVoucherLine(
                    account_number=variance_account,
                    account_description=var_desc,
                    description=line_text[:255],
                    debit=ZERO,
                    credit=overage,
                    tax_code=NO_VAT_CODE,
                    tax_rate=ZERO,
                    tax_base=overage,
                    debit_tax_amount=ZERO,
                    credit_tax_amount=ZERO,
                )
            )
            warnings.append(
                f"Kassaoverskudd på {overage} kr føres til kredit på konto {variance_account} "
                f"({var_desc}, mva-kode 0)."
            )

    total_debit = check_computed_money(sum((ln.debit for ln in planned), start=ZERO))
    total_credit = check_computed_money(sum((ln.credit for ln in planned), start=ZERO))
    if total_debit != total_credit:
        raise UnbalancedZReportError(
            f"bilaget er ikke i balanse: debet {total_debit} mot kredit {total_credit}"
        )

    if not for_booking and include_preview_checks and not payload.allow_duplicate:
        existing_dup = await _find_standing_duplicate_z_report(
            db,
            company=company,
            settlement_date=payload.settlement_date,
            z_number=z_number,
            total_debit=total_debit,
            lock_journal=False,
        )
        if existing_dup is not None:
            ref_label = f"Z-rapport {z_number}" if z_number else "Et identisk dagsoppgjør"
            warnings.append(
                f"{ref_label} per {payload.settlement_date:%d.%m.%Y} er allerede bokført "
                f"(bilag {existing_dup.transaction_id}). Reverser eksisterende bilag før du "
                "bokfører på nytt."
            )

    preview = ZReportPreview(
        settlement_date=payload.settlement_date,
        z_number=z_number,
        description=base_desc,
        total_sales_gross=total_sales_gross,
        total_sales_net=total_sales_net,
        total_vat=total_vat,
        total_payments=total_payments,
        variance=variance,
        variance_account=variance_account,
        total_debit=total_debit,
        total_credit=total_credit,
        is_balanced=variance == ZERO,
        lines=tuple(planned),
        warnings=tuple(warnings),
        will_create_accounts=tuple(will_create),
    )
    return preview, accounts, tax_codes


async def preview_z_report(
    db: AsyncSession, company: Company, payload: ZReportPayload
) -> ZReportPreview:
    """Compute the exact balanced double-entry lines for a Z-report without storing anything."""
    preview, _, _ = await _plan_z_report(db, company, payload, for_booking=False)
    return preview


async def book_z_report(
    db: AsyncSession,
    company: Company,
    user: User,
    payload: ZReportPayload,
    agent_key_id: int | None = None,
    *,
    allow_duplicate: bool = False,
) -> BookedOppgjorVoucher:
    """Post an immutable balanced Z-report voucher in journal ``BILAG`` (``dagsoppgjor``)."""
    # Validate inputs read-only first (zero DB mutations), then always acquire
    # canonical Company -> FinancialYear -> Journal(BILAG) locks before
    # duplicate checking, on-demand account seeding, and posting.
    validated, _, _ = await _plan_z_report(
        db, company, payload, for_booking=False, include_preview_checks=False
    )
    await lock_company_for_oppgjor(db, company, validated.settlement_date)
    if not (allow_duplicate or payload.allow_duplicate):
        existing = await _find_standing_duplicate_z_report(
            db,
            company=company,
            settlement_date=validated.settlement_date,
            z_number=validated.z_number,
            total_debit=validated.total_debit,
            lock_journal=False,
        )
        if existing is not None:
            ref_label = (
                f"Dagsoppgjøret {validated.z_number}"
                if validated.z_number
                else "Et identisk dagsoppgjør"
            )
            raise DuplicateSettlementError(
                f"{ref_label} per {validated.settlement_date:%d.%m.%Y} er allerede bokført "
                f"(bilag {existing.transaction_id}). Reverser det eksisterende bilaget først "
                "dersom du vil bokføre dagsoppgjøret på nytt."
            )
    preview, accounts, tax_codes = await _plan_z_report(db, company, payload, for_booking=True)
    return await post_oppgjor_voucher(
        db,
        company=company,
        user_id=user.id,
        agent_key_id=agent_key_id,
        settlement_date=preview.settlement_date,
        description=preview.description,
        voucher_type=Z_REPORT_VOUCHER_TYPE,
        source_document_id=preview.z_number,
        planned_lines=preview.lines,
        accounts=accounts,
        tax_codes=tax_codes,
    )
