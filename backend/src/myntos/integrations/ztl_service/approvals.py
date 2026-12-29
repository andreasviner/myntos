"""Separate SCA approval, payment polling, FX quote refresh, and cancellation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from myntos.core.clock import as_utc
from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatch,
)
from myntos.domain.ledger.models import Company
from myntos.integrations import open_banking
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlApprovalResult,
    ZtlCancellationResult,
    ZtlClient,
    ZtlPayrollCancellationResult,
)

from ._approval_helpers import (
    _claim_and_cancel_old_fx_instruction,
    _is_stale_payment_status,
    _recheck_underlying_obligations_for_approval,
    _resolve_creditor_address_for_refresh,
    _sync_linked_batch_item_status,
)
from ._approval_helpers import (
    _lock_instruction_with_batch as _lock_instruction_with_batch,
)
from ._common import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_PAYMENT_STATUSES,
    ApproveInstructionsResult,
    CancelInstructionResult,
    PaymentLineInput,
    PostIoVerify,
    _aggregate_payroll_status,
    _dispatch_bank_webhook_best_effort,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .consents import get_company_consent
from .fx import (
    archive_payment_progress_pdf,
    download_payment_progress_pdf,
    validate_cross_border_payment_preflight,
)
from .gating import (
    record_completed_payment_fees,
    require_payment_fee_agreement,
    require_plan_access,
)
from .payments import (
    _resolve_active_consent_and_account,
    _validate_line_basic,
    initiate_payments,
)
from .sync import _bank_constraints_for_consent
from .timing import evaluate_cross_border_timing

__all__ = [
    "_sync_linked_batch_item_status",
    "approve_payment_instructions",
    "archive_payment_progress_pdf",
    "cancel_payment_instruction",
    "download_payment_progress_pdf",
    "get_payment_instruction",
    "list_payment_instructions",
    "refresh_fx_quote",
    "refresh_payment_instruction_status",
    "validate_cross_border_payment_preflight",
]

_APPROVABLE_PAYMENT_STATUSES = frozenset({"Unsigned", "CustomerActionRequired", "PartlySigned"})

# --- Separate SCA Approval, Polling, Refresh Quote & Cancellation ---------------


async def list_payment_instructions(
    db: AsyncSession, *, company: Company, limit: int = 100
) -> list[BankPaymentInstruction]:
    return list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(BankPaymentInstruction.company_id == company.id)
            .order_by(BankPaymentInstruction.created_at.desc(), BankPaymentInstruction.id.desc())
            .limit(min(max(limit, 1), 200))
        )
    )


async def get_payment_instruction(
    db: AsyncSession, *, company: Company, instruction_id: int
) -> BankPaymentInstruction:
    row = await db.scalar(
        select(BankPaymentInstruction).where(
            BankPaymentInstruction.id == instruction_id,
            BankPaymentInstruction.company_id == company.id,
        )
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsinstruksjonen for dette selskapet.")
    return row


async def approve_payment_instructions(
    db: AsyncSession,
    *,
    company: Company,
    instruction_ids: Sequence[int],
    callback_url: str,
    psu: PsuContext,
    preferred_sca_method: str = "Redirect",
    fx_terms_accepted: bool = False,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> ApproveInstructionsResult:
    """Start BankID/SCA approval for persisted instructions (Tests #11-12, #22-23, #27, #29-34).

    Works identically for:
    - First approval of an ``Unsigned`` payment or basket.
    - Fresh retry after aborting BankID on desktop or mobile (Tests #12, #22, #23).
    - Second approver signing a ``CustomerActionRequired`` / ``PartlySigned`` four-eyes payment
      (Test #11).
    """
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    safe_callback = open_banking._validate_redirect_uri(callback_url)
    unique_ids = list(dict.fromkeys(instruction_ids))
    if not unique_ids:
        raise InvalidOpenBankingRequestError("Velg minst en betaling å godkjenne.")

    rows = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(unique_ids),
            )
            .options(selectinload(BankPaymentInstruction.payment_batch_item))
        )
    )
    if len(rows) != len(unique_ids):
        raise OpenBankingNotFoundError(
            "En eller flere av de valgte betalingene finnes ikke i dette selskapet."
        )

    kinds = {r.kind for r in rows}
    if BankPaymentKind.PAYROLL.value in kinds and len(kinds) > 1:
        raise InvalidOpenBankingRequestError(
            "Lønnsutbetalinger (norsk lønn) og vanlige/utenlandske betalinger "
            "må godkjennes i separate BankID-signeringer."
        )

    consent_ids = {r.consent_id for r in rows}
    if len(consent_ids) != 1 or None in consent_ids:
        raise InvalidOpenBankingRequestError(
            "Alle betalinger i samme godkjenning må tilhøre samme aktive banksamtykke."
        )
    consent = await get_company_consent(
        db, company=company, consent_id=next(iter(consent_ids)) or 0
    )
    if not consent.external_consent_id or consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke lenger aktivt. Opprett nytt samtykke med BankID først."
        )

    ref_now = as_utc(now or utc_now())
    ext_ids: list[str] = []
    for row in rows:
        if (
            not row.external_payment_id
            or row.status not in _APPROVABLE_PAYMENT_STATUSES
            or row.cancellation_status == "AUTHORIZATION_REQUIRED"
        ):
            raise OpenBankingConflictError(
                f"Betaling #{row.id} har status «{row.status}» og kan ikke godkjennes."
            )
        if row.kind == BankPaymentKind.CROSS_BORDER.value:
            if row.quote_expires_at is not None and as_utc(row.quote_expires_at) <= ref_now:
                raise OpenBankingConflictError(
                    "Valutakursen for utenlandsbetalingen har utløpt. "
                    "Trykk «Oppdater valutakurs» for å hente en ny kurs før du godkjenner."
                )
            if not fx_terms_accepted and not row.fx_terms_accepted:
                raise InvalidOpenBankingRequestError(
                    "Bekreft at du inngår en bindende valutakursavtale "
                    "(med kanselleringsgebyr ved kansellering) før du godkjenner "
                    "utenlandsbetalingen."
                )
        ext_ids.append(row.external_payment_id)

    await _recheck_underlying_obligations_for_approval(db, company=company, rows=rows)

    is_payroll = BankPaymentKind.PAYROLL.value in kinds
    ext_consent_id = consent.external_consent_id
    target_row_ids = sorted(r.id for r in rows)
    batch_ids = sorted({r.payment_batch_id for r in rows if r.payment_batch_id is not None})
    # Release DB before external ZTL approval HTTP call, then re-lock rows in
    # canonical PaymentBatch (ASC) -> BankPaymentInstruction (ASC) order for writeback.
    await release_db_before_io(db)

    approval: ZtlApprovalResult
    if is_payroll:
        approval = await client.approve_payroll(
            consent_id=ext_consent_id,
            psu=psu,
            payroll_ids=ext_ids,
            callback_url=safe_callback,
        )
    else:
        approval = await client.approve_payments(
            consent_id=ext_consent_id,
            psu=psu,
            payment_ids=ext_ids,
            callback_url=safe_callback,
            preferred_sca_method=preferred_sca_method,
        )

    if post_io_verify is not None:
        await post_io_verify(True)
    if batch_ids:
        await db.execute(
            select(PaymentBatch.id)
            .where(PaymentBatch.company_id == company.id, PaymentBatch.id.in_(batch_ids))
            .order_by(PaymentBatch.id.asc())
            .with_for_update()
        )
    locked_rows = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(target_row_ids),
            )
            .order_by(BankPaymentInstruction.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for row in locked_rows:
        if (
            row.status in FINAL_PAYMENT_STATUSES
            or row.status == "Cancelling"
            or row.cancellation_status == "AUTHORIZATION_REQUIRED"
        ):
            raise OpenBankingConflictError(
                f"Betaling #{row.id} har status «{row.status}» og kan ikke godkjennes."
            )
    now_ts = utc_now()
    for row in locked_rows:
        row.external_approval_id = approval.approval_id[:128]
        row.approval_status = approval.status[:32]
        if approval.sca and approval.sca.url:
            row.approval_url = approval.sca.url[:1024]
        if fx_terms_accepted:
            row.fx_terms_accepted = True
        row.last_ztl_request_id = approval.ztl_request_id or row.last_ztl_request_id
        row.updated_at = now_ts
    await db.flush()

    return ApproveInstructionsResult(
        approval_id=approval.approval_id,
        status=approval.status,
        sca=approval.sca,
        instruction_ids=tuple(r.id for r in locked_rows),
        ztl_request_id=approval.ztl_request_id,
    )


async def refresh_payment_instruction_status(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankPaymentInstruction:
    """Poll ZTL for authoritative live status (Tests #11-14, #16, #22-23)."""
    initial = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    if not initial.external_payment_id:
        return initial

    ext_payment_id = initial.external_payment_id
    initial_status = initial.status
    kind = initial.kind
    batch_id = initial.payment_batch_id
    ext_approval_id = initial.external_approval_id
    approval_status_snapshot = initial.approval_status
    ext_consent_id: str | None = None
    if (
        psu is not None
        and kind != BankPaymentKind.PAYROLL.value
        and ext_approval_id
        and approval_status_snapshot == "STARTED"
        and initial.consent_id is not None
    ):
        try:
            consent = await get_company_consent(db, company=company, consent_id=initial.consent_id)
            ext_consent_id = consent.external_consent_id
        except Exception:
            logger.debug("Approval consent lookup skipped for instruction %s", initial.id)

    # Release DB before external ZTL status HTTP calls, then lock canonical order for writeback.
    await release_db_before_io(db)

    if kind == BankPaymentKind.PAYROLL.value:
        txs, req_id = await client.get_payroll_status(ext_payment_id)
        if post_io_verify is not None:
            await post_io_verify(True)
        row = await _lock_instruction_with_batch(
            db, company_id=company.id, instruction_id=instruction_id, payment_batch_id=batch_id
        )
        previous_status = row.status
        now_ts = utc_now()
        concurrently_finalized = (
            row.status != initial_status and row.status in FINAL_PAYMENT_STATUSES
        )
        if not concurrently_finalized:
            existing = [dict(e) for e in (row.payroll_transactions_json or [])]
            by_e2e = {str(e.get("endToEndId")): e for e in existing}
            for t in txs:
                target = by_e2e.get(t.end_to_end_id)
                if target is not None:
                    cur_tx_status = str(target.get("status") or "")
                    cur_tx_ts: datetime | None = None
                    raw_ts = target.get("timestamp")
                    if isinstance(raw_ts, str) and raw_ts:
                        try:
                            cur_tx_ts = datetime.fromisoformat(raw_ts)
                        except ValueError:
                            cur_tx_ts = None
                    if not _is_stale_payment_status(
                        cur_tx_status,
                        t.status,
                        current_at=cur_tx_ts,
                        incoming_at=t.timestamp,
                    ):
                        target["status"] = t.status
                        target["statusReason"] = t.status_reason
                        target["timestamp"] = t.timestamp.isoformat() if t.timestamp else None
                else:
                    existing.append(
                        {
                            "endToEndId": t.end_to_end_id,
                            "status": t.status,
                            "statusReason": t.status_reason,
                            "timestamp": t.timestamp.isoformat() if t.timestamp else None,
                        }
                    )
            row.payroll_transactions_json = existing
            flag_modified(row, "payroll_transactions_json")
            next_agg = _aggregate_payroll_status(existing)
            if not _is_stale_payment_status(row.status, next_agg):
                row.status = next_agg
                reasons = [t.status_reason for t in txs if t.status_reason]
                row.status_reason = reasons[0] if reasons else None
                row.last_status_at = now_ts
            row.last_ztl_request_id = req_id or row.last_ztl_request_id
            row.updated_at = now_ts
    else:
        st = await client.get_payment_status(ext_payment_id)
        fetched_approval_status: str | None = None
        if psu is not None and ext_approval_id and ext_consent_id:
            try:
                ap = await client.get_payment_approval_status(
                    consent_id=ext_consent_id,
                    approval_id=ext_approval_id,
                    psu=psu,
                )
                fetched_approval_status = ap.status[:32]
            except Exception:
                logger.debug("Approval status lookup skipped for instruction %s", instruction_id)

        if post_io_verify is not None:
            await post_io_verify(True)
        row = await _lock_instruction_with_batch(
            db, company_id=company.id, instruction_id=instruction_id, payment_batch_id=batch_id
        )
        previous_status = row.status
        now_ts = utc_now()
        concurrently_finalized = (
            row.status != initial_status and row.status in FINAL_PAYMENT_STATUSES
        )
        incoming_status = st.status[:32]
        stale_status = _is_stale_payment_status(
            row.status,
            incoming_status,
            current_at=row.last_status_at,
            incoming_at=st.timestamp,
        )
        if not concurrently_finalized and not stale_status:
            row.status = incoming_status
            row.status_reason = st.status_reason
            row.status_reason_text = st.status_reason_text
            row.last_ztl_request_id = st.ztl_request_id or row.last_ztl_request_id
            row.last_status_at = st.timestamp or now_ts
            row.updated_at = now_ts
        if fetched_approval_status is not None and not (
            row.approval_status in {"COMPLETED", "SUCCEEDED", "APPROVED"}
            and fetched_approval_status == "STARTED"
        ):
            row.approval_status = fetched_approval_status
        await _sync_linked_batch_item_status(db, row)

    await db.flush()
    await record_completed_payment_fees(db, row, occurred_at=row.last_status_at or now_ts)
    if row.status != previous_status:
        await _dispatch_bank_webhook_best_effort(
            db,
            company_id=company.id,
            event_type="bank.betaling_oppdatert",
            resource_type="bank_payment_instruction",
            resource_id=row.id,
            data={
                "instruction_id": row.id,
                "kind": row.kind,
                "status": row.status,
                "previous_status": previous_status,
                "status_reason": row.status_reason,
            },
        )
    return row


_INITIATING_DISMISS_GRACE = timedelta(minutes=5)


async def cancel_payment_instruction(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    callback_url: str | None = None,
    psu: PsuContext | None = None,
    preferred_sca_method: str = "Redirect",
    confirm_fx_cancellation_fee: bool = False,
    confirm_dismiss_unconfirmed: bool = False,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> CancelInstructionResult:
    """Cancel an eligible ZTL payment or payroll (Tests #13, #31).

    When an instruction is stuck in ``Unknown`` (or stale ``Initiating`` older
    than 5 minutes) with ``external_payment_id is None``, an operator who has
    verified online banking may pass ``confirm_dismiss_unconfirmed=True`` to
    mark it ``Cancelled`` locally without supplying ``callback_url``.
    """
    await require_plan_access(db, company=company)
    initial = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    now_ts = utc_now()

    if not initial.external_payment_id:
        if initial.status in {"Initiating", "Unknown"}:
            if not confirm_dismiss_unconfirmed:
                raise OpenBankingConflictError(
                    "Betalingen har ukjent eller uavklart status hos banken (mangler ekstern "
                    "betalings-ID). Kontroller nettbanken først, og bekreft med "
                    "confirm_dismiss_unconfirmed=true hvis betalingen ikke ble opprettet i banken."
                )
            row = await _lock_instruction_with_batch(
                db,
                company_id=company.id,
                instruction_id=instruction_id,
                payment_batch_id=initial.payment_batch_id,
            )
            if row.external_payment_id:
                initial = row
                # Release read-only batch + instruction locks before falling through to live HTTP.
                await db.commit()
            elif row.status in FINAL_PAYMENT_STATUSES:
                raise OpenBankingConflictError(
                    f"Betalingen har allerede sluttstatus «{row.status}» og kan ikke kanselleres."
                )
            else:
                if (
                    row.status == "Initiating"
                    and (now_ts - as_utc(row.created_at)) < _INITIATING_DISMISS_GRACE
                ):
                    raise OpenBankingConflictError(
                        "Betalingen er fortsatt under opprettelse mot banken. Vent noen minutter "
                        "og prøv igjen hvis nettverksforespørselen ble avbrutt."
                    )
                row.status = "Cancelled"
                row.status_reason = "OperatorDismissedUnconfirmed"
                row.cancellation_status = "DismissedLocally"
                row.updated_at = now_ts
                await _sync_linked_batch_item_status(db, row)
                await db.flush()
                return CancelInstructionResult(
                    instruction=row,
                    cancellation_request_status="DismissedLocally",
                    sca=None,
                    reason="Avklart manuelt etter kontroll i nettbanken",
                )
        else:
            raise OpenBankingConflictError(
                "Betalingen har ingen ekstern betalings-ID og kan ikke kanselleres."
            )

    if callback_url is None or not callback_url.strip():
        raise InvalidOpenBankingRequestError(
            "callback_url må oppgis for å kansellere betalingen i banken."
        )
    safe_callback = open_banking._validate_redirect_uri(callback_url)

    if initial.status in FINAL_PAYMENT_STATUSES:
        raise OpenBankingConflictError(
            f"Betalingen har allerede sluttstatus «{initial.status}» og kan ikke kanselleres."
        )
    if initial.status == "Cancelling":
        raise OpenBankingConflictError(
            "Betalingen er allerede under kansellering og kan ikke kanselleres på nytt."
        )
    if (
        (
            initial.is_forward
            or (initial.kind == BankPaymentKind.CROSS_BORDER.value and initial.exchange_rate)
        )
        and initial.status != "Unsigned"
        and not confirm_fx_cancellation_fee
    ):
        raise OpenBankingConflictError(
            "Kansellering av en igangsatt termin- eller valutabetaling (FWD/FX) vil medføre "
            "kanselleringsgebyr. Bekreft gebyrvarselet for å gjennomføre kanselleringen."
        )

    if initial.consent_id is None:
        raise OpenBankingConsentRequiredError("Betalingen mangler tilknyttet banksamtykke.")
    consent = await get_company_consent(db, company=company, consent_id=initial.consent_id)
    if not consent.external_consent_id:
        raise OpenBankingConsentRequiredError("Banksamtykket mangler ekstern samtykke-ID.")

    ext_consent_id = consent.external_consent_id
    ext_payment_id = initial.external_payment_id
    assert ext_payment_id is not None  # noqa: S101
    kind = initial.kind
    batch_id = initial.payment_batch_id
    # Release DB before external ZTL cancellation HTTP call, then re-lock for writeback.
    await release_db_before_io(db)

    if kind == BankPaymentKind.PAYROLL.value:
        pr_res: ZtlPayrollCancellationResult = await client.cancel_payroll(
            consent_id=ext_consent_id,
            payroll_id=ext_payment_id,
            callback_url=safe_callback,
            psu=psu,
        )
        if post_io_verify is not None:
            await post_io_verify(True)
        row = await _lock_instruction_with_batch(
            db, company_id=company.id, instruction_id=instruction_id, payment_batch_id=batch_id
        )
        now_ts = utc_now()
        row.external_cancellation_id = pr_res.cancellation_id
        row.cancellation_status = pr_res.cancellation_request_status[:32]
        row.cancellation_url = (
            pr_res.sca.url[:1024] if pr_res.sca and pr_res.sca.url else row.cancellation_url
        )
        incoming_pr_status = pr_res.current_payroll_status[:32]
        if (
            row.status not in FINAL_PAYMENT_STATUSES
            and incoming_pr_status
            and incoming_pr_status != "Unknown"
            and not _is_stale_payment_status(row.status, incoming_pr_status)
        ):
            row.status = incoming_pr_status
            row.last_status_at = now_ts
        row.last_ztl_request_id = pr_res.ztl_request_id or row.last_ztl_request_id
        row.updated_at = now_ts
        await db.flush()
        await record_completed_payment_fees(db, row, occurred_at=row.last_status_at or now_ts)
        return CancelInstructionResult(
            instruction=row,
            cancellation_request_status=pr_res.cancellation_request_status,
            sca=pr_res.sca,
            reason=pr_res.reason,
        )

    pay_res: ZtlCancellationResult = await client.cancel_payment(
        consent_id=ext_consent_id,
        payment_id=ext_payment_id,
        callback_url=safe_callback,
        psu=psu,
        preferred_sca_method=preferred_sca_method,
    )
    if post_io_verify is not None:
        await post_io_verify(True)
    row = await _lock_instruction_with_batch(
        db, company_id=company.id, instruction_id=instruction_id, payment_batch_id=batch_id
    )
    now_ts = utc_now()
    row.external_cancellation_id = pay_res.cancellation_id
    row.cancellation_status = pay_res.cancellation_request_status[:32]
    row.cancellation_url = (
        pay_res.sca.url[:1024] if pay_res.sca and pay_res.sca.url else row.cancellation_url
    )
    incoming_pay_status = pay_res.current_status.status[:32]
    if (
        row.status not in FINAL_PAYMENT_STATUSES
        and incoming_pay_status
        and incoming_pay_status != "Unknown"
        and not _is_stale_payment_status(
            row.status,
            incoming_pay_status,
            current_at=row.last_status_at,
            incoming_at=pay_res.current_status.timestamp,
        )
    ):
        row.status = incoming_pay_status
        row.status_reason = pay_res.current_status.status_reason
        row.status_reason_text = pay_res.current_status.status_reason_text
        row.last_status_at = pay_res.current_status.timestamp or now_ts
    row.last_ztl_request_id = pay_res.ztl_request_id or row.last_ztl_request_id
    row.updated_at = now_ts
    await _sync_linked_batch_item_status(db, row)
    await db.flush()
    await record_completed_payment_fees(db, row, occurred_at=row.last_status_at or now_ts)
    return CancelInstructionResult(
        instruction=row,
        cancellation_request_status=pay_res.cancellation_request_status,
        sca=pay_res.sca,
        reason=pay_res.reason,
    )


async def refresh_fx_quote(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    psu: PsuContext,
    creditor_street: str | None = None,
    creditor_building_number: str | None = None,
    creditor_city: str | None = None,
    creditor_post_code: str | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankPaymentInstruction:
    """Create a fresh cross-border quote after the countdown timer expires (Test #34)."""
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    old = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    if old.kind != BankPaymentKind.CROSS_BORDER.value:
        raise InvalidOpenBankingRequestError(
            "Kun utenlandsbetalinger har valutakurs som kan oppdateres."
        )
    if old.status not in {"Unsigned", "Failed", "Cancelled", "Rejected"}:
        raise OpenBankingConflictError(
            f"Betalingen har status «{old.status}» og kan ikke hente ny valutakurs."
        )

    (
        resolved_street,
        resolved_city,
        resolved_post_code,
    ) = await _resolve_creditor_address_for_refresh(
        db,
        company=company,
        old=old,
        creditor_street=creditor_street,
        creditor_city=creditor_city,
        creditor_post_code=creditor_post_code,
    )

    replacement_line = PaymentLineInput(
        creditor_name=old.creditor_name,
        creditor_account=old.creditor_account,
        amount=old.amount,
        due_date=old.due_date,
        currency=old.currency,
        creditor_country=old.creditor_country,
        creditor_bic=old.creditor_bic,
        message=old.message,
        purpose_code=old.purpose_code or "SUPP",
        creditor_street=resolved_street,
        creditor_building_number=creditor_building_number,
        creditor_city=resolved_city,
        creditor_post_code=resolved_post_code,
        payment_batch_item_id=old.payment_batch_item_id,
        supplier_invoice_id=old.supplier_invoice_id,
        mva_filing_id=old.mva_filing_id,
        payroll_run_id=old.payroll_run_id,
    )

    # Pre-validate the replacement locally before cancelling the old quote at
    # ZTL so an invalid address or weekend market closure never voids the old
    # instruction without a replacement.
    active_consent, active_source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=old.connected_account_id,
        consent_id=old.consent_id,
    )
    old_id = old.id
    company_id = company.id
    old_batch_id = old.payment_batch_id
    old_connected_account_id = old.connected_account_id
    old_consent_id = old.consent_id
    old_consent_ext_id: str | None = None
    if old.external_payment_id and old_consent_id is not None:
        try:
            old_consent = await get_company_consent(db, company=company, consent_id=old_consent_id)
            old_consent_ext_id = old_consent.external_consent_id
        except OpenBankingNotFoundError:
            old_consent_ext_id = None

    # Release DB before external ZTL bank-constraint HTTP call.
    await release_db_before_io(db)
    _, constraints = await _bank_constraints_for_consent(active_consent, client=client)
    _validate_line_basic(
        replacement_line,
        company=company,
        consent=active_consent,
        source_acct=active_source_acct,
        constraints=constraints,
        today=oslo_now(now).date(),
    )
    evaluate_cross_border_timing(replacement_line.due_date, now=now)
    if post_io_verify is not None:
        await post_io_verify(True)

    # Lock, claim Cancelling, and cancel old instruction BEFORE creating replacement.
    await _claim_and_cancel_old_fx_instruction(
        db,
        company_id=company_id,
        old_id=old_id,
        old_batch_id=old_batch_id,
        old_consent_ext_id=old_consent_ext_id,
        psu=psu,
        now=now,
        client=client,
    )
    # Re-read Company after commit/rollback inside _claim_and_cancel_old_fx_instruction
    # so initiate_payments never triggers a lazy load on an expired ORM instance.
    fresh_company = await db.scalar(
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise OpenBankingNotFoundError("Fant ikke selskapet.")

    res = await initiate_payments(
        db,
        company=fresh_company,
        items=[replacement_line],
        psu=psu,
        connected_account_id=old_connected_account_id,
        consent_id=old_consent_id,
        payment_batch_id=old_batch_id,
        user_id=user_id,
        exclude_instruction_id=old_id,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
    )
    old_refreshed = await _lock_instruction_with_batch(
        db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
    )
    if old_refreshed.status == "Unsigned":
        old_refreshed.status = "Cancelled"
        old_refreshed.cancellation_status = old_refreshed.cancellation_status or "LOCAL_ONLY"
        old_refreshed.error_detail = "Erstattet av ny valutakurs (kun kansellert lokalt)"
        old_refreshed.updated_at = utc_now()
    await db.flush()
    return res.instructions[0]
