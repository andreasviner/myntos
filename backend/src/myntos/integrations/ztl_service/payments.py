"""Outgoing domestic & cross-border/FX payment initiation and batch handoff."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import (
    datetime,
    time,
    timedelta,
)

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
    OpenBankingOcrNotSupportedError,
    OpenBankingOnboardingRequiredError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.pain001_guards import (
    batch_was_exported_as_pain001,
    find_batch_active_psd2_instructions,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import PayrollRun
from myntos.domain.mva.models import MvaFiling
from myntos.integrations import ztl
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
)

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    InitiatePaymentsResult,
    PaymentLineInput,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from ._guards import (
    find_active_batch_item_payment as _find_active_batch_item_payment,
)
from ._guards import (
    find_active_mva_filing_payment as _find_active_mva_filing_payment,
)
from ._guards import (
    find_active_payroll_payment as _find_active_payroll_payment,
)
from ._guards import (
    find_active_supplier_invoice_payment as _find_active_supplier_invoice_payment,
)
from ._guards import (
    normalize_creditor_account_key as _normalize_creditor_account_key,
)
from ._guards import (
    raise_payroll_conflict as _raise_payroll_conflict,
)
from ._guards import (
    raise_supplier_invoice_conflict as _raise_supplier_invoice_conflict,
)
from ._payloads import (
    _build_creditor_cross_border_address as _build_creditor_cross_border_address,
)
from ._payloads import (
    _build_cross_border_payload as _build_cross_border_payload,
)
from ._payloads import (
    _build_debtor_cross_border_address as _build_debtor_cross_border_address,
)
from ._payloads import (
    _build_domestic_payload as _build_domestic_payload,
)
from ._payloads import (
    _is_cross_border as _is_cross_border,
)
from ._payloads import (
    _normalise_payment_account as _normalise_payment_account,
)
from ._payloads import (
    _validate_line_basic as _validate_line_basic,
)
from .consents import get_connected_account
from .gating import (
    require_payment_fee_agreement,
    require_plan_access,
)
from .onboarding import get_onboarding_capabilities
from .sync import _bank_constraints_for_consent
from .timing import evaluate_cross_border_timing

# --- Outgoing Payments, Baskets & Payroll (Tests #4, #9-35) ---------------------


async def _resolve_active_consent_and_account(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
) -> tuple[BankConsent, BankConnectedAccount]:
    """Resolve an active (VALID) ZTL consent and source account, or raise 409 (Test #4)."""
    if connected_account_id is not None:
        acct = await get_connected_account(
            db, company=company, connected_account_id=connected_account_id
        )
        consent = acct.consent
        if (
            consent is None
            or not consent.external_consent_id
            or consent.status not in ACTIVE_CONSENT_STATUSES
        ):
            raise OpenBankingConsentRequiredError(
                "Du mangler et aktivt banksamtykke for valgt konto. "
                "Opprett nytt samtykke med BankID for å fortsette."
            )
        return consent, acct

    query = (
        select(BankConnectedAccount)
        .join(BankConsent, BankConnectedAccount.consent_id == BankConsent.id)
        .where(
            BankConnectedAccount.company_id == company.id,
            BankConsent.company_id == company.id,
            BankConsent.provider == OpenBankingProviderCode.ZTL.value,
            BankConsent.status.in_(tuple(ACTIVE_CONSENT_STATUSES)),
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
        .order_by(BankConnectedAccount.id.asc())
    )
    if consent_id is not None:
        query = query.where(BankConsent.id == consent_id)
    acct_row: BankConnectedAccount | None = await db.scalar(query.limit(1))
    if acct_row is None or acct_row.consent is None:
        raise OpenBankingConsentRequiredError(
            "Du mangler et aktivt banksamtykke (PSD2). "
            "Opprett samtykke med BankID før du starter en betaling."
        )
    return acct_row.consent, acct_row


async def _require_pis_onboarding(db: AsyncSession, *, company: Company) -> None:
    """Block outgoing payment initiation when the company has only read-only AIS access."""
    caps = await get_onboarding_capabilities(db, company=company)
    if caps.ais_ready and not caps.payments_enabled:
        raise OpenBankingOnboardingRequiredError(
            "Selskapet bruker «Kun kontoinformasjon (AIS)» (kun lesetilgang). "
            "Aktiver direkte betalinger under Innstillinger → Tilkoblinger → "
            "Bankintegrasjon for å sende direkte bankbetalinger."
        )


async def _reverify_line_before_send(
    db: AsyncSession,
    *,
    company_id: int,
    item: PaymentLineInput,
    payment_batch_id: int | None,
    exclude_instruction_id: int | None,
    locked_invoices: dict[int, SupplierInvoice],
    skip_existing_batch_items: bool,
) -> bool:
    """Re-acquire row locks and re-check duplicate guards immediately before calling ZTL.

    Because each accepted line commits immediately so bank-created payments are
    never rolled back, prior row locks are released after line 1. Re-acquiring
    locks per line prevents concurrent double-clicks or channel races from
    creating duplicate payments at ZTL.

    Returns ``True`` when the line should be skipped (already sent/uncertain
    for this batch item during an idempotent batch retry), ``False`` when safe
    to send.
    """
    if payment_batch_id is not None:
        await db.execute(
            select(PaymentBatch.id)
            .where(PaymentBatch.id == payment_batch_id, PaymentBatch.company_id == company_id)
            .with_for_update()
        )
    if item.payment_batch_item_id is not None:
        existing_item = await _find_active_batch_item_payment(
            db,
            company_id=company_id,
            payment_batch_item_id=item.payment_batch_item_id,
            exclude_instruction_id=exclude_instruction_id,
        )
        if existing_item is not None:
            if skip_existing_batch_items:
                return True
            raise OpenBankingConflictError(
                "Betalingslinjen har allerede en aktiv eller ukjent PSD2-betaling "
                f"(status: {existing_item.status})."
            )
    if item.supplier_invoice_id is not None:
        await db.execute(
            select(SupplierInvoice.id)
            .where(
                SupplierInvoice.id == item.supplier_invoice_id,
                SupplierInvoice.company_id == company_id,
            )
            .with_for_update()
        )
        owned_inv = locked_invoices[item.supplier_invoice_id]
        existing_payment = await _find_active_supplier_invoice_payment(
            db,
            company_id=company_id,
            supplier_invoice_id=owned_inv.id,
            exclude_instruction_id=exclude_instruction_id,
            exclude_batch_id=payment_batch_id,
            invoice_total=owned_inv.gross_amount,
            requested_amount=item.amount,
        )
        if existing_payment is not None:
            _raise_supplier_invoice_conflict(
                existing_payment, invoice_number=owned_inv.invoice_number
            )
    if item.mva_filing_id is not None:
        await db.execute(
            select(MvaFiling.id)
            .where(MvaFiling.id == item.mva_filing_id, MvaFiling.company_id == company_id)
            .with_for_update()
        )
        existing_mva = await _find_active_mva_filing_payment(
            db,
            company_id=company_id,
            mva_filing_id=item.mva_filing_id,
            exclude_instruction_id=exclude_instruction_id,
        )
        if existing_mva is not None:
            raise OpenBankingConflictError(
                "Mva-meldingen har allerede en aktiv eller fullført bankbetaling "
                f"(status: {existing_mva.status}). "
                "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
            )
    if item.payroll_run_id is not None:
        await db.execute(
            select(PayrollRun.id)
            .where(PayrollRun.id == item.payroll_run_id, PayrollRun.company_id == company_id)
            .with_for_update()
        )
        norm_purpose = (item.purpose_code or "SALA").strip().upper()
        norm_acct = _normalize_creditor_account_key(item.creditor_account)
        existing_pr = await _find_active_payroll_payment(
            db,
            company_id=company_id,
            payroll_run_id=item.payroll_run_id,
            purpose_code=norm_purpose,
            creditor_account=norm_acct or None if norm_purpose != "TAXS" else None,
            exclude_instruction_id=exclude_instruction_id,
            exclude_batch_id=payment_batch_id,
        )
        if existing_pr is not None:
            _raise_payroll_conflict(existing_pr, is_tax=(norm_purpose == "TAXS"))
    return False


async def initiate_payments(
    db: AsyncSession,
    *,
    company: Company,
    items: Sequence[PaymentLineInput],
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    payment_batch_id: int | None = None,
    user_id: int | None = None,
    exclude_instruction_id: int | None = None,
    skip_existing_batch_items: bool = False,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePaymentsResult:
    """Create one or more live PSD2 domestic / cross-border payments via ZTL V2.

    Covers ZTL Acceptance Tests #4, #9-10, #15, #17-21, #29-30, #32-33, #35:
    - Refuses with 409 ``open_banking_consent_required`` when no active consent exists.
    - Checks bank ``maxBasketSize`` before sending multi-item baskets.
    - Rejects past due dates & invalid/missing account numbers cleanly.
    - For multi-item baskets, isolates per-item ZTL failures (e.g. KID on a
      non-OCR account) so remaining valid payments can still be approved.
    - Checks available balance for due-today (or tomorrow after 16:00) payments
      and returns an explicit balance warning when funds are insufficient.
    """
    await require_plan_access(db, company=company, now=now)
    await _require_pis_onboarding(db, company=company)
    await require_payment_fee_agreement(db, company=company)
    if not items:
        raise InvalidOpenBankingRequestError("Oppgi minst en betalingslinje.")

    consent, source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
    )
    bank_info, constraints = await _bank_constraints_for_consent(consent, client=client)

    # Check bank basket limit (Test #15).
    if len(items) > 1 and constraints is not None:
        max_basket = constraints.max_basket_size
        if max_basket <= 0 or len(items) > max_basket:
            bank_label = bank_info.name if bank_info else (consent.bic or "banken")
            raise InvalidOpenBankingRequestError(
                f"Kurven inneholder {len(items)} betalinger, men {bank_label} støtter maksimalt "
                f"{max_basket} betalinger per kurv. Del betalingene i mindre puljer."
            )

    local = oslo_now(now)
    today = local.date()
    warnings: list[str] = []
    item_meta: list[tuple[PaymentLineInput, bool, bool]] = []

    # Canonical lock order: PaymentBatch -> SupplierInvoice (ASC) -> MvaFiling (ASC) ->
    # PayrollRun (ASC), matching initiate_payments_from_batch and approve_payment_batch.
    if payment_batch_id is not None:
        await db.execute(
            select(PaymentBatch.id)
            .where(
                PaymentBatch.id == payment_batch_id,
                PaymentBatch.company_id == company.id,
            )
            .with_for_update()
        )

    # Validate all lines up front for past due dates, account format, and weekend closures
    # (Tests #19, #20, #21, #32, #33), plus company ownership of any linked records.
    supplier_inv_ids = sorted(
        {item.supplier_invoice_id for item in items if item.supplier_invoice_id is not None}
    )
    locked_invoices: dict[int, SupplierInvoice] = {}
    if supplier_inv_ids:
        inv_rows = list(
            await db.scalars(
                select(SupplierInvoice)
                .where(
                    SupplierInvoice.company_id == company.id,
                    SupplierInvoice.id.in_(supplier_inv_ids),
                )
                .order_by(SupplierInvoice.id.asc())
                .with_for_update()
            )
        )
        locked_invoices = {row.id: row for row in inv_rows}

    mva_filing_ids = sorted(
        {item.mva_filing_id for item in items if item.mva_filing_id is not None}
    )
    locked_mva_ids: set[int] = set()
    if mva_filing_ids:
        locked_mva_ids = set(
            await db.scalars(
                select(MvaFiling.id)
                .where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.id.in_(mva_filing_ids),
                )
                .order_by(MvaFiling.id.asc())
                .with_for_update()
            )
        )

    payroll_run_ids = sorted(
        {item.payroll_run_id for item in items if item.payroll_run_id is not None}
    )
    locked_payroll_ids: set[int] = set()
    if payroll_run_ids:
        locked_payroll_ids = set(
            await db.scalars(
                select(PayrollRun.id)
                .where(
                    PayrollRun.company_id == company.id,
                    PayrollRun.id.in_(payroll_run_ids),
                )
                .order_by(PayrollRun.id.asc())
                .with_for_update()
            )
        )

    seen_supplier_invoice_ids: set[int] = set()
    seen_mva_filing_ids: set[int] = set()
    seen_payroll_tax_runs: set[int] = set()
    seen_payroll_salary_keys: set[tuple[int, str]] = set()
    for item in items:
        if item.supplier_invoice_id is not None:
            owned_inv = locked_invoices.get(item.supplier_invoice_id)
            if owned_inv is None:
                raise OpenBankingNotFoundError(
                    "Fant ikke leverandørfakturaen som betalingen peker på."
                )
            if item.supplier_invoice_id in seen_supplier_invoice_ids:
                raise OpenBankingConflictError(
                    f"Leverandørfaktura {owned_inv.invoice_number} er oppgitt flere ganger "
                    "i samme betalingsforespørsel."
                )
            seen_supplier_invoice_ids.add(item.supplier_invoice_id)
            try:
                await attestering_service.assert_supplier_invoice_approved_for_payment(
                    db,
                    company,
                    owned_inv,
                    payment_account=item.creditor_account,
                )
            except ApprovalRequiredBeforePaymentError as err:
                raise OpenBankingConflictError(str(err)) from err
            existing_payment = await _find_active_supplier_invoice_payment(
                db,
                company_id=company.id,
                supplier_invoice_id=owned_inv.id,
                exclude_instruction_id=exclude_instruction_id,
                exclude_batch_id=payment_batch_id,
                invoice_total=owned_inv.gross_amount,
                requested_amount=item.amount,
            )
            if existing_payment is not None:
                _raise_supplier_invoice_conflict(
                    existing_payment, invoice_number=owned_inv.invoice_number
                )
        if item.mva_filing_id is not None:
            if item.mva_filing_id not in locked_mva_ids:
                raise OpenBankingNotFoundError("Fant ikke mva-meldingen som betalingen peker på.")
            if item.mva_filing_id in seen_mva_filing_ids:
                raise OpenBankingConflictError(
                    "Mva-meldingen er oppgitt flere ganger i samme betalingsforespørsel."
                )
            seen_mva_filing_ids.add(item.mva_filing_id)
            existing_mva_payment = await _find_active_mva_filing_payment(
                db,
                company_id=company.id,
                mva_filing_id=item.mva_filing_id,
                exclude_instruction_id=exclude_instruction_id,
            )
            if existing_mva_payment is not None:
                raise OpenBankingConflictError(
                    "Mva-meldingen har allerede en aktiv eller fullført bankbetaling "
                    f"(status: {existing_mva_payment.status}). "
                    "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
                )
        if item.payroll_run_id is not None:
            if item.payroll_run_id not in locked_payroll_ids:
                raise OpenBankingNotFoundError("Fant ikke lønnskjøringen som betalingen peker på.")
            norm_purpose = (item.purpose_code or "SALA").strip().upper()
            if norm_purpose == "TAXS":
                if item.payroll_run_id in seen_payroll_tax_runs:
                    raise OpenBankingConflictError(
                        "Forskuddstrekk for denne lønnskjøringen er oppgitt flere ganger "
                        "i samme betalingsforespørsel."
                    )
                seen_payroll_tax_runs.add(item.payroll_run_id)
                existing_tax_payment = await _find_active_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=item.payroll_run_id,
                    purpose_code="TAXS",
                    exclude_instruction_id=exclude_instruction_id,
                    exclude_batch_id=payment_batch_id,
                )
                if existing_tax_payment is not None:
                    _raise_payroll_conflict(existing_tax_payment, is_tax=True)
            else:
                norm_acct = _normalize_creditor_account_key(item.creditor_account)
                sal_key = (item.payroll_run_id, norm_acct)
                if norm_acct and sal_key in seen_payroll_salary_keys:
                    raise OpenBankingConflictError(
                        "Lønnsutbetaling til samme mottaker i denne lønnskjøringen er oppgitt "
                        "flere ganger i samme betalingsforespørsel."
                    )
                if norm_acct:
                    seen_payroll_salary_keys.add(sal_key)
                existing_salary_payment = await _find_active_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=item.payroll_run_id,
                    purpose_code=norm_purpose,
                    creditor_account=norm_acct or None,
                    exclude_instruction_id=exclude_instruction_id,
                    exclude_batch_id=payment_batch_id,
                )
                if existing_salary_payment is not None:
                    _raise_payroll_conflict(existing_salary_payment, is_tax=False)
        cross_border = _validate_line_basic(
            item,
            company=company,
            consent=consent,
            source_acct=source_acct,
            constraints=constraints,
            today=today,
        )
        is_forward = False
        if cross_border:
            is_forward, fx_notices = evaluate_cross_border_timing(item.due_date, now=now)
            for msg in fx_notices:
                if msg not in warnings:
                    warnings.append(msg)
        item_meta.append((item, cross_border, is_forward))

    # Best-effort live available balance check (Test #35).
    available_balance = source_acct.available_balance
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id or "",
            account_id=source_acct.external_account_id,
            psu=psu,
        )
        if bal.available_amount is not None:
            available_balance = bal.available_amount
            source_acct.available_balance = bal.available_amount
            source_acct.booked_balance = bal.booked_amount
            source_acct.balance_currency = bal.available_currency or source_acct.currency
            source_acct.balance_fetched_at = utc_now()
    except Exception:
        logger.debug("Pre-payment balance check skipped for connected account %s", source_acct.id)

    basket_group_id = f"BKT-{uuid.uuid4().hex[:12].upper()}" if len(items) > 1 else None
    is_basket = len(items) > 1
    created_rows: list[BankPaymentInstruction] = []
    succeeded = 0
    failed = 0
    total_immediate_cost = ZERO
    needs_balance_check = any(
        item.due_date == today
        or (item.due_date == today + timedelta(days=1) and local.time() >= time(16, 0))
        for item, _, _ in item_meta
    )

    for item, cross_border, is_forward in item_meta:
        should_skip = await _reverify_line_before_send(
            db,
            company_id=company.id,
            item=item,
            payment_batch_id=payment_batch_id,
            exclude_instruction_id=exclude_instruction_id,
            locked_invoices=locked_invoices,
            skip_existing_batch_items=skip_existing_batch_items,
        )
        if should_skip:
            continue

        e2e = (item.end_to_end_id or f"MYN-{uuid.uuid4().hex[:16].upper()}")[:35]
        now_ts = utc_now()
        effective_kid = item.kid
        effective_message = item.message
        try:
            if cross_border:
                payload = _build_cross_border_payload(
                    company=company,
                    consent=consent,
                    source_acct=source_acct,
                    item=item,
                    end_to_end_id=e2e,
                )
                res = await client.create_cross_border_payment(
                    consent_id=consent.external_consent_id or "",
                    psu=psu,
                    payload=payload,
                )
            else:
                payload = _build_domestic_payload(
                    company=company,
                    consent=consent,
                    source_acct=source_acct,
                    item=item,
                    end_to_end_id=e2e,
                )
                try:
                    res = await client.create_domestic_payment(
                        consent_id=consent.external_consent_id or "",
                        psu=psu,
                        payload=payload,
                    )
                except OpenBankingOcrNotSupportedError as ocr_err:
                    # Only fall back automatically for supplier invoices when
                    # ZTL/bank explicitly reports that the recipient account has
                    # no Nets OCR agreement (never for MVA/tax claims or generic
                    # wrong-KID errors on OCR-enabled accounts). No money moves
                    # here: the user still reviews the warning and approves via
                    # BankID in the next step.
                    if (
                        item.kid
                        and item.ocr_fallback_message
                        and item.supplier_invoice_id is not None
                        and ztl.is_missing_ocr_agreement_error(ocr_err)
                    ):
                        max_len = (
                            constraints.max_unstructured_remittance_length
                            if constraints is not None
                            and constraints.max_unstructured_remittance_length > 0
                            else 140
                        )
                        fallback_text = item.ocr_fallback_message.strip()[:max_len] or "Faktura"
                        fallback_item = replace(item, kid=None, message=fallback_text)
                        fallback_payload = _build_domestic_payload(
                            company=company,
                            consent=consent,
                            source_acct=source_acct,
                            item=fallback_item,
                            end_to_end_id=e2e,
                        )
                        res = await client.create_domestic_payment(
                            consent_id=consent.external_consent_id or "",
                            psu=psu,
                            payload=fallback_payload,
                        )
                        effective_kid = None
                        effective_message = fallback_text
                        warnings.append(
                            f"Mottakerkontoen til {item.creditor_name.strip()} mangler OCR-avtale "
                            f"for KID ({item.kid.strip()}). Betalingen er i stedet klargjort med "
                            f"betalingsmelding «{fallback_text}». Kontroller før du godkjenner "
                            "med BankID."
                        )
                    else:
                        raise

            cost_for_balance = res.cost_amount if res.cost_amount is not None else item.amount
            if item.due_date == today or (
                item.due_date == today + timedelta(days=1) and local.time() >= time(16, 0)
            ):
                total_immediate_cost += cost_for_balance

            row = BankPaymentInstruction(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=(
                    BankPaymentKind.CROSS_BORDER.value
                    if cross_border
                    else BankPaymentKind.DOMESTIC.value
                ),
                basket_group_id=basket_group_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=item.payment_batch_item_id,
                supplier_invoice_id=item.supplier_invoice_id,
                mva_filing_id=item.mva_filing_id,
                payroll_run_id=item.payroll_run_id,
                consent_id=consent.id,
                connected_account_id=source_acct.id,
                external_payment_id=res.payment_id[:128],
                end_to_end_id=e2e,
                source_account=_cut(
                    source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
                )
                or "",
                source_currency=source_acct.currency,
                creditor_name=item.creditor_name.strip()[:140],
                creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
                creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
                creditor_country=item.creditor_country.strip().upper()[:2],
                amount=item.amount.quantize(ORE),
                currency=item.currency.strip().upper()[:3],
                due_date=item.due_date,
                remittance_type=(
                    "cross_border" if cross_border else ("ocr" if effective_kid else "message")
                ),
                kid=effective_kid.strip()[:25] if effective_kid else None,
                message=effective_message.strip()[:255] if effective_message else None,
                purpose_code=(item.purpose_code or "SUPP")[:8],
                cost_amount=res.cost_amount,
                cost_currency=res.cost_currency,
                exchange_rate=res.exchange_rate,
                quote_expires_at=res.quote_expires_at,
                is_forward=is_forward,
                status=res.payment_status.status[:32],
                status_reason=res.payment_status.status_reason,
                status_reason_text=res.payment_status.status_reason_text,
                last_ztl_request_id=res.ztl_request_id,
                last_status_at=res.payment_status.timestamp or now_ts,
                created_by_user_id=user_id,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(row)
            # Commit immediately once ZTL has accepted this payment so a mid-batch
            # failure on a later item can never roll back and lose track of payments
            # already created at the bank.
            await db.commit()
            created_rows.append(row)
            succeeded += 1
        except (InvalidOpenBankingRequestError, OpenBankingConflictError) as err:
            if not is_basket:
                raise
            # Partial basket resilience (Test #18): record the faulty item with its error message
            # so the remaining valid transactions can still be approved cleanly.
            failed += 1
            row = BankPaymentInstruction(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=(
                    BankPaymentKind.CROSS_BORDER.value
                    if cross_border
                    else BankPaymentKind.DOMESTIC.value
                ),
                basket_group_id=basket_group_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=item.payment_batch_item_id,
                supplier_invoice_id=item.supplier_invoice_id,
                mva_filing_id=item.mva_filing_id,
                payroll_run_id=item.payroll_run_id,
                consent_id=consent.id,
                connected_account_id=source_acct.id,
                end_to_end_id=e2e,
                source_account=_cut(
                    source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
                )
                or "",
                source_currency=source_acct.currency,
                creditor_name=item.creditor_name.strip()[:140],
                creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
                creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
                creditor_country=item.creditor_country.strip().upper()[:2],
                amount=item.amount.quantize(ORE),
                currency=item.currency.strip().upper()[:3],
                due_date=item.due_date,
                remittance_type=(
                    "cross_border" if cross_border else ("ocr" if item.kid else "message")
                ),
                kid=item.kid.strip()[:25] if item.kid else None,
                message=item.message.strip()[:255] if item.message else None,
                purpose_code=(item.purpose_code or "SUPP")[:8],
                is_forward=is_forward,
                status="Failed",
                error_code=type(err).__name__[:64],
                error_detail=str(err)[:500],
                created_by_user_id=user_id,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(row)
            await db.commit()
            created_rows.append(row)
        except (httpx.HTTPError, OpenBankingRemoteError) as remote_err:
            # Persist an uncertain ("Unknown") instruction immediately when a
            # network timeout or transport error occurs toward ZTL so a retry
            # never double-creates VAT/manual or invoice lines that may have
            # already been accepted upstream.
            is_timeout = isinstance(remote_err, httpx.TimeoutException) or isinstance(
                remote_err.__cause__, httpx.TimeoutException
            )
            unknown_row = BankPaymentInstruction(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=(
                    BankPaymentKind.CROSS_BORDER.value
                    if cross_border
                    else BankPaymentKind.DOMESTIC.value
                ),
                basket_group_id=basket_group_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=item.payment_batch_item_id,
                supplier_invoice_id=item.supplier_invoice_id,
                mva_filing_id=item.mva_filing_id,
                payroll_run_id=item.payroll_run_id,
                consent_id=consent.id,
                connected_account_id=source_acct.id,
                external_payment_id=None,
                end_to_end_id=e2e,
                source_account=_cut(
                    source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
                )
                or "",
                source_currency=source_acct.currency,
                creditor_name=item.creditor_name.strip()[:140],
                creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
                creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
                creditor_country=item.creditor_country.strip().upper()[:2],
                amount=item.amount.quantize(ORE),
                currency=item.currency.strip().upper()[:3],
                due_date=item.due_date,
                remittance_type=(
                    "cross_border" if cross_border else ("ocr" if effective_kid else "message")
                ),
                kid=effective_kid.strip()[:25] if effective_kid else None,
                message=effective_message.strip()[:255] if effective_message else None,
                purpose_code=(item.purpose_code or "SUPP")[:8],
                is_forward=is_forward,
                status="Unknown",
                status_reason="NetworkTimeout" if is_timeout else "TransportError",
                error_code=type(remote_err).__name__[:64],
                error_detail=(
                    "Ukjent status etter nettverksfeil eller tidsavbrudd mot ZTL. "
                    "Kontroller nettbanken før du eventuelt oppretter betalingen på nytt."
                ),
                created_by_user_id=user_id,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(unknown_row)
            await db.commit()
            if isinstance(remote_err, OpenBankingRemoteError):
                raise
            raise OpenBankingRemoteError(
                "Fikk ikke kontakt med ZTL Payment under opprettelse av betaling. "
                "Betalingen er lagret med ukjent status; kontroller nettbanken før du prøver igjen."
            ) from remote_err

    if (
        needs_balance_check
        and available_balance is not None
        and total_immediate_cost > available_balance
    ):
        balance_warning = (
            f"Betalingsbeløpet ({total_immediate_cost:.2f} {source_acct.currency}) overstiger "
            f"disponibel saldo på konto ({available_balance:.2f} {source_acct.currency})."
        )
        warnings.append(balance_warning)
        for row in created_rows:
            if row.status != "Failed":
                row.insufficient_balance_warned = True
        await db.commit()

    await db.flush()
    return InitiatePaymentsResult(
        basket_group_id=basket_group_id,
        instructions=tuple(created_rows),
        warnings=tuple(warnings),
        succeeded_count=succeeded,
        failed_count=failed,
    )


async def initiate_payments_from_batch(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    confirm_channel_switch: bool = False,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePaymentsResult:
    """Send an approved Myntos ``PaymentBatch`` directly to ZTL V2 as live PSD2 payments.

    Safe to retry after mid-batch network failures: locks the batch, refuses
    already-exported ``pain.001`` batches unless ``confirm_channel_switch=True``,
    skips any batch lines that already have a live, completed, or ``Unknown``
    PSD2 instruction, and sends only the remaining unsent lines.
    """
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .options(selectinload(PaymentBatch.items))
        .with_for_update()
    )
    if batch is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsbunten for dette selskapet.")
    if batch.status == PaymentBatchStatus.UTKAST.value:
        raise OpenBankingConflictError(
            "Betalingsbunten må godkjennes i Myntos før den kan sendes direkte til banken via PSD2."
        )
    if batch.status in {PaymentBatchStatus.AVVIST.value, PaymentBatchStatus.BETALT.value}:
        raise OpenBankingConflictError(
            f"Betalingsbunten har status «{batch.status}» og kan ikke sendes via PSD2."
        )
    if batch_was_exported_as_pain001(batch) and not confirm_channel_switch:
        raise OpenBankingConflictError(
            "Betalingsbunten er allerede eksportert som pain.001-fil. Bekreft kanalbytte "
            "(confirm_channel_switch=true) hvis du likevel vil sende den via PSD2."
        )

    existing_instrs = await find_batch_active_psd2_instructions(
        db, company_id=company.id, batch_id=batch.id
    )
    existing_by_item_id: dict[int, BankPaymentInstruction] = {
        instr.payment_batch_item_id: instr
        for instr in existing_instrs
        if instr.payment_batch_item_id is not None
    }

    lines: list[PaymentLineInput] = []
    skipped_active = 0
    skipped_unknown = 0
    for item in batch.items:
        if item.status == PaymentItemStatus.BETALT.value:
            skipped_active += 1
            continue
        existing = existing_by_item_id.get(item.id)
        if existing is not None:
            if existing.status == "Unknown":
                skipped_unknown += 1
            else:
                skipped_active += 1
            continue
        lines.append(
            PaymentLineInput(
                creditor_name=item.creditor_name,
                creditor_account=item.creditor_account,
                amount=item.amount,
                due_date=item.due_date or batch.execution_date,
                currency=item.currency,
                creditor_country=item.creditor_country,
                creditor_bic=item.creditor_bic,
                kid=item.kid,
                message=item.remittance_info,
                purpose_code=(
                    "SALA"
                    if item.item_kind == "nettolonn"
                    else (
                        "TAXS"
                        if item.item_kind in ("forskuddstrekk", "skatt")
                        else ("VATX" if item.item_kind == "mva" else "SUPP")
                    )
                ),
                end_to_end_id=item.end_to_end_id,
                payment_batch_item_id=item.id,
                supplier_invoice_id=item.supplier_invoice_id,
                payroll_run_id=item.payroll_run_id,
            )
        )

    if not lines:
        raise OpenBankingConflictError(
            "Alle linjene i betalingsbunten er allerede sendt til banken "
            "(eller har ukjent status etter tidligere forsøk)."
        )

    res = await initiate_payments(
        db,
        company=company,
        items=lines,
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        payment_batch_id=batch.id,
        user_id=user_id,
        skip_existing_batch_items=True,
        now=now,
        client=client,
    )

    extra_warnings: list[str] = list(res.warnings)
    if skipped_unknown > 0:
        extra_warnings.append(
            f"{skipped_unknown} linje(r) i betalingsbunten har ukjent status etter tidligere "
            "nettverksfeil og ble hoppet over. Kontroller nettbanken for disse linjene."
        )
    if skipped_active > 0:
        extra_warnings.append(
            f"{skipped_active} linje(r) i betalingsbunten var allerede sendt til banken og "
            "ble hoppet over."
        )

    if res.succeeded_count > 0 or skipped_active > 0:
        locked_batch = await db.scalar(
            select(PaymentBatch)
            .where(PaymentBatch.id == batch.id, PaymentBatch.company_id == company.id)
            .with_for_update()
        )
        if locked_batch is not None and locked_batch.status in {
            PaymentBatchStatus.GODKJENT.value,
            PaymentBatchStatus.EKSPORTERT.value,
        }:
            locked_batch.status = PaymentBatchStatus.SENDT.value
            await db.flush()

    return InitiatePaymentsResult(
        basket_group_id=res.basket_group_id,
        instructions=res.instructions,
        warnings=tuple(extra_warnings),
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
    )
