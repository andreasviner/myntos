"""Outgoing domestic & cross-border/FX payment initiation and batch handoff."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import (
    datetime,
    time,
    timedelta,
)
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.db.session import release_db_before_io, run_uninterruptible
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
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import ztl
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
    ZtlPaymentCreation,
)

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    InitiatePaymentsResult,
    PaymentLineInput,
    PostIoVerify,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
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
    _normalise_payment_account as _normalise_payment_account,
)
from ._payloads import (
    _validate_line_basic as _validate_line_basic,
)
from ._payment_reservation import (
    cancel_payment_reservation,
    finalize_payment_reservation_success,
    mark_payment_reservation_failed,
    mark_payment_reservation_unknown,
    persist_post_http_recovery,
    reserve_payment_line,
    validate_payment_lines,
)
from .consents import get_connected_account
from .gating import (
    require_payment_fee_agreement,
    require_plan_access,
)
from .onboarding import get_onboarding_capabilities
from .sync import _bank_constraints_for_consent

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
    confirm_channel_switch: bool = False,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePaymentsResult:
    """Create one or more live PSD2 domestic / cross-border payments via ZTL V2.

    Covers ZTL Acceptance Tests #4, #9-10, #15, #17-21, #29-30, #32-33, #35:
    - Refuses with 409 ``open_banking_consent_required`` when no active consent exists.
    - Checks bank ``maxBasketSize`` before sending multi-item baskets.
    - Rejects past due dates & invalid/missing account numbers cleanly.
    - Commits a durable ``status="Initiating"`` reservation row BEFORE each ZTL
      HTTP call so zero DB row locks are held across external network I/O while
      concurrent duplicate initiations remain blocked.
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
    # Release any read-only transaction/locks (including from initiate_payments_from_batch)
    # before calling external ZTL bank-info or balance APIs.
    await release_db_before_io(db)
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

    # Read-only upfront validation of all lines so invalid inputs fail fast
    # without issuing any ZTL balance or payment HTTP requests.
    item_meta, warnings = await validate_payment_lines(
        db,
        company=company,
        consent=consent,
        source_acct=source_acct,
        constraints=constraints,
        items=items,
        payment_batch_id=payment_batch_id,
        exclude_instruction_id=exclude_instruction_id,
        today=today,
        now=now,
    )

    # Release DB before external balance-check HTTP call (Test #35).
    await release_db_before_io(db)
    available_balance = source_acct.available_balance
    balance_snapshot: tuple[Decimal | None, Decimal | None, str | None] | None = None
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id or "",
            account_id=source_acct.external_account_id,
            psu=psu,
        )
        if bal.available_amount is not None:
            available_balance = bal.available_amount
            balance_snapshot = (
                bal.available_amount,
                bal.booked_amount,
                bal.available_currency or source_acct.currency,
            )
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
    balance_persisted = False

    for item, cross_border, is_forward in item_meta:
        e2e = (item.end_to_end_id or f"MYN-{uuid.uuid4().hex[:16].upper()}")[:35]
        # Acquire canonical FOR UPDATE locks, re-verify approvals & duplicate
        # guards, and commit a durable Initiating row BEFORE calling ZTL so
        # zero DB locks are held during external HTTP I/O.
        reservation = await reserve_payment_line(
            db,
            company=company,
            consent_id=consent.id,
            source_acct=source_acct,
            item=item,
            cross_border=cross_border,
            is_forward=is_forward,
            e2e=e2e,
            basket_group_id=basket_group_id,
            payment_batch_id=payment_batch_id,
            user_id=user_id,
            exclude_instruction_id=exclude_instruction_id,
            skip_existing_batch_items=skip_existing_batch_items,
            confirm_channel_switch=confirm_channel_switch,
            balance_snapshot=balance_snapshot if not balance_persisted else None,
            post_io_verify=post_io_verify,
        )
        if reservation is None:
            continue
        balance_persisted = True
        reservation_id = reservation.id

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
                        effective_kid = None
                        effective_message = fallback_text
                        res = await client.create_domestic_payment(
                            consent_id=consent.external_consent_id or "",
                            psu=psu,
                            payload=fallback_payload,
                        )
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
        except (InvalidOpenBankingRequestError, OpenBankingConflictError) as err:
            if not is_basket:
                await run_uninterruptible(
                    cancel_payment_reservation(
                        db, company_id=company.id, reservation_id=reservation_id
                    )
                )
                raise
            # Partial basket resilience (Test #18): record the faulty item with its error message
            # so the remaining valid transactions can still be approved cleanly.
            failed += 1
            row = await run_uninterruptible(
                mark_payment_reservation_failed(
                    db, company_id=company.id, reservation_id=reservation_id, err=err
                )
            )
            created_rows.append(row)
            continue
        except (httpx.HTTPError, OpenBankingRemoteError) as remote_err:
            # Transition the Initiating reservation to Unknown immediately when a
            # network timeout or transport error occurs toward ZTL so a retry
            # never double-creates VAT/manual or invoice lines that may have
            # already been accepted upstream.
            is_timeout = isinstance(remote_err, httpx.TimeoutException) or isinstance(
                remote_err.__cause__, httpx.TimeoutException
            )
            await run_uninterruptible(
                mark_payment_reservation_unknown(
                    db,
                    company_id=company.id,
                    reservation_id=reservation_id,
                    remote_err=remote_err,
                    is_timeout=is_timeout,
                    cross_border=cross_border,
                    effective_kid=effective_kid,
                    effective_message=effective_message,
                )
            )
            if isinstance(remote_err, OpenBankingRemoteError):
                raise
            raise OpenBankingRemoteError(
                "Fikk ikke kontakt med ZTL Payment under opprettelse av betaling. "
                "Betalingen er lagret med ukjent status; kontroller nettbanken før du prøver igjen."
            ) from remote_err
        except Exception:
            await run_uninterruptible(
                cancel_payment_reservation(db, company_id=company.id, reservation_id=reservation_id)
            )
            raise
        except BaseException as base_err:
            # Task cancellation during ZTL HTTP: the request may already have
            # reached ZTL and created a live payment, so persist Unknown inside
            # run_uninterruptible instead of leaving the row stuck in Initiating.
            await run_uninterruptible(
                mark_payment_reservation_unknown(
                    db,
                    company_id=company.id,
                    reservation_id=reservation_id,
                    remote_err=base_err,
                    is_timeout=False,
                    cross_border=cross_border,
                    effective_kid=effective_kid,
                    effective_message=effective_message,
                )
            )
            raise

        # Finalize OUTSIDE the pre-acceptance cancel catch: ZTL already accepted
        # ``res.payment_id``, so a DB failure or cancellation here must NEVER
        # delete the reservation or lose ``res.payment_id``.
        finalized = False

        async def _finalize_payment(
            *,
            res_id: int = reservation_id,
            created: ZtlPaymentCreation = res,
            is_cb: bool = cross_border,
            kid_val: str | None = effective_kid,
            msg_val: str | None = effective_message,
        ) -> BankPaymentInstruction:
            nonlocal finalized
            committed = await finalize_payment_reservation_success(
                db,
                company_id=company.id,
                reservation_id=res_id,
                res=created,
                cross_border=is_cb,
                effective_kid=kid_val,
                effective_message=msg_val,
            )
            finalized = True
            return committed

        try:
            row = await run_uninterruptible(_finalize_payment())
        except BaseException:
            if not finalized:
                await run_uninterruptible(
                    persist_post_http_recovery(
                        db,
                        company_id=company.id,
                        reservation_id=reservation_id,
                        external_payment_id=res.payment_id,
                        ztl_request_id=res.ztl_request_id,
                    )
                )
            raise
        created_rows.append(row)
        succeeded += 1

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
    post_io_verify: PostIoVerify | None = None,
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
        .execution_options(populate_existing=True)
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
        confirm_channel_switch=confirm_channel_switch,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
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
            .options(
                selectinload(PaymentBatch.items),
                selectinload(PaymentBatch.source_bank_account),
            )
            .where(PaymentBatch.id == batch.id, PaymentBatch.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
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
