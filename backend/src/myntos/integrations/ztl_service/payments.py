"""Outgoing domestic & cross-border/FX payment initiation and batch handoff."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import (
    date,
    datetime,
    time,
    timedelta,
)
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
    OpenBankingOcrNotSupportedError,
    OpenBankingOnboardingRequiredError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchStatus,
)
from myntos.domain.bank.service import _cut
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import (
    validate_bank_account,
    validate_iban,
)
from myntos.domain.ledger.errors import InvalidBankAccountError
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
    _SANDBOX_MOCK_ACCOUNT_RE,
    _SANDBOX_MOCK_BIC,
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


def _normalise_payment_account(
    raw: str,
    *,
    country_code: str,
    bic_context: str | None,
) -> tuple[str, str]:
    """Validate and classify a recipient account as ``("bban", val)`` or ``("iban", val)``."""
    cleaned = re.sub(r"[\s.-]+", "", (raw or "").strip().upper())
    if not cleaned:
        raise InvalidOpenBankingRequestError(
            "Mottakers kontonummer mangler. Oppgi et gyldig kontonummer eller IBAN."
        )
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", cleaned):
        try:
            validate_iban(cleaned)
        except InvalidBankAccountError as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig IBAN-kontonummer ({cleaned}). Kontroller kontrollsifrene."
            ) from error
        return "iban", cleaned

    cc = country_code.strip().upper()
    if cc == "NO":
        if not re.fullmatch(r"\d{11}", cleaned):
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}). Et norsk kontonummer må ha 11 sifre."
            )
        try:
            validate_bank_account(cleaned)
        except Exception as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}): kontrollsifferet (mod-11) stemmer ikke."
            ) from error
        return "bban", cleaned

    # Sandbox Denmark mock bank trigger accounts (99990000000001..12) or non-NO BBAN.
    if (
        ztl.resolve_environment() == "sandbox"
        and bic_context == _SANDBOX_MOCK_BIC
        and _SANDBOX_MOCK_ACCOUNT_RE.fullmatch(cleaned)
    ):
        return "bban", cleaned

    if re.fullmatch(r"[A-Z0-9]{6,34}", cleaned):
        return "bban", cleaned

    raise InvalidOpenBankingRequestError(f"Ugyldig kontonummerformat ({raw}).")


def _build_domestic_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_acct_obj: dict[str, str]
    if source_acct.bban:
        src_acct_obj = {"type": "bban", "bban": re.sub(r"[\s.-]+", "", source_acct.bban)}
    elif source_acct.iban:
        src_acct_obj = {"type": "iban", "iban": re.sub(r"[\s.-]+", "", source_acct.iban.upper())}
    else:
        raise InvalidOpenBankingRequestError("Avsenderkonto mangler BBAN og IBAN.")

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    # Domestic Norwegian NOK payments (especially with OCR/KID) run on domestic
    # NICS rails using an 11-digit BBAN. Unwrap a Norwegian IBAN (NO + 2 check
    # digits + 11-digit BBAN) to BBAN so the bank accepts KID and domestic
    # clearing even if an incoming supplier EHF carried a Norwegian IBAN.
    if (
        to_type == "iban"
        and item.currency.strip().upper() == "NOK"
        and item.creditor_country.strip().upper() == "NO"
        and to_val.startswith("NO")
        and len(to_val) == 15
        and to_val[4:].isdigit()
    ):
        try:
            to_val = validate_bank_account(to_val[4:])
            to_type = "bban"
        except InvalidBankAccountError:
            pass
    to_acct_obj = {"type": to_type, to_type: to_val}

    from_block: dict[str, Any] = {
        "account": src_acct_obj,
        "contactInformation": {"name": (company.name or "Selskap")[:70]},
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
        "to": {
            "account": to_acct_obj,
            "contactInformation": {"name": item.creditor_name.strip()[:70]},
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "purposeCode": item.purpose_code or "SUPP",
    }
    if item.kid and item.kid.strip():
        payload["remittanceInformation"] = {"type": "ocr", "value": item.kid.strip()}
    elif item.message and item.message.strip():
        payload["remittanceInformation"] = {"type": "message", "value": item.message.strip()}
    return payload


def _build_cross_border_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
    src_bic = (source_acct.bic or consent.bic or "").strip().upper()
    if not src_bban or not src_bic:
        raise InvalidOpenBankingRequestError(
            "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
        )

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    if to_type == "iban":
        to_acct: dict[str, Any] = {"type": "iban", "iban": to_val}
        if item.creditor_bic:
            to_acct["bic"] = item.creditor_bic.strip().upper()
    else:
        if not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        to_acct = {
            "type": "bban",
            "bban": to_val,
            "bic": item.creditor_bic.strip().upper(),
        }
        if item.clearing_code:
            to_acct["clearingCode"] = item.clearing_code.strip()

    from_addr = {
        "streetName": (company.address_line or "Storgata")[:70],
        "buildingNumber": "1",
        "city": (company.city or "Oslo")[:35],
        "postCode": (company.postal_code or "0150")[:16],
        "country": "NO",
    }
    to_addr = {
        "streetName": (item.creditor_street or "Main Street")[:70],
        "buildingNumber": (item.creditor_building_number or "1")[:16],
        "city": (item.creditor_city or "City")[:35],
        "postCode": (item.creditor_post_code or "1000")[:16],
        "country": item.creditor_country.strip().upper(),
    }

    from_block: dict[str, Any] = {
        "account": {"type": "bban", "bic": src_bic, "bban": src_bban},
        "contactInformation": {
            "name": (company.name or "Selskap")[:70],
            "address": from_addr,
        },
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
        "to": {
            "account": to_acct,
            "contactInformation": {
                "name": item.creditor_name.strip()[:70],
                "address": to_addr,
            },
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "remittanceInformation": {
            "message": (item.message or item.kid or "Payment")[:140],
        },
    }
    if item.regulatory_reporting_code:
        reg: dict[str, str] = {"code": item.regulatory_reporting_code.strip()}
        if item.regulatory_reporting_info:
            reg["information"] = item.regulatory_reporting_info.strip()[:140]
        payload["regulatoryReporting"] = reg
    return payload


def _is_cross_border(item: PaymentLineInput, *, source_currency: str) -> bool:
    return (
        item.creditor_country.strip().upper() != "NO"
        or item.currency.strip().upper() != source_currency.strip().upper()
    )


def _validate_line_basic(
    item: PaymentLineInput,
    *,
    consent: BankConsent,
    source_currency: str,
    constraints: ztl.ZtlBankConstraint | None,
    today: date,
) -> bool:
    """Validate basic payment fields before sending to ZTL; returns True when cross-border."""
    if not item.creditor_name.strip():
        raise InvalidOpenBankingRequestError("Mottakers navn mangler.")
    if item.amount <= ZERO:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")
    if item.due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere."
        )
    if item.kid and item.message:
        raise InvalidOpenBankingRequestError(
            "Oppgi enten KID eller betalingsmelding, ikke begge deler samtidig."
        )
    if item.kid and item.kid.strip() and not kid_module.is_valid(item.kid.strip()):
        raise InvalidOpenBankingRequestError(
            f"KID-nummeret ({item.kid.strip()}) feilet MOD10/MOD11-kontroll."
        )
    _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    cross_border = _is_cross_border(item, source_currency=source_currency)
    if not cross_border and constraints is not None and item.message:
        max_len = constraints.max_unstructured_remittance_length
        if max_len > 0 and len(item.message.strip()) > max_len:
            raise InvalidOpenBankingRequestError(
                f"Betalingsmeldingen er for lang for valgt bank (maks {max_len} tegn)."
            )
    return cross_border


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

    # Validate all lines up front for past due dates, account format, and weekend closures
    # (Tests #19, #20, #21, #32, #33), plus company ownership of any linked records.
    for item in items:
        if item.supplier_invoice_id is not None:
            owned_inv = await db.scalar(
                select(SupplierInvoice.id).where(
                    SupplierInvoice.id == item.supplier_invoice_id,
                    SupplierInvoice.company_id == company.id,
                )
            )
            if owned_inv is None:
                raise OpenBankingNotFoundError(
                    "Fant ikke leverandørfakturaen som betalingen peker på."
                )
        if item.mva_filing_id is not None:
            owned_mva = await db.scalar(
                select(MvaFiling.id).where(
                    MvaFiling.id == item.mva_filing_id,
                    MvaFiling.company_id == company.id,
                )
            )
            if owned_mva is None:
                raise OpenBankingNotFoundError("Fant ikke mva-meldingen som betalingen peker på.")
        if item.payroll_run_id is not None:
            owned_run = await db.scalar(
                select(PayrollRun.id).where(
                    PayrollRun.id == item.payroll_run_id,
                    PayrollRun.company_id == company.id,
                )
            )
            if owned_run is None:
                raise OpenBankingNotFoundError("Fant ikke lønnskjøringen som betalingen peker på.")
        cross_border = _validate_line_basic(
            item,
            consent=consent,
            source_currency=source_acct.currency,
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
            created_rows.append(row)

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
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePaymentsResult:
    """Send an approved Myntos ``PaymentBatch`` directly to ZTL V2 as live PSD2 payments."""
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .options(selectinload(PaymentBatch.items))
    )
    if batch is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsbunten for dette selskapet.")
    if batch.status not in {PaymentBatchStatus.GODKJENT.value, PaymentBatchStatus.EKSPORTERT.value}:
        raise OpenBankingConflictError(
            "Betalingsbunten må godkjennes i Myntos før den kan sendes direkte til banken via PSD2."
        )

    lines = [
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
        for item in batch.items
    ]
    res = await initiate_payments(
        db,
        company=company,
        items=lines,
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        payment_batch_id=batch.id,
        user_id=user_id,
        now=now,
        client=client,
    )
    if res.succeeded_count > 0:
        batch.status = PaymentBatchStatus.SENDT.value
        await db.flush()
    return res
