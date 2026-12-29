"""PSD2 payroll initiation (ad-hoc recipients and posted payroll runs)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import (
    date,
    datetime,
    timedelta,
)
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.holidays import next_norwegian_business_day
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bank import pain001 as pain001_module
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.pain001_guards import (
    ActivePayrollRecipient,
    OutgoingPaymentConflict,
    active_payroll_recipients_for_run,
    payroll_recipient_matches,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
)
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.lonn.models import (
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
)

from ._common import (
    _IBAN_PREFIX_RE,
    InitiatePayrollResult,
    InitiatePayrollRunResult,
    PaymentLineInput,
    PayrollRecipientInput,
    PostIoVerify,
    _safe_quantize_amount,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._guards import (
    find_active_payroll_payment as _find_active_payroll_payment,
)
from ._guards import (
    normalize_creditor_account_key as _normalize_creditor_account_key,
)
from ._guards import (
    raise_payroll_conflict as _raise_payroll_conflict,
)
from ._payment_reservation import (
    cancel_payment_reservation,
    finalize_payroll_reservation_success,
    mark_payroll_reservation_unknown,
    persist_post_http_recovery,
    reserve_payroll_instruction,
)
from .gating import (
    require_payment_fee_agreement,
    require_plan_access,
)
from .payments import (
    _normalise_payment_account,
    _require_pis_onboarding,
    _resolve_active_consent_and_account,
    _validate_line_basic,
    initiate_payments,
)
from .sync import _bank_constraints_for_consent
from .timing import evaluate_cross_border_timing, evaluate_salary_timing


def _infer_bank_country(raw_account: str, *, fallback_country: str | None = None) -> str:
    """Infer the recipient bank's country from the account number, never home address.

    An employee living abroad (e.g. Sweden) with an 11-digit Norwegian BBAN or
    ``NO`` IBAN receives domestic Norwegian NOK payroll; only a non-Norwegian
    IBAN routes through cross-border payments.
    """
    compact = re.sub(r"[\s.-]+", "", (raw_account or "").strip().upper())
    iban_match = _IBAN_PREFIX_RE.fullmatch(compact)
    if iban_match is not None:
        return iban_match.group(1)
    if re.fullmatch(r"\d{11}", compact):
        return "NO"
    return (fallback_country or "NO").strip().upper() or "NO"


async def initiate_payroll(
    db: AsyncSession,
    *,
    company: Company,
    due_date: date,
    recipients: Sequence[PayrollRecipientInput],
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    payroll_run_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePayrollResult:
    """Initiate live Norway NOK payroll via ``POST /api/v2/payroll`` (Tests #24-28).

    - Enforces Oslo 11:00 same-day salary cutoff (Test #26) and documents expected
      payout windows (Tests #24 & #25).
    - Automatically splits domestic NOK recipients into ZTL ``/api/v2/payroll``
      and international recipients into separate ``/api/v2/payments/cross-border``
      payments so each receives its own BankID SCA approval (Test #27).
    - Warns clearly when total salary exceeds available bank balance (Test #28).
    """
    await require_plan_access(db, company=company, now=now)
    await _require_pis_onboarding(db, company=company)
    await require_payment_fee_agreement(db, company=company)
    if not recipients:
        raise InvalidOpenBankingRequestError("Oppgi minst en lønnsmottaker.")

    timing_note = evaluate_salary_timing(due_date, now=now)
    consent, source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
    )

    if payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id
            )
        )
        if run is None:
            raise OpenBankingNotFoundError("Fant ikke lønnskjøringen for dette selskapet.")
        if run.status != PayrollRunStatus.BOKFORT.value:
            raise OpenBankingConflictError(
                "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2."
            )

    domestic: list[PayrollRecipientInput] = []
    international: list[PayrollRecipientInput] = []
    for r in recipients:
        if _safe_quantize_amount(r.amount) <= ZERO:
            raise InvalidOpenBankingRequestError(f"Lønnsbeløp for {r.name} må være over null.")
        if r.country.strip().upper() == "NO" and r.currency.strip().upper() == "NOK":
            domestic.append(r)
        else:
            international.append(r)

    if payroll_run_id is not None:
        if domestic:
            existing_dom = await _find_active_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=payroll_run_id,
                purpose_code="SALA",
                recipient_accounts=[r.account for r in domestic],
                recipient_employee_ids=[
                    r.employee_id for r in domestic if r.employee_id is not None
                ],
                is_domestic_payroll_batch=True,
            )
            if existing_dom is not None:
                _raise_payroll_conflict(existing_dom, is_tax=False)
        for rec in international:
            existing_intl = await _find_active_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=payroll_run_id,
                purpose_code="SALA",
                creditor_account=_normalize_creditor_account_key(rec.account) or None,
                recipient_employee_ids=([rec.employee_id] if rec.employee_id is not None else ()),
            )
            if existing_intl is not None:
                _raise_payroll_conflict(existing_intl, is_tax=False)

    # Release DB before external balance & bank-constraint HTTP calls (Test #28).
    await release_db_before_io(db)
    warnings: list[str] = []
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
        logger.debug("Pre-payroll balance check skipped for connected account %s", source_acct.id)

    total_nok_domestic = sum((_safe_quantize_amount(r.amount) for r in domestic), ZERO)
    today = oslo_now(now).date()

    # Pre-validate ALL domestic AND international lines before contacting ZTL
    # so a single invalid recipient never leaves half a payroll created at the bank.
    src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
    tx_payloads: list[dict[str, Any]] = []
    tx_meta: list[dict[str, object]] = []
    if domestic:
        if not src_bban:
            raise InvalidOpenBankingRequestError(
                "Norsk lønnsutbetaling krever at avsenderkontoen har et norsk 11-sifret BBAN."
            )
        for idx, rec in enumerate(domestic, start=1):
            to_type, to_val = _normalise_payment_account(
                rec.account, country_code="NO", bic_context=consent.bic
            )
            if (
                to_type == "iban"
                and to_val.startswith("NO")
                and len(to_val) == 15
                and to_val[4:].isdigit()
            ):
                try:
                    to_val = validate_bank_account(to_val[4:])
                    to_type = "bban"
                except InvalidBankAccountError:
                    pass
            if to_type != "bban":
                raise InvalidOpenBankingRequestError(
                    f"Norsk lønn for {rec.name} krever norsk 11-sifret kontonummer (BBAN)."
                )
            if rec.kid and rec.kid.strip() and not kid_module.is_valid(rec.kid.strip()):
                raise InvalidOpenBankingRequestError(
                    f"KID-nummeret ({rec.kid.strip()}) for {rec.name} feilet MOD10/MOD11-kontroll."
                )
            e2e = (rec.end_to_end_id or f"SAL-{uuid.uuid4().hex[:14].upper()}-{idx}")[:35]
            remit: dict[str, str] = (
                {"type": "ocr", "value": rec.kid.strip()}
                if rec.kid and rec.kid.strip()
                else {"type": "message", "value": (rec.message or "Lønn")[:100]}
            )
            tx_payloads.append(
                {
                    "metadata": {"endToEndId": e2e},
                    "name": rec.name.strip()[:70],
                    "account": {"bban": to_val},
                    "amount": {"amount": f"{rec.amount.quantize(ORE):.2f}", "currency": "NOK"},
                    "remittanceInformation": remit,
                }
            )
            meta_entry: dict[str, object] = {
                "endToEndId": e2e,
                "name": rec.name.strip()[:70],
                "account": to_val,
                "amount": f"{rec.amount.quantize(ORE):.2f}",
                "status": "Unsigned",
                "statusReason": None,
            }
            if rec.employee_id is not None:
                meta_entry["employeeId"] = rec.employee_id
            tx_meta.append(meta_entry)

    intl_inputs: list[PaymentLineInput] = []
    if international:
        bank_info, constraints = await _bank_constraints_for_consent(consent, client=client)
        if len(international) > 1 and constraints is not None:
            max_basket = constraints.max_basket_size
            if max_basket <= 0 or len(international) > max_basket:
                bank_label = bank_info.name if bank_info else (consent.bic or "banken")
                raise InvalidOpenBankingRequestError(
                    f"Kurven inneholder {len(international)} betalinger, men {bank_label} støtter "
                    f"maksimalt {max_basket} betalinger per kurv. Del betalingene i mindre puljer."
                )
        for rec in international:
            intl_line = PaymentLineInput(
                creditor_name=rec.name,
                creditor_account=rec.account,
                amount=rec.amount,
                due_date=due_date,
                currency=rec.currency,
                creditor_country=rec.country,
                creditor_bic=rec.bic,
                message=rec.message or "Salary",
                purpose_code="SALA",
                creditor_street=rec.street,
                creditor_building_number=rec.building_number,
                creditor_city=rec.city,
                creditor_post_code=rec.post_code,
                end_to_end_id=rec.end_to_end_id,
                payroll_run_id=payroll_run_id,
                employee_id=rec.employee_id,
            )
            _validate_line_basic(
                intl_line,
                company=company,
                consent=consent,
                source_acct=source_acct,
                constraints=constraints,
                today=today,
            )
            evaluate_cross_border_timing(intl_line.due_date, now=now)
            intl_inputs.append(intl_line)

    payroll_row: BankPaymentInstruction | None = None

    if domestic:
        from_block: dict[str, Any] = {
            "account": {"bban": src_bban},
            "name": (company.name or "Selskap")[:70],
        }
        if company.orgnr:
            from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

        payroll_e2e = f"PAYROLL-{uuid.uuid4().hex[:12].upper()}"
        # Lock PayrollRun FOR UPDATE, re-verify active duplicate guards, and commit a
        # durable Initiating reservation BEFORE calling ZTL so zero DB locks are held
        # across HTTP I/O and dropped responses can never trigger double payrolls.
        reservation = await reserve_payroll_instruction(
            db,
            company=company,
            consent_id=consent.id,
            source_acct=source_acct,
            src_bban=src_bban,
            due_date=due_date,
            domestic=domestic,
            tx_meta=tx_meta,
            total_nok_domestic=total_nok_domestic,
            timing_note=timing_note,
            payroll_run_id=payroll_run_id,
            user_id=user_id,
            e2e=payroll_e2e,
            balance_snapshot=balance_snapshot,
            post_io_verify=post_io_verify,
        )
        reservation_id = reservation.id

        try:
            created_pr = await client.create_payroll(
                consent_id=consent.external_consent_id or "",
                psu=psu,
                payload={
                    "dueDate": due_date.isoformat(),
                    "purposeCode": "SALA",
                    "from": from_block,
                    "transactions": tx_payloads,
                },
            )
        except (InvalidOpenBankingRequestError, OpenBankingConflictError):
            await run_uninterruptible(
                cancel_payment_reservation(db, company_id=company.id, reservation_id=reservation_id)
            )
            raise
        except (httpx.HTTPError, OpenBankingRemoteError) as remote_err:
            is_timeout = isinstance(remote_err, httpx.TimeoutException) or isinstance(
                remote_err.__cause__, httpx.TimeoutException
            )
            await run_uninterruptible(
                mark_payroll_reservation_unknown(
                    db,
                    company_id=company.id,
                    reservation_id=reservation_id,
                    remote_err=remote_err,
                    is_timeout=is_timeout,
                )
            )
            if isinstance(remote_err, OpenBankingRemoteError):
                raise
            raise OpenBankingRemoteError(
                "Fikk ikke kontakt med ZTL Payment under opprettelse av lønnsutbetaling. "
                "Utbetalingen er lagret med ukjent status; kontroller nettbanken før du "
                "prøver igjen."
            ) from remote_err
        except Exception:
            await run_uninterruptible(
                cancel_payment_reservation(db, company_id=company.id, reservation_id=reservation_id)
            )
            raise
        except BaseException as base_err:
            await run_uninterruptible(
                mark_payroll_reservation_unknown(
                    db,
                    company_id=company.id,
                    reservation_id=reservation_id,
                    remote_err=base_err,
                    is_timeout=False,
                )
            )
            raise

        # Finalize OUTSIDE the pre-acceptance cancel catch: ZTL already accepted
        # ``created_pr.payroll_id``, so a DB failure or cancellation here must NEVER
        # delete the row or lose ``created_pr.payroll_id``.
        payroll_finalized = False

        async def _finalize_payroll() -> BankPaymentInstruction:
            nonlocal payroll_finalized
            committed = await finalize_payroll_reservation_success(
                db,
                company_id=company.id,
                reservation_id=reservation_id,
                created_pr=created_pr,
                tx_meta=tx_meta,
            )
            payroll_finalized = True
            return committed

        try:
            payroll_row = await run_uninterruptible(_finalize_payroll())
        except BaseException:
            if not payroll_finalized:
                await run_uninterruptible(
                    persist_post_http_recovery(
                        db,
                        company_id=company.id,
                        reservation_id=reservation_id,
                        external_payment_id=created_pr.payroll_id,
                        ztl_request_id=created_pr.ztl_request_id,
                    )
                )
            raise

    intl_rows: list[BankPaymentInstruction] = []
    if intl_inputs:
        intl_res = await initiate_payments(
            db,
            company=company,
            items=intl_inputs,
            psu=psu,
            connected_account_id=source_acct.id,
            consent_id=consent.id,
            user_id=user_id,
            now=now,
            client=client,
            post_io_verify=post_io_verify,
        )
        intl_rows.extend(intl_res.instructions)
        warnings.extend(w for w in intl_res.warnings if w not in warnings)

    total_salary_cost = total_nok_domestic + sum(
        ((r.cost_amount if r.cost_amount is not None else r.amount) for r in intl_rows),
        ZERO,
    )
    if available_balance is not None and total_salary_cost > available_balance:
        bal_msg = (
            f"Samlet lønnsutbetaling ({total_salary_cost:.2f} {source_acct.currency}) overstiger "
            f"disponibel saldo på konto ({available_balance:.2f} {source_acct.currency})."
        )
        if bal_msg not in warnings:
            warnings.append(bal_msg)
        if payroll_row is not None:
            payroll_row.insufficient_balance_warned = True
        for row in intl_rows:
            row.insufficient_balance_warned = True

    requires_separate_sca = payroll_row is not None and len(intl_rows) > 0
    if requires_separate_sca:
        warnings.append(
            "Norske og utenlandske lønnsutbetalinger må signeres separat "
            "med to egne BankID-godkjenninger."
        )

    if not db.in_nested_transaction():
        await db.commit()
    else:
        await db.flush()
    return InitiatePayrollResult(
        payroll_instruction=payroll_row,
        international_instructions=tuple(intl_rows),
        requires_separate_sca=requires_separate_sca,
        timing_note=timing_note,
        warnings=tuple(warnings),
    )


async def initiate_payroll_from_run(
    db: AsyncSession,
    *,
    company: Company,
    payroll_run_id: int,
    psu: PsuContext,
    due_date: date | None = None,
    include_forskuddstrekk: bool = True,
    forskuddstrekk_kid: str | None = None,
    forskuddstrekk_due_date: date | None = None,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePayrollRunResult:
    """Initiate live PSD2 salary payout (and optional 2026 forskuddstrekk) from a payroll run.

    - Verifies ``PayrollRun`` belongs to ``company.id`` (404 otherwise) and is posted
      (``status == "bokfort"``, 409 otherwise).
    - Delegates net salaries to :func:`initiate_payroll` (handling domestic NOK payroll,
      automatic cross-border split for non-Norwegian employees, 11:00 Oslo cutoff, and
      balance warnings).
    - When ``include_forskuddstrekk`` is True and ``total_forskuddstrekk > 0``, initiates a
      separate domestic ``TAXS`` payment to Skatteetaten (``76940524802``) due on the next
      Norwegian business day after ``effective_due_date`` (2026 Fremtidens innkreving rule).
    """
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    run = await db.scalar(
        select(PayrollRun)
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .options(selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee))
    )
    if run is None:
        raise OpenBankingNotFoundError("Fant ikke lønnskjøringen for dette selskapet.")
    if run.status != PayrollRunStatus.BOKFORT.value:
        raise OpenBankingConflictError(
            "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2."
        )

    payable_lines = [line for line in run.lines if line.net_pay > ZERO]
    if not payable_lines:
        raise InvalidOpenBankingRequestError(
            "Lønnskjøringen har ingen ansatte med positiv nettolønn til utbetaling."
        )

    today = oslo_now(now).date()
    effective_due_date = due_date if due_date is not None else max(run.payday, today)

    # Identify employees already covered by an active/completed PSD2 payout or
    # exported pain.001 batch so a retry after a ``PartiallyFailed`` payout
    # sends ONLY the failed/remaining recipients without paying anyone twice.
    active_recipients = await active_payroll_recipients_for_run(
        db,
        company_id=company.id,
        payroll_run_id=run.id,
        include_open_batches=False,
    )
    recipients: list[PayrollRecipientInput] = []
    skipped_paid = 0
    first_active_conflict: ActivePayrollRecipient | None = None
    for line in payable_lines:
        emp = line.employee
        raw_acct = ((emp.bank_account if emp is not None else None) or "").strip()
        matched_active = next(
            (
                active
                for active in active_recipients
                if payroll_recipient_matches(
                    active,
                    account=raw_acct or None,
                    employee_id=line.employee_id,
                    name=line.employee_name,
                    amount=line.net_pay,
                )
            ),
            None,
        )
        if matched_active is not None:
            skipped_paid += 1
            if first_active_conflict is None:
                first_active_conflict = matched_active
            continue
        if not raw_acct:
            raise InvalidOpenBankingRequestError(
                f"Ansatt {line.employee_name} mangler registrert bankkontonummer "
                "for lønnsutbetaling."
            )
        bank_country = _infer_bank_country(
            raw_acct,
            fallback_country=emp.country_code if emp is not None else None,
        )
        recipients.append(
            PayrollRecipientInput(
                name=line.employee_name[:140],
                account=raw_acct,
                amount=line.net_pay.quantize(ORE),
                currency="NOK",
                country=bank_country,
                message=f"Lønn {run.year}-{run.month:02d}",
                street=emp.address_line if emp is not None else None,
                city=emp.city if emp is not None else None,
                post_code=emp.postal_code if emp is not None else None,
                employee_id=line.employee_id,
            )
        )

    if not recipients:
        if first_active_conflict is not None:
            _raise_payroll_conflict(
                OutgoingPaymentConflict(
                    channel=first_active_conflict.channel,
                    status=first_active_conflict.status,
                    reference=first_active_conflict.reference,
                    instruction_id=first_active_conflict.instruction_id,
                    batch_id=first_active_conflict.batch_id,
                ),
                is_tax=False,
            )
        raise OpenBankingConflictError(
            "Lønnskjøringen har allerede en aktiv eller fullført bankbetaling."
        )

    pre_warnings: list[str] = []
    if skipped_paid > 0:
        pre_warnings.append(
            f"Hoppet over {skipped_paid} ansatt(e) som allerede har en aktiv eller fullført "
            "lønnsutbetaling. Oppretter ny utbetaling kun for gjenstående eller feilede "
            "mottakere."
        )

    cleaned_tax_kid = (forskuddstrekk_kid or "").strip() or None
    tax_due: date | None = None
    should_pay_tax = include_forskuddstrekk and run.total_forskuddstrekk > ZERO
    if should_pay_tax:
        if cleaned_tax_kid is not None and not kid_module.is_valid(cleaned_tax_kid):
            raise InvalidOpenBankingRequestError(
                f"KID-nummeret ({cleaned_tax_kid}) feilet MOD10/MOD11-kontroll."
            )
        tax_due = (
            forskuddstrekk_due_date
            if forskuddstrekk_due_date is not None
            else next_norwegian_business_day(effective_due_date + timedelta(days=1))
        )
        if tax_due < today:
            raise InvalidOpenBankingRequestError(
                "Forfallsdato for forskuddstrekk kan ikke ligge tilbake i tid. "
                "Velg dagens dato eller senere."
            )
        existing_tax = await _find_active_payroll_payment(
            db,
            company_id=company.id,
            payroll_run_id=run.id,
            purpose_code="TAXS",
        )
        if existing_tax is not None:
            if skipped_paid > 0:
                should_pay_tax = False
                pre_warnings.append(
                    "Forskuddstrekk for denne lønnskjøringen er allerede opprettet eller "
                    "betalt og ble hoppet over ved nytt forsøk på feilede lønnsmottakere."
                )
            else:
                _raise_payroll_conflict(existing_tax, is_tax=True)

    salary_res = await initiate_payroll(
        db,
        company=company,
        due_date=effective_due_date,
        recipients=recipients,
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        payroll_run_id=run.id,
        user_id=user_id,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
    )

    warnings = [*pre_warnings, *(w for w in salary_res.warnings if w not in pre_warnings)]
    forskuddstrekk_row: BankPaymentInstruction | None = None
    if should_pay_tax and tax_due is not None:
        resolved_acct_id = (
            salary_res.payroll_instruction.connected_account_id
            if salary_res.payroll_instruction is not None
            else (
                salary_res.international_instructions[0].connected_account_id
                if salary_res.international_instructions
                else connected_account_id
            )
        )
        resolved_consent_id = (
            salary_res.payroll_instruction.consent_id
            if salary_res.payroll_instruction is not None
            else (
                salary_res.international_instructions[0].consent_id
                if salary_res.international_instructions
                else consent_id
            )
        )
        tax_line = PaymentLineInput(
            creditor_name=pain001_module.SKATTEETATEN_NAME,
            creditor_account=pain001_module.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
            amount=run.total_forskuddstrekk.quantize(ORE),
            due_date=tax_due,
            currency="NOK",
            creditor_country="NO",
            kid=cleaned_tax_kid,
            message=(
                None
                if cleaned_tax_kid is not None
                else f"Forskuddstrekk {run.year}-{run.month:02d}"
            ),
            purpose_code="TAXS",
            payroll_run_id=run.id,
        )
        tax_res = await initiate_payments(
            db,
            company=company,
            items=[tax_line],
            psu=psu,
            connected_account_id=resolved_acct_id,
            consent_id=resolved_consent_id,
            user_id=user_id,
            now=now,
            client=client,
            post_io_verify=post_io_verify,
        )
        if tax_res.instructions:
            forskuddstrekk_row = tax_res.instructions[0]
        for msg in tax_res.warnings:
            if msg not in warnings:
                warnings.append(msg)

    requires_separate_sca = salary_res.requires_separate_sca or (
        salary_res.payroll_instruction is not None and forskuddstrekk_row is not None
    )
    if (
        salary_res.payroll_instruction is not None
        and forskuddstrekk_row is not None
        and not salary_res.requires_separate_sca
    ):
        warnings.append(
            "Lønnsutbetaling og forskuddstrekk til Skatteetaten må godkjennes i to separate "
            "BankID-signeringer."
        )

    await db.flush()
    return InitiatePayrollRunResult(
        payroll_instruction=salary_res.payroll_instruction,
        international_instructions=salary_res.international_instructions,
        forskuddstrekk_instruction=forskuddstrekk_row,
        requires_separate_sca=requires_separate_sca,
        timing_note=salary_res.timing_note,
        warnings=tuple(warnings),
    )
