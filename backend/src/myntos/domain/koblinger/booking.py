"""Canonical multi-VAT voucher planner and booker for synced commerce events.

Translates any :class:`~myntos.domain.koblinger.canonical.CanonicalCommerceEvent`
into a balanced, immutable double-entry voucher in journal ``BILAG`` reusing the
shared ledger helpers in :mod:`myntos.domain.oppgjor.common`.

Key guarantees:
- Supports **multiple VAT rates in the same voucher** (e.g. 25 % goods + 15 %
  food + 0 % export/exempt + gift cards on ``2900`` + VAT-free fees on ``7770``).
- Never silently overrides ambiguous or conflicting VAT (Rule 12): missing VAT
  rates without an explicit user-configured default, 0 % lines on a VAT-registered
  company without an explicit exempt/export code, or > 0 % VAT on an unregistered
  company all set ``needs_review=True`` and refuse automatic booking until confirmed.
- Never blindly books non-NOK settlements as kroner: flags foreign currency clearly
  for review.
- Enforces exact double-entry balance (``total_debit == total_credit``), monthly
  period locks, and closed financial-year guards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.identity.models import User
from myntos.domain.koblinger.canonical import (
    ALLOWED_COMMERCE_TAX_CODES,
    MAX_COMMERCE_MONEY,
    ORE,
    ZERO,
    CanonicalSaleLine,
    EventKind,
    SaleLineCategory,
    deserialize_canonical_event,
    map_vat_rate_to_tax_code,
)
from myntos.domain.koblinger.errors import (
    ConnectorEventAlreadyBookedError,
    ConnectorEventNeedsReviewError,
    ConnectorEventNotFoundError,
    InvalidConnectorConfigError,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CASH_VARIANCE_EXPENSE_ACCOUNT,
    CASH_VARIANCE_INCOME_ACCOUNT,
    GIFT_CARD_LIABILITY_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    PAYMENT_CLEARING_ACCOUNT,
    PAYMENT_FEE_ACCOUNT,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE,
    Z_REPORT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import TaxCodeNotAllowedError, UnknownTaxCodeError
from myntos.domain.ledger.models import Account, AccountType, Company, Journal, TaxCode, Transaction
from myntos.domain.oppgjor.common import (
    MAX_SOURCE_DOCUMENT_ID_LEN,
    BookedOppgjorVoucher,
    PlannedVoucherLine,
    load_accounts_by_number,
    load_tax_codes_by_code,
    period_warnings,
    post_oppgjor_voucher,
    resolve_account_booking,
    resolve_account_preview,
)

#: Allowed payment/settlement destination accounts for synced commerce vouchers.
ALLOWED_COMMERCE_PAYMENT_ACCOUNTS: frozenset[str] = frozenset(
    {
        BANK_ACCOUNT,
        PAYMENT_CLEARING_ACCOUNT,
        CASH_ACCOUNT,
        GIFT_CARD_LIABILITY_ACCOUNT,
    }
)

_DEFAULT_INCOME_BY_CODE: dict[str, tuple[str, ...]] = {
    "3": ("3000",),
    "31": ("3010", "3000"),
    "33": ("3020", "3000"),
    "5": ("3100", "3000"),
    "6": ("3200", "3100", "3000"),
    "52": ("3100", "3000"),
    "0": ("3100", "3000"),
}

#: Automatic small rounding tolerance (e.g. 0.05 kr from line-level VAT rounding).
ROUNDING_VARIANCE_TOLERANCE = Decimal("0.50")


@dataclass(frozen=True)
class BookingOverrides:
    """Optional reviewer overrides applied when previewing or booking an event."""

    # Map of 0-based sale line index -> chosen SAF-T tax code (e.g. {0: "3", 1: "5"}).
    tax_code_overrides: dict[int, str] = field(default_factory=dict)
    # Optional fallback tax code for all lines that need confirmation.
    default_tax_code: str | None = None
    income_account: str | None = None
    payout_account: str | None = None
    fee_account: str | None = None
    use_clearing_account: bool | None = None
    description: str | None = None


@dataclass(frozen=True)
class ResolvedSaleLineInfo:
    """Preview breakdown of each canonical sales line with its review status."""

    index: int
    description: str
    category: str
    gross_amount: Decimal
    vat_rate_pct: Decimal | None
    resolved_tax_code: str | None
    income_account: str | None
    needs_review: bool
    review_reason: str | None


@dataclass(frozen=True)
class CanonicalBookingPreview:
    """Read-only double-entry preview of a synced canonical commerce event."""

    event_id: int
    provider: str
    event_kind: EventKind
    event_date: date
    reference: str
    description: str
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    fees: Decimal
    net_amount: Decimal
    needs_review: bool
    can_book: bool
    can_auto_book: bool
    sale_lines: tuple[ResolvedSaleLineInfo, ...]
    lines: tuple[PlannedVoucherLine, ...]
    total_debit: Decimal
    total_credit: Decimal
    warnings: tuple[str, ...]
    blocking_reasons: tuple[str, ...]
    will_create_accounts: tuple[str, ...]


def _pick_income_account(code: str, accounts: dict[str, Account]) -> str:
    candidates = _DEFAULT_INCOME_BY_CODE.get(code, ("3000",))
    for number in candidates:
        existing = accounts.get(number)
        if existing is not None and existing.is_active:
            return number
    return candidates[0]


def _default_payment_account(
    method: str,
    *,
    event_kind: EventKind,
    config: dict[str, Any],
    overrides: BookingOverrides | None,
) -> str:
    m = method.lower().strip()
    if m == "kontant":
        return CASH_ACCOUNT
    if m == "gavekort":
        return GIFT_CARD_LIABILITY_ACCOUNT
    if overrides and overrides.use_clearing_account is True:
        return PAYMENT_CLEARING_ACCOUNT
    if overrides and overrides.payout_account:
        return overrides.payout_account.strip()
    if overrides and overrides.use_clearing_account is False:
        return str(config.get("default_payout_account") or BANK_ACCOUNT).strip()
    if config.get("use_clearing_account"):
        return PAYMENT_CLEARING_ACCOUNT
    if event_kind is EventKind.DAILY_SALES:
        # Daily orders/Z-reports settle against 1580 clearing until bank payout arrives.
        return str(config.get("default_payout_account") or PAYMENT_CLEARING_ACCOUNT).strip()
    return str(config.get("default_payout_account") or BANK_ACCOUNT).strip()


def _validate_tax_code_for_company(
    company: Company, code: str, on: date, tax_codes: dict[str, TaxCode]
) -> tuple[TaxCode, Decimal]:
    cleaned = code.strip()
    if cleaned not in ALLOWED_COMMERCE_TAX_CODES:
        allowed_text = ", ".join(sorted(ALLOWED_COMMERCE_TAX_CODES))
        raise InvalidConnectorConfigError(
            f"mva-kode {cleaned!r} kan ikke brukes i synkroniserte oppgjør. "
            f"Gyldige koder er: {allowed_text}"
        )
    allowed = vatstatus.allowed_tax_codes_on(company, on)
    if allowed is not None and cleaned not in allowed:
        raise TaxCodeNotAllowedError(vatstatus.code_refusal_reason(company, cleaned, on))
    tax = tax_codes.get(cleaned)
    if tax is None:
        raise UnknownTaxCodeError(f"mva-koden {cleaned!r} finnes ikke for dette selskapet")
    return tax, posting.rate_on(tax, on)


def _resolve_sale_line_tax_code(
    line: CanonicalSaleLine,
    *,
    index: int,
    vat_registered: bool,
    config: dict[str, Any],
    overrides: BookingOverrides | None,
) -> tuple[str | None, bool, str | None]:
    """Determine the effective VAT code for one canonical sales line without guessing conflicts."""
    if line.category is SaleLineCategory.GIFT_CARD:
        # Gift card issuance/redemption sits on liability 2900 with VAT code 0.
        return (NO_VAT_CODE, False, None)

    # 1. Explicit reviewer override for this exact line wins.
    if overrides and index in overrides.tax_code_overrides:
        chosen = overrides.tax_code_overrides[index].strip()
        if chosen:
            return (chosen, False, None)

    override_default = (
        overrides.default_tax_code.strip()
        if overrides and overrides.default_tax_code and overrides.default_tax_code.strip()
        else None
    )

    # 2. Adapter provided an unambiguous Norwegian tax code + no conflict.
    if line.suggested_tax_code and not line.tax_code_needs_review:
        suggested = line.suggested_tax_code.strip()
        # Re-verify against current company VAT registration on event_date!
        if not vat_registered and suggested != NO_VAT_CODE:
            if override_default:
                return (override_default, False, None)
            return (
                None,
                True,
                f"Leverandøren foreslo mva-kode {suggested}, men selskapet er ikke "
                "mva-registrert på oppgjørsdatoen. Bekreft riktig mva-kode før bokføring.",
            )
        if vat_registered and suggested == NO_VAT_CODE:
            if override_default:
                return (override_default, False, None)
            return (
                None,
                True,
                "Linjen har 0 % mva for et mva-registrert selskap. Velg mva-kode 5 (fritatt), "
                "6 (utenfor mva-loven) eller 52 (eksport) før bokføring.",
            )
        return (suggested, False, None)

    # 3. Adapter provided a numeric VAT rate percentage -> deterministic mapping.
    if line.vat_rate_pct is not None:
        mapped_code, mapped_review, mapped_reason = map_vat_rate_to_tax_code(
            line.vat_rate_pct, vat_registered=vat_registered, is_export=line.is_export
        )
        if mapped_code is not None and not mapped_review:
            return (mapped_code, False, None)
        if override_default:
            return (override_default, False, None)
        return (mapped_code, mapped_review, mapped_reason)

    # 4. Explicit reviewer fallback for lines missing a code / needing confirmation
    # (applied only after known multi-VAT lines above so it never zeros out 25%/15% VAT).
    if override_default:
        return (override_default, False, None)

    # 5. Provider gave no VAT breakdown at all (e.g. raw Stripe/Klarna payout).
    # Only use connection default_tax_code if the owner explicitly configured one!
    configured_default = str(config.get("default_tax_code") or "").strip()
    if configured_default:
        if not vat_registered and configured_default != NO_VAT_CODE:
            return (
                None,
                True,
                f"Standard mva-kode ({configured_default}) på tilkoblingen stemmer ikke med at "
                "selskapet ikke er mva-registrert på oppgjørsdatoen.",
            )
        if vat_registered and configured_default == NO_VAT_CODE:
            return (
                None,
                True,
                "Standard mva-kode på tilkoblingen er 0, men selskapet er mva-registrert på "
                "oppgjørsdatoen. Velg mva-kode 3, 31, 33, 5, 6 eller 52 før bokføring.",
            )
        return (configured_default, False, None)

    if not vat_registered:
        return (NO_VAT_CODE, False, None)

    return (
        None,
        True,
        "Leverandøren oppgir ikke mva-fordeling. Velg mva-kode for salget (eller sett en "
        "standard mva-kode på tilkoblingen) før bokføring.",
    )


async def _resolve_account(
    db: AsyncSession,
    company: Company,
    accounts: dict[str, Account],
    number: str,
    *,
    expected_types: frozenset[AccountType],
    allow_locked: bool,
    role_label: str,
    for_booking: bool,
    will_create: list[str],
) -> tuple[str, str]:
    if for_booking:
        acc = await resolve_account_booking(
            db,
            company,
            accounts,
            number,
            expected_types=expected_types,
            allow_locked=allow_locked,
            allow_known_seed=True,
            role_label=role_label,
        )
        return acc.account_number, acc.description
    resolved_num, desc, created = resolve_account_preview(
        accounts,
        number,
        expected_types=expected_types,
        allow_locked=allow_locked,
        allow_known_seed=True,
        role_label=role_label,
    )
    if created and resolved_num not in will_create:
        will_create.append(resolved_num)
    return resolved_num, desc


def _reject_nul_overrides(overrides: BookingOverrides | None) -> None:
    if overrides is None:
        return
    for val in (
        overrides.default_tax_code,
        overrides.income_account,
        overrides.payout_account,
        overrides.fee_account,
        overrides.description,
        *overrides.tax_code_overrides.values(),
    ):
        if val is not None and "\x00" in val:
            raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")


async def plan_canonical_voucher(
    db: AsyncSession,
    company: Company,
    event_row: CommerceEvent,
    *,
    config: dict[str, Any],
    overrides: BookingOverrides | None = None,
    for_booking: bool = False,
) -> tuple[CanonicalBookingPreview, dict[str, Account], dict[str, TaxCode]]:
    """Build a balanced double-entry preview (or booking plan) for a stored event."""
    _reject_nul_overrides(overrides)
    canonical = deserialize_canonical_event(event_row.canonical_payload)
    description = (
        overrides.description.strip()[:255]
        if overrides and overrides.description and overrides.description.strip()
        else (canonical.description.strip() or f"Oppgjør {canonical.provider}")[:255]
    )
    ref = (canonical.reference or "").strip()[:MAX_SOURCE_DOCUMENT_ID_LEN]

    warnings: list[str] = list(canonical.warnings)
    blocking: list[str] = []
    will_create: list[str] = []

    if canonical.currency.upper() != "NOK":
        blocking.append(
            f"Oppgjøret er i {canonical.currency}, ikke NOK. Valutaoppgjør må kontrolleres "
            "og bokføres manuelt med riktig valutakurs før bokføring."
        )

    p_warnings = await period_warnings(db, company, canonical.event_date)
    warnings.extend(p_warnings)
    if p_warnings:
        blocking.extend(p_warnings)

    registered = vatstatus.registered_on(company, canonical.event_date)
    accounts = await load_accounts_by_number(db, company)

    # Resolve VAT code on every sales line first so we know which tax codes to load.
    sale_resolutions: list[tuple[int, CanonicalSaleLine, str | None, bool, str | None]] = []
    wanted_tax_codes: set[str] = {NO_VAT_CODE}
    for idx, line in enumerate(canonical.sales_lines):
        code, line_needs_review, reason = _resolve_sale_line_tax_code(
            line,
            index=idx,
            vat_registered=registered,
            config=config,
            overrides=overrides,
        )
        if code and code.strip() in ALLOWED_COMMERCE_TAX_CODES:
            wanted_tax_codes.add(code.strip())
        sale_resolutions.append((idx, line, code, line_needs_review, reason))

    tax_codes = await load_tax_codes_by_code(db, company, wanted_tax_codes)
    planned: list[PlannedVoucherLine] = []
    resolved_sale_infos: list[ResolvedSaleLineInfo] = []

    # 1. Payment / payout side (Debit 1580 / 1920 / 1900 / 2900; Credit when negative).
    for pay in canonical.payment_lines:
        if pay.amount == ZERO:
            continue
        acc_num = (
            pay.account_number.strip()
            if pay.account_number and pay.account_number.strip()
            else _default_payment_account(
                pay.method,
                event_kind=canonical.kind,
                config=config,
                overrides=overrides,
            )
        )
        existing_pay = accounts.get(acc_num)
        is_allowed = acc_num in ALLOWED_COMMERCE_PAYMENT_ACCOUNTS or (
            existing_pay is not None and kontoplan.counts_as_bank(existing_pay)
        )
        if not is_allowed:
            raise InvalidConnectorConfigError(
                f"utbetalingskonto {acc_num} må være 1920 (Bank), 1580 (Oppgjørskonto), "
                "1900 (Kontant), 2900 (Gavekort) eller en registrert bankkonto"
            )
        if acc_num == GIFT_CARD_LIABILITY_ACCOUNT:
            expected_types = frozenset({AccountType.GJELD})
        elif existing_pay is not None and kontoplan.counts_as_bank(existing_pay):
            expected_types = frozenset({AccountType.EIENDEL, AccountType.GJELD})
        else:
            expected_types = frozenset({AccountType.EIENDEL})

        resolved_num, acc_desc = await _resolve_account(
            db,
            company,
            accounts,
            acc_num,
            expected_types=expected_types,
            allow_locked=True,
            role_label="betalingskonto",
            for_booking=for_booking,
            will_create=will_create,
        )
        line_desc = (pay.description or f"{description} ({pay.method})")[:255]
        if pay.amount > ZERO:
            planned.append(
                PlannedVoucherLine(
                    account_number=resolved_num,
                    account_description=acc_desc,
                    description=line_desc,
                    debit=pay.amount,
                    credit=ZERO,
                )
            )
        else:
            planned.append(
                PlannedVoucherLine(
                    account_number=resolved_num,
                    account_description=acc_desc,
                    description=line_desc,
                    debit=ZERO,
                    credit=-pay.amount,
                )
            )

    # 2. Gateway / payment fees (7770, VAT code 0; merverdiavgiftsloven § 3-6).
    default_fee_acc = (
        overrides.fee_account.strip()
        if overrides and overrides.fee_account and overrides.fee_account.strip()
        else str(config.get("default_fee_account") or PAYMENT_FEE_ACCOUNT).strip()
    )
    for fee in canonical.fee_lines:
        if fee.amount == ZERO:
            continue
        fee_num = (fee.fee_account or default_fee_acc).strip()
        resolved_fee_num, fee_desc = await _resolve_account(
            db,
            company,
            accounts,
            fee_num,
            expected_types=frozenset({AccountType.KOSTNAD}),
            allow_locked=False,
            role_label="gebyrkonto",
            for_booking=for_booking,
            will_create=will_create,
        )
        if NO_VAT_CODE not in tax_codes:
            raise InvalidConnectorConfigError("selskapet mangler mva-kode 0 for gebyrlinjen")
        amt = abs(fee.amount)
        is_cost = fee.amount > ZERO
        planned.append(
            PlannedVoucherLine(
                account_number=resolved_fee_num,
                account_description=fee_desc,
                description=(
                    fee.description
                    or (
                        f"Transaksjonsgebyr {canonical.provider} (mva-fritt)"
                        if is_cost
                        else f"Gebyrrefusjon {canonical.provider} (mva-fritt)"
                    )
                )[:255],
                debit=amt if is_cost else ZERO,
                credit=ZERO if is_cost else amt,
                tax_code=NO_VAT_CODE,
                tax_rate=ZERO,
                tax_base=amt,
                debit_tax_amount=ZERO,
                credit_tax_amount=ZERO,
            )
        )

    # 3. Sales / refund lines (multi-VAT revenue + 2700 output VAT, or 2900 gift cards).
    default_income_override = (
        overrides.income_account.strip()
        if overrides and overrides.income_account and overrides.income_account.strip()
        else str(config.get("default_income_account") or "").strip()
    )
    for idx, line, code, line_needs_review, reason in sale_resolutions:
        if line.gross_amount == ZERO:
            continue

        if line.category is SaleLineCategory.GIFT_CARD:
            gc_num, gc_desc = await _resolve_account(
                db,
                company,
                accounts,
                GIFT_CARD_LIABILITY_ACCOUNT,
                expected_types=frozenset({AccountType.GJELD}),
                allow_locked=True,
                role_label="gavekortkonto",
                for_booking=for_booking,
                will_create=will_create,
            )
            amt = abs(line.gross_amount)
            is_issue = line.gross_amount > ZERO
            planned.append(
                PlannedVoucherLine(
                    account_number=gc_num,
                    account_description=gc_desc,
                    description=(line.description or "Solgte gavekort")[:255],
                    debit=ZERO if is_issue else amt,
                    credit=amt if is_issue else ZERO,
                )
            )
            resolved_sale_infos.append(
                ResolvedSaleLineInfo(
                    index=idx,
                    description=line.description or "Gavekort",
                    category=line.category.value,
                    gross_amount=line.gross_amount,
                    vat_rate_pct=Decimal("0"),
                    resolved_tax_code=NO_VAT_CODE,
                    income_account=gc_num,
                    needs_review=False,
                    review_reason=None,
                )
            )
            continue

        if line_needs_review or code is None:
            msg = reason or f"Salgslinje {idx + 1} mangler bekreftet mva-kode."
            blocking.append(msg)
            resolved_sale_infos.append(
                ResolvedSaleLineInfo(
                    index=idx,
                    description=line.description or f"Salg linje {idx + 1}",
                    category=line.category.value,
                    gross_amount=line.gross_amount,
                    vat_rate_pct=line.vat_rate_pct,
                    resolved_tax_code=code,
                    income_account=line.income_account or default_income_override or None,
                    needs_review=True,
                    review_reason=msg,
                )
            )
            continue

        try:
            tax, rate = _validate_tax_code_for_company(
                company, code, canonical.event_date, tax_codes
            )
        except (InvalidConnectorConfigError, TaxCodeNotAllowedError, UnknownTaxCodeError) as err:
            if for_booking:
                raise
            blocking.append(str(err))
            resolved_sale_infos.append(
                ResolvedSaleLineInfo(
                    index=idx,
                    description=line.description or f"Salg linje {idx + 1}",
                    category=line.category.value,
                    gross_amount=line.gross_amount,
                    vat_rate_pct=line.vat_rate_pct,
                    resolved_tax_code=code,
                    income_account=line.income_account or default_income_override or None,
                    needs_review=True,
                    review_reason=str(err),
                )
            )
            continue

        inc_num = (
            (line.income_account or "").strip()
            or default_income_override
            or _pick_income_account(tax.code, accounts)
        )
        resolved_inc_num, inc_desc = await _resolve_account(
            db,
            company,
            accounts,
            inc_num,
            expected_types=frozenset({AccountType.INNTEKT}),
            allow_locked=False,
            role_label="salgskonto",
            for_booking=for_booking,
            will_create=will_create,
        )

        abs_gross = abs(line.gross_amount)
        abs_net, abs_vat = posting.split_gross(abs_gross, rate)
        if abs_net == ZERO:
            abs_net, abs_vat = abs_gross, ZERO

        is_sale = line.gross_amount > ZERO
        pct_text = f"{(rate * Decimal(100)).normalize():f}".replace(".", ",")
        base_label = line.description.strip() or f"Salg via {canonical.provider}"
        sale_desc = (
            f"{base_label} (mva-kode {tax.code}, {pct_text} %)"
            if is_sale
            else f"Refusjon {base_label} (mva-kode {tax.code}, {pct_text} %)"
        )[:255]

        planned.append(
            PlannedVoucherLine(
                account_number=resolved_inc_num,
                account_description=inc_desc,
                description=sale_desc,
                debit=ZERO if is_sale else abs_net,
                credit=abs_net if is_sale else ZERO,
                tax_code=tax.code,
                tax_rate=rate,
                tax_base=abs_net,
                debit_tax_amount=ZERO if is_sale else abs_vat,
                credit_tax_amount=abs_vat if is_sale else ZERO,
            )
        )
        if abs_vat > ZERO:
            vat_num, vat_desc = await _resolve_account(
                db,
                company,
                accounts,
                OUTPUT_VAT_ACCOUNT,
                expected_types=frozenset({AccountType.GJELD}),
                allow_locked=True,
                role_label="mva-konto",
                for_booking=for_booking,
                will_create=will_create,
            )
            planned.append(
                PlannedVoucherLine(
                    account_number=vat_num,
                    account_description=vat_desc,
                    description=(
                        f"Utgående mva {pct_text} % (kode {tax.code}), {canonical.provider}"
                    )[:255],
                    debit=ZERO if is_sale else abs_vat,
                    credit=abs_vat if is_sale else ZERO,
                )
            )
        resolved_sale_infos.append(
            ResolvedSaleLineInfo(
                index=idx,
                description=line.description or f"Salg linje {idx + 1}",
                category=line.category.value,
                gross_amount=line.gross_amount,
                vat_rate_pct=line.vat_rate_pct,
                resolved_tax_code=tax.code,
                income_account=resolved_inc_num,
                needs_review=False,
                review_reason=None,
            )
        )

    # 4. Check double-entry balance and tiny rounding differences (<= 0.50 kr).
    total_debit = sum((ln.debit for ln in planned), start=ZERO).quantize(ORE)
    total_credit = sum((ln.credit for ln in planned), start=ZERO).quantize(ORE)
    if (
        not total_debit.is_finite()
        or abs(total_debit) > MAX_COMMERCE_MONEY
        or not total_credit.is_finite()
        or abs(total_credit) > MAX_COMMERCE_MONEY
    ):
        if for_booking:
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
        blocking.append("hendelsen har beløp eller antall utenfor tillatt område")
    diff = (total_debit - total_credit).quantize(ORE)

    if not blocking and diff != ZERO:
        if abs(diff) <= ROUNDING_VARIANCE_TOLERANCE:
            # Tiny øre rounding difference from line-by-line provider rounding.
            var_tax_code = NO_VAT_CODE if NO_VAT_CODE in tax_codes else None
            if diff > ZERO:
                # Debit > Credit -> Credit 3900 (rounding overage, VAT code 0)
                var_num, var_desc = await _resolve_account(
                    db,
                    company,
                    accounts,
                    CASH_VARIANCE_INCOME_ACCOUNT,
                    expected_types=frozenset({AccountType.INNTEKT}),
                    allow_locked=False,
                    role_label="avrundingskonto",
                    for_booking=for_booking,
                    will_create=will_create,
                )
                planned.append(
                    PlannedVoucherLine(
                        account_number=var_num,
                        account_description=var_desc,
                        description=f"Øreavrunding {canonical.provider}"[:255],
                        debit=ZERO,
                        credit=diff,
                        tax_code=var_tax_code,
                        tax_rate=ZERO,
                        tax_base=diff if var_tax_code else ZERO,
                        debit_tax_amount=ZERO,
                        credit_tax_amount=ZERO,
                    )
                )
            else:
                # Credit > Debit -> Debit 7790 (rounding shortage, VAT code 0)
                shortage = -diff
                var_num, var_desc = await _resolve_account(
                    db,
                    company,
                    accounts,
                    CASH_VARIANCE_EXPENSE_ACCOUNT,
                    expected_types=frozenset({AccountType.KOSTNAD}),
                    allow_locked=False,
                    role_label="avrundingskonto",
                    for_booking=for_booking,
                    will_create=will_create,
                )
                planned.append(
                    PlannedVoucherLine(
                        account_number=var_num,
                        account_description=var_desc,
                        description=f"Øreavrunding {canonical.provider}"[:255],
                        debit=shortage,
                        credit=ZERO,
                        tax_code=var_tax_code,
                        tax_rate=ZERO,
                        tax_base=shortage if var_tax_code else ZERO,
                        debit_tax_amount=ZERO,
                        credit_tax_amount=ZERO,
                    )
                )
            total_debit = sum((ln.debit for ln in planned), start=ZERO).quantize(ORE)
            total_credit = sum((ln.credit for ln in planned), start=ZERO).quantize(ORE)
        else:
            blocking.append(
                f"Bilaget går ikke opp (debet {total_debit} kr mot kredit {total_credit} kr, "
                f"differanse {diff} kr). Kontroller oppgjøret hos {canonical.provider}."
            )

    if not blocking and len(planned) < 2:
        blocking.append("Oppgjøret inneholder ingen bokførbare beløp (minst to linjer kreves).")

    any_review = bool(blocking) or any(info.needs_review for info in resolved_sale_infos)
    can_book = (
        not blocking
        and total_debit == total_credit
        and len(planned) >= 2
        and event_row.status != "booked"
    )
    # Auto-booking is stricter than manual booking: requires zero provider warnings as well.
    can_auto_book = can_book and not canonical.needs_review and not warnings

    preview = CanonicalBookingPreview(
        event_id=event_row.id,
        provider=canonical.provider,
        event_kind=canonical.kind,
        event_date=canonical.event_date,
        reference=ref,
        description=description,
        currency=canonical.currency,
        gross_sales=canonical.gross_sales,
        refunds=canonical.refunds,
        fees=canonical.fees,
        net_amount=canonical.net_amount,
        needs_review=any_review,
        can_book=can_book,
        can_auto_book=can_auto_book,
        sale_lines=tuple(resolved_sale_infos),
        lines=tuple(planned),
        total_debit=total_debit,
        total_credit=total_credit,
        warnings=tuple(dict.fromkeys(warnings)),
        blocking_reasons=tuple(dict.fromkeys(blocking)),
        will_create_accounts=tuple(will_create),
    )
    return preview, accounts, tax_codes


async def book_commerce_event(
    db: AsyncSession,
    *,
    company: Company,
    connection: CommerceConnection,
    event_row: CommerceEvent,
    user: User | None,
    overrides: BookingOverrides | None = None,
    agent_key_id: int | None = None,
    auto_booked: bool = False,
) -> BookedOppgjorVoucher:
    """Post a canonical synced event as an immutable balanced voucher in journal ``BILAG``."""
    # Lock the event row before checking status so concurrent booking calls
    # cannot double-post the same synced commerce event.
    locked = await db.scalar(
        select(CommerceEvent)
        .where(
            CommerceEvent.id == event_row.id,
            CommerceEvent.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise ConnectorEventNotFoundError("finner ikke oppgjøret")
    event_row = locked

    if event_row.status == "booked" or event_row.booked_voucher_id is not None:
        if event_row.booked_voucher_id is None:
            voucher_no = event_row.booked_voucher_no or ""
            raise ConnectorEventAlreadyBookedError(
                f"oppgjøret er allerede bokført som bilag {voucher_no}".strip()
            )
        reversal_pk = await db.scalar(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk == event_row.booked_voucher_id,
            )
            .limit(1)
        )
        if reversal_pk is None:
            voucher_no = event_row.booked_voucher_no or ""
            raise ConnectorEventAlreadyBookedError(
                f"oppgjøret er allerede bokført som bilag {voucher_no}".strip()
            )
        # Linked voucher was reversed via audit-trail reversal; detach so it can be re-booked.
        event_row.status = "needs_review" if event_row.needs_review else "pending"
        event_row.booked_voucher_id = None
        event_row.booked_voucher_no = None
        event_row.booked_at = None
        event_row.booked_by_user_id = None

    preview, accounts, tax_codes = await plan_canonical_voucher(
        db,
        company,
        event_row,
        config=connection.config_json or {},
        overrides=overrides,
        for_booking=True,
    )
    if not preview.can_book:
        reason = (
            preview.blocking_reasons[0]
            if preview.blocking_reasons
            else "oppgjøret må gjennomgås før det kan bokføres"
        )
        raise ConnectorEventNeedsReviewError(reason)

    voucher_type = (
        Z_REPORT_VOUCHER_TYPE
        if preview.event_kind is EventKind.DAILY_SALES
        else PAYMENT_SETTLEMENT_VOUCHER_TYPE
    )
    booked = await post_oppgjor_voucher(
        db,
        company=company,
        user_id=user.id if user is not None else None,
        agent_key_id=agent_key_id,
        settlement_date=preview.event_date,
        description=preview.description,
        voucher_type=voucher_type,
        source_document_id=preview.reference or None,
        planned_lines=preview.lines,
        accounts=accounts,
        tax_codes=tax_codes,
    )

    event_row.status = "booked"
    event_row.needs_review = False
    event_row.booked_voucher_id = booked.voucher_id
    event_row.booked_voucher_no = booked.voucher_no
    event_row.booked_at = utc_now()
    event_row.booked_by_user_id = user.id if user is not None else None
    event_row.auto_booked = auto_booked
    event_row.error_message = None
    await db.flush()
    return booked
