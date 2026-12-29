"""Paid-plan gating, PSD2 payment fee agreement, and idempotent fee ledger."""

from __future__ import annotations

from datetime import datetime
from decimal import (
    ROUND_HALF_UP,
    Decimal,
)

from sqlalchemy import (
    func,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingFeeAgreementRequiredError,
    OpenBankingPlanRequiredError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentFeeAgreement,
    BankPaymentFeeEntry,
    BankPaymentInstruction,
    BankPaymentKind,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations import ztl

from ._common import (
    PaymentFeeStatus,
    PlanAccessInfo,
)
from ._common import (
    pkg_utc_now as utc_now,
)

# --- Paid-plan gating -----------------------------------------------------------


async def evaluate_plan_access(
    db: AsyncSession,
    *,
    company: Company,
    now: datetime | None = None,
) -> PlanAccessInfo:
    """Check whether ``company`` may use live PSD2 Open Banking.

    In ``sandbox``, live PSD2 is always open so testing is free. In
    ``production`` (or whenever ``ZTL_REQUIRE_PAID_PLAN=true``), a paid
    subscription from the deployment's plan plugin is required because ZTL
    charges per onboarded company.
    """
    if getattr(company, "is_test", False):
        return PlanAccessInfo(
            allowed=False,
            paid_plan_required=False,
            plan_code=None,
            plan_label=None,
            message=(
                "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak. "
                "Du kan fortsatt importere kontoutskrift manuelt (CSV eller camt.053) "
                "for å teste bankavstemming."
            ),
        )
    settings = get_settings()
    required = settings.ztl_paid_plan_required
    ref_now = as_utc(now or utc_now())
    policy = await ext.open_banking_plan_policy(db, company.id, now=ref_now)
    if not required:
        return PlanAccessInfo(
            allowed=True,
            paid_plan_required=False,
            plan_code=policy.plan_code,
            plan_label=policy.plan_label,
            message=None,
        )
    if policy.allowed:
        return PlanAccessInfo(
            allowed=True,
            paid_plan_required=True,
            plan_code=policy.plan_code,
            plan_label=policy.plan_label,
            message=None,
        )
    return PlanAccessInfo(
        allowed=False,
        paid_plan_required=True,
        plan_code=policy.plan_code,
        plan_label=policy.plan_label,
        message=policy.reason
        or (
            "Automatisk bankkobling (PSD2) krever en betalt plan i produksjon. "
            "På gratisplanen kan du fortsatt importere camt.053-kontoutskrifter, "
            "OCR/camt.054 og eksportere pain.001-betalingsfiler gratis."
        ),
    )


async def require_plan_access(
    db: AsyncSession, *, company: Company, now: datetime | None = None
) -> PlanAccessInfo:
    """Raise ``TestCompanyForbiddenError`` (409) or ``OpenBankingPlanRequiredError`` (403)."""
    require_non_test_company(company, feature="Automatisk bankkobling (PSD2)")
    access = await evaluate_plan_access(db, company=company, now=now)
    if not access.allowed:
        raise OpenBankingPlanRequiredError(
            access.message or "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement."
        )
    return access


# --- Pay-per-payment fee agreement & idempotent fee ledger ----------------------

PSD2_FEE_TERMS_VERSION = "psd2-fees-2026-12"
_VAT_MULTIPLIER = Decimal("1.25")


def _fmt_nb_kroner(amount: Decimal, *, decimals_for_whole: bool = True) -> str:
    quantized = amount.quantize(ORE, rounding=ROUND_HALF_UP)
    if not decimals_for_whole and quantized == quantized.to_integral_value():
        return f"{int(quantized)} kr"
    return f"{quantized:.2f}".replace(".", ",") + " kr"


def _normalise_billing_email(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if (
        len(cleaned) > 320
        or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        or "@" not in cleaned
    ):
        raise InvalidOpenBankingRequestError("Ugyldig e-postadresse for fakturering.")
    local, _, domain = cleaned.partition("@")
    if (
        not local
        or not domain
        or "." not in domain
        or domain.startswith(".")
        or domain.endswith(".")
    ):
        raise InvalidOpenBankingRequestError("Ugyldig e-postadresse for fakturering.")
    return cleaned


async def get_payment_fee_status(
    db: AsyncSession,
    *,
    company: Company,
    limit: int = 50,
) -> PaymentFeeStatus:
    """Return the active PSD2 fee schedule, company consent state, and accrued unbilled fees."""
    settings = get_settings()
    domestic_fee = settings.ztl_domestic_payment_fee_nok.quantize(ORE, rounding=ROUND_HALF_UP)
    payroll_fee = settings.ztl_payroll_payment_fee_nok.quantize(ORE, rounding=ROUND_HALF_UP)
    international_fee = settings.ztl_international_payment_fee_nok.quantize(
        ORE, rounding=ROUND_HALF_UP
    )
    threshold = settings.ztl_fee_billing_threshold_nok.quantize(ORE, rounding=ROUND_HALF_UP)

    agreement = await db.scalar(
        select(BankPaymentFeeAgreement).where(BankPaymentFeeAgreement.company_id == company.id)
    )
    accepted_current = bool(
        agreement is not None
        and agreement.accepted
        and agreement.terms_version == PSD2_FEE_TERMS_VERSION
    )
    needs_reacceptance = bool(
        agreement is not None
        and agreement.accepted
        and agreement.terms_version != PSD2_FEE_TERMS_VERSION
    )

    unbilled_rows = (
        await db.execute(
            select(
                BankPaymentFeeEntry.kind,
                func.count(BankPaymentFeeEntry.id),
                func.coalesce(func.sum(BankPaymentFeeEntry.unit_price_excl_vat), 0),
            )
            .where(
                BankPaymentFeeEntry.company_id == company.id,
                BankPaymentFeeEntry.invoiced_at.is_(None),
            )
            .group_by(BankPaymentFeeEntry.kind)
        )
    ).all()

    unbilled_total = ZERO
    unbilled_domestic = 0
    unbilled_payroll = 0
    unbilled_international = 0
    for kind_val, count_val, sum_val in unbilled_rows:
        cnt = int(count_val or 0)
        subtotal = Decimal(str(sum_val or "0")).quantize(ORE, rounding=ROUND_HALF_UP)
        unbilled_total += subtotal
        if kind_val == BankPaymentKind.DOMESTIC.value:
            unbilled_domestic = cnt
        elif kind_val == BankPaymentKind.PAYROLL.value:
            unbilled_payroll = cnt
        elif kind_val == BankPaymentKind.CROSS_BORDER.value:
            unbilled_international = cnt

    unbilled_total = unbilled_total.quantize(ORE, rounding=ROUND_HALF_UP)
    unbilled_incl_vat = (unbilled_total * _VAT_MULTIPLIER).quantize(ORE, rounding=ROUND_HALF_UP)
    remaining = max(ZERO, (threshold - unbilled_total).quantize(ORE, rounding=ROUND_HALF_UP))
    threshold_reached = unbilled_total >= threshold

    billed_raw = await db.scalar(
        select(func.coalesce(func.sum(BankPaymentFeeEntry.unit_price_excl_vat), 0)).where(
            BankPaymentFeeEntry.company_id == company.id,
            BankPaymentFeeEntry.invoiced_at.is_not(None),
        )
    )
    billed_total = Decimal(str(billed_raw or "0")).quantize(ORE, rounding=ROUND_HALF_UP)

    clamped_limit = max(0, min(int(limit), 200))
    recent_entries: tuple[BankPaymentFeeEntry, ...] = ()
    if clamped_limit > 0:
        recent_entries = tuple(
            await db.scalars(
                select(BankPaymentFeeEntry)
                .where(BankPaymentFeeEntry.company_id == company.id)
                .order_by(BankPaymentFeeEntry.occurred_at.desc(), BankPaymentFeeEntry.id.desc())
                .limit(clamped_limit)
            )
        )

    return PaymentFeeStatus(
        domestic_fee_nok=domestic_fee,
        payroll_fee_nok=payroll_fee,
        international_fee_nok=international_fee,
        billing_threshold_nok=threshold,
        terms_version=PSD2_FEE_TERMS_VERSION,
        fee_agreement_required=settings.ztl_fee_agreement_required,
        accepted=accepted_current,
        accepted_at=agreement.accepted_at if agreement is not None else None,
        accepted_terms_version=agreement.terms_version if agreement is not None else None,
        billing_email=agreement.billing_email if agreement is not None else None,
        needs_reacceptance=needs_reacceptance,
        unbilled_total_excl_vat=unbilled_total,
        unbilled_total_incl_vat=unbilled_incl_vat,
        unbilled_domestic_count=unbilled_domestic,
        unbilled_payroll_count=unbilled_payroll,
        unbilled_international_count=unbilled_international,
        remaining_to_threshold_nok=remaining,
        threshold_reached=threshold_reached,
        billed_total_excl_vat=billed_total,
        recent_entries=recent_entries,
    )


async def accept_payment_fee_agreement(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    terms_version: str,
    billing_email: str | None = None,
    now: datetime | None = None,
) -> PaymentFeeStatus:
    """Record explicit human billing consent for pay-per-payment PSD2 transaction fees."""
    await require_plan_access(db, company=company, now=now)
    cleaned_version = terms_version.strip()
    if cleaned_version != PSD2_FEE_TERMS_VERSION:
        raise InvalidOpenBankingRequestError(
            "Ugyldig eller utdatert versjon av gebyrvilkårene. "
            "Last siden på nytt og godta gjeldende priser."
        )
    cleaned_email = _normalise_billing_email(billing_email)

    require_non_test_company(company, feature="PSD2-betalinger via bankkobling")
    settings = get_settings()
    ref_now = as_utc(now or utc_now())
    stmt = (
        select(BankPaymentFeeAgreement)
        .where(BankPaymentFeeAgreement.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    agreement = await db.scalar(stmt)
    if agreement is None:
        try:
            async with db.begin_nested():
                db.add(BankPaymentFeeAgreement(company_id=company.id, created_at=ref_now))
                await db.flush()
        except IntegrityError:
            pass
        agreement = await db.scalar(stmt)
        assert agreement is not None  # noqa: S101

    agreement.accepted = True
    agreement.accepted_at = ref_now
    agreement.accepted_by_user_id = user_id
    agreement.terms_version = PSD2_FEE_TERMS_VERSION
    agreement.domestic_fee_nok = settings.ztl_domestic_payment_fee_nok.quantize(
        ORE, rounding=ROUND_HALF_UP
    )
    agreement.payroll_fee_nok = settings.ztl_payroll_payment_fee_nok.quantize(
        ORE, rounding=ROUND_HALF_UP
    )
    agreement.international_fee_nok = settings.ztl_international_payment_fee_nok.quantize(
        ORE, rounding=ROUND_HALF_UP
    )
    agreement.billing_threshold_nok = settings.ztl_fee_billing_threshold_nok.quantize(
        ORE, rounding=ROUND_HALF_UP
    )
    if billing_email is not None:
        agreement.billing_email = cleaned_email
    agreement.revoked_at = None
    agreement.updated_at = ref_now
    await db.flush()
    return await get_payment_fee_status(db, company=company)


async def revoke_payment_fee_agreement(
    db: AsyncSession,
    *,
    company: Company,
    now: datetime | None = None,
) -> PaymentFeeStatus:
    """Revoke the company's PSD2 payment fee agreement (blocks future outgoing payments)."""
    ref_now = as_utc(now or utc_now())
    agreement = await db.scalar(
        select(BankPaymentFeeAgreement)
        .where(BankPaymentFeeAgreement.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if agreement is not None:
        agreement.accepted = False
        agreement.revoked_at = ref_now
        agreement.updated_at = ref_now
        await db.flush()
    return await get_payment_fee_status(db, company=company)


async def require_payment_fee_agreement(db: AsyncSession, *, company: Company) -> None:
    """Raise :class:`OpenBankingFeeAgreementRequiredError` (403) unless fee consent is active."""
    require_non_test_company(company, feature="PSD2-betalinger via bankkobling")
    settings = get_settings()
    if not settings.ztl_fee_agreement_required:
        return
    agreement = await db.scalar(
        select(BankPaymentFeeAgreement).where(BankPaymentFeeAgreement.company_id == company.id)
    )
    if (
        agreement is not None
        and agreement.accepted
        and agreement.terms_version == PSD2_FEE_TERMS_VERSION
    ):
        return
    dom = _fmt_nb_kroner(settings.ztl_domestic_payment_fee_nok, decimals_for_whole=True)
    pay = _fmt_nb_kroner(settings.ztl_payroll_payment_fee_nok, decimals_for_whole=True)
    intl = _fmt_nb_kroner(settings.ztl_international_payment_fee_nok, decimals_for_whole=False)
    thr = _fmt_nb_kroner(settings.ztl_fee_billing_threshold_nok, decimals_for_whole=False)
    raise OpenBankingFeeAgreementRequiredError(
        f"Du må godta prisene for bankbetalinger før du kan sende eller godkjenne "
        f"utgående betalinger via PSD2: {dom} per innenlands betaling, {pay} per "
        f"innenlands lønnstransaksjon og {intl} for utenlandsbetaling (eks. mva), "
        f"fakturert månedlig når samlet beløp når {thr}."
    )


async def record_completed_payment_fees(
    db: AsyncSession,
    instruction: BankPaymentInstruction,
    *,
    occurred_at: datetime | None = None,
) -> int:
    """Idempotently record fee ledger entries for completed PSD2 transactions.

    - Domestic payment (``Completed``): 1 entry at ``ztl_domestic_payment_fee_nok`` (2.50 kr).
    - International payment (``Completed``): 1 entry at ``ztl_international_payment_fee_nok``
      (0.00 kr) for transparent reporting.
    - Payroll: 1 entry at ``ztl_payroll_payment_fee_nok`` (5.00 kr) per employee salary
      transaction in ``payroll_transactions_json`` with ``status == "Completed"`` (fallback
      to 1 entry if ``instruction.status == "Completed"`` and transaction details are empty).
    - Never records fees for ``Unsigned``, ``PartlySigned``, ``InProgress``, ``Pending``,
      ``Cancelled``, ``Rejected``, or ``Failed`` transactions.
    """
    settings = get_settings()
    fallback_ts = as_utc(occurred_at or instruction.last_status_at or utc_now())
    candidates: list[tuple[str, str, Decimal, datetime]] = []

    if instruction.kind == BankPaymentKind.DOMESTIC.value:
        if instruction.status == "Completed":
            ref_id = (instruction.external_payment_id or instruction.end_to_end_id).strip()
            candidates.append(
                (
                    f"pay:{ref_id}"[:128],
                    BankPaymentKind.DOMESTIC.value,
                    settings.ztl_domestic_payment_fee_nok.quantize(ORE, rounding=ROUND_HALF_UP),
                    fallback_ts,
                )
            )
    elif instruction.kind == BankPaymentKind.CROSS_BORDER.value:
        if instruction.status == "Completed":
            ref_id = (instruction.external_payment_id or instruction.end_to_end_id).strip()
            candidates.append(
                (
                    f"fx:{ref_id}"[:128],
                    BankPaymentKind.CROSS_BORDER.value,
                    settings.ztl_international_payment_fee_nok.quantize(
                        ORE, rounding=ROUND_HALF_UP
                    ),
                    fallback_ts,
                )
            )
    elif instruction.kind == BankPaymentKind.PAYROLL.value:
        payroll_price = settings.ztl_payroll_payment_fee_nok.quantize(ORE, rounding=ROUND_HALF_UP)
        base_id = (instruction.external_payment_id or str(instruction.id)).strip()
        txs = instruction.payroll_transactions_json or []
        if txs:
            for idx, entry in enumerate(txs):
                if str(entry.get("status") or "").strip() != "Completed":
                    continue
                e2e = str(entry.get("endToEndId") or f"item-{idx + 1}").strip()
                entry_ts = ztl._parse_datetime(entry.get("timestamp"))
                candidates.append(
                    (
                        f"payroll:{base_id}:{e2e}"[:128],
                        BankPaymentKind.PAYROLL.value,
                        payroll_price,
                        as_utc(entry_ts or fallback_ts),
                    )
                )
        elif instruction.status == "Completed":
            candidates.append(
                (
                    f"payroll:{base_id}:{instruction.end_to_end_id}"[:128],
                    BankPaymentKind.PAYROLL.value,
                    payroll_price,
                    fallback_ts,
                )
            )

    if not candidates:
        return 0

    # Deduplicate within the candidate list itself in case a provider echoes duplicate e2e IDs.
    deduped: list[tuple[str, str, Decimal, datetime]] = []
    seen_refs: set[str] = set()
    for item in candidates:
        if item[0] not in seen_refs:
            seen_refs.add(item[0])
            deduped.append(item)

    existing_refs = set(
        await db.scalars(
            select(BankPaymentFeeEntry.transaction_ref).where(
                BankPaymentFeeEntry.company_id == instruction.company_id,
                BankPaymentFeeEntry.transaction_ref.in_(list(seen_refs)),
            )
        )
    )

    inserted = 0
    now_ts = utc_now()
    for tx_ref, kind_val, unit_price, entry_occurred_at in deduped:
        if tx_ref in existing_refs:
            continue
        try:
            async with db.begin_nested():
                db.add(
                    BankPaymentFeeEntry(
                        company_id=instruction.company_id,
                        instruction_id=instruction.id,
                        transaction_ref=tx_ref,
                        kind=kind_val,
                        unit_price_excl_vat=unit_price,
                        currency="NOK",
                        occurred_at=entry_occurred_at,
                        created_at=now_ts,
                    )
                )
                await db.flush()
            inserted += 1
        except IntegrityError:
            # Concurrent webhook + status poll raced on (company_id, transaction_ref).
            continue
    return inserted
