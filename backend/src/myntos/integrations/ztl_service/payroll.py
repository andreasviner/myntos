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
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.holidays import next_norwegian_business_day
from myntos.domain.bank import pain001 as pain001_module
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.faktura import kid as kid_module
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
    _aggregate_payroll_status,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .gating import (
    require_payment_fee_agreement,
    require_plan_access,
)
from .payments import (
    _normalise_payment_account,
    _require_pis_onboarding,
    _resolve_active_consent_and_account,
    initiate_payments,
)
from .timing import evaluate_salary_timing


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

    domestic: list[PayrollRecipientInput] = []
    international: list[PayrollRecipientInput] = []
    for r in recipients:
        if r.amount <= ZERO:
            raise InvalidOpenBankingRequestError(f"Lønnsbeløp for {r.name} må være over null.")
        if r.country.strip().upper() == "NO" and r.currency.strip().upper() == "NOK":
            domestic.append(r)
        else:
            international.append(r)

    # Check available balance against total salary (Test #28).
    warnings: list[str] = []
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
            source_acct.balance_fetched_at = utc_now()
    except Exception:
        logger.debug("Pre-payroll balance check skipped for connected account %s", source_acct.id)

    total_nok_domestic = sum((r.amount.quantize(ORE) for r in domestic), ZERO)
    payroll_row: BankPaymentInstruction | None = None
    now_ts = utc_now()

    if domestic:
        src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
        if not src_bban:
            raise InvalidOpenBankingRequestError(
                "Norsk lønnsutbetaling krever at avsenderkontoen har et norsk 11-sifret BBAN."
            )
        tx_payloads: list[dict[str, Any]] = []
        tx_meta: list[dict[str, object]] = []
        for idx, rec in enumerate(domestic, start=1):
            to_type, to_val = _normalise_payment_account(
                rec.account, country_code="NO", bic_context=consent.bic
            )
            if to_type != "bban":
                raise InvalidOpenBankingRequestError(
                    f"Norsk lønn for {rec.name} krever norsk 11-sifret kontonummer (BBAN)."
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
            tx_meta.append(
                {
                    "endToEndId": e2e,
                    "name": rec.name.strip()[:70],
                    "account": to_val,
                    "amount": f"{rec.amount.quantize(ORE):.2f}",
                    "status": "Unsigned",
                    "statusReason": None,
                }
            )

        from_block: dict[str, Any] = {
            "account": {"bban": src_bban},
            "name": (company.name or "Selskap")[:70],
        }
        if company.orgnr:
            from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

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
        status_by_e2e = {t.end_to_end_id: t for t in created_pr.transactions}
        for entry in tx_meta:
            st = status_by_e2e.get(str(entry["endToEndId"]))
            if st is not None:
                entry["status"] = st.status
                entry["statusReason"] = st.status_reason

        overall_status = _aggregate_payroll_status(tx_meta)
        payroll_row = BankPaymentInstruction(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            kind=BankPaymentKind.PAYROLL.value,
            consent_id=consent.id,
            connected_account_id=source_acct.id,
            payroll_run_id=payroll_run_id,
            external_payment_id=created_pr.payroll_id[:128],
            end_to_end_id=f"PAYROLL-{uuid.uuid4().hex[:12].upper()}",
            source_account=src_bban[:34],
            source_currency="NOK",
            creditor_name=(
                domestic[0].name.strip()[:140] if len(domestic) == 1 else f"{len(domestic)} ansatte"
            ),
            creditor_account=str(tx_meta[0]["account"])[:34],
            creditor_country="NO",
            amount=total_nok_domestic,
            currency="NOK",
            due_date=due_date,
            remittance_type="payroll",
            message=timing_note[:255],
            purpose_code="SALA",
            status=overall_status,
            payroll_transactions_json=tx_meta,
            last_ztl_request_id=created_pr.ztl_request_id,
            last_status_at=now_ts,
            created_by_user_id=user_id,
            created_at=now_ts,
            updated_at=now_ts,
        )
        db.add(payroll_row)

    intl_rows: list[BankPaymentInstruction] = []
    if international:
        intl_inputs = [
            PaymentLineInput(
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
            )
            for rec in international
        ]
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

    recipients: list[PayrollRecipientInput] = []
    for line in payable_lines:
        emp = line.employee
        raw_acct = ((emp.bank_account if emp is not None else None) or "").strip()
        if not raw_acct:
            raise InvalidOpenBankingRequestError(
                f"Ansatt {line.employee_name} mangler registrert bankkontonummer "
                "for lønnsutbetaling."
            )
        emp_country = ((emp.country_code if emp is not None else None) or "NO").strip().upper()
        compact_acct = re.sub(r"[\s.-]+", "", raw_acct.upper())
        iban_match = _IBAN_PREFIX_RE.fullmatch(compact_acct)
        if emp_country == "NO" and iban_match is not None and iban_match.group(1) != "NO":
            emp_country = iban_match.group(1)
        recipients.append(
            PayrollRecipientInput(
                name=line.employee_name[:140],
                account=raw_acct,
                amount=line.net_pay.quantize(ORE),
                currency="NOK",
                country=emp_country,
                message=f"Lønn {run.year}-{run.month:02d}",
                street=emp.address_line if emp is not None else None,
                city=emp.city if emp is not None else None,
                post_code=emp.postal_code if emp is not None else None,
            )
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
    )

    warnings = list(salary_res.warnings)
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
