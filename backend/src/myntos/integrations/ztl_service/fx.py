"""Cross-border FX progress proof PDFs, archiving, and pre-flight validation."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
)
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
)
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import ztl
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    ZtlClient,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    FxValidationResult,
    PaymentLineInput,
    PaymentProgressPdfResult,
    PostIoVerify,
    _safe_quantize_amount,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from .consents import (
    get_company_consent,
    get_connected_account,
)
from .gating import require_plan_access
from .onboarding import (
    _resolve_company_orgnr,
    get_latest_onboarding,
)
from .payments import (
    _build_creditor_cross_border_address,
    _build_debtor_cross_border_address,
    _normalise_payment_account,
    _resolve_active_consent_and_account,
)
from .timing import evaluate_cross_border_timing


def _require_progress_pdf_eligible(instr: BankPaymentInstruction) -> str:
    """Validate that a payment instruction has a downloadable ZTL FX progress PDF."""
    if not instr.external_payment_id:
        raise OpenBankingConflictError(
            "Betalingen mangler ekstern betalings-ID hos ZTL og har ikke betalingsbevis."
        )
    if instr.kind != BankPaymentKind.CROSS_BORDER.value:
        raise OpenBankingConflictError(
            "Betalingsbevis (PDF) fra ZTL er kun tilgjengelig for utenlandsbetalinger (FX)."
        )
    if instr.status not in {"InProgress", "Completed"}:
        raise OpenBankingConflictError(
            "Betalingsbevis (PDF) er kun tilgjengelig når utenlandsbetalingen har status "
            f"«InProgress» eller «Completed» (nåværende status: «{instr.status}»)."
        )
    return instr.external_payment_id


async def download_payment_progress_pdf(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    persist_request_id: bool = False,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> PaymentProgressPdfResult:
    """Download the ZTL FX payment progress proof PDF for a cross-border instruction."""
    from .approvals import get_payment_instruction

    instr = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    external_id = _require_progress_pdf_eligible(instr)
    safe_e2e = re.sub(
        r"[^A-Za-z0-9._-]+", "-", (instr.end_to_end_id or str(instr.id)).strip()
    ).strip("-") or str(instr.id)
    filename = f"betalingsbevis-{safe_e2e}.pdf"
    await release_db_before_io(db)
    pdf_bytes, req_id = await client.get_payment_progress_pdf(external_id)
    if post_io_verify is not None:
        await post_io_verify(bool(persist_request_id and req_id))
    if persist_request_id and req_id:
        locked_instr = await db.scalar(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.id == instruction_id,
                BankPaymentInstruction.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_instr is not None:
            locked_instr.last_ztl_request_id = req_id
            instr = locked_instr
            await db.flush()
    return PaymentProgressPdfResult(
        instruction=instr,
        pdf_bytes=pdf_bytes,
        filename=filename,
        ztl_request_id=req_id,
    )


async def archive_payment_progress_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    instruction_id: int,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> tuple[dokumentarkiv_service.DocumentView, BankPaymentInstruction, str | None]:
    """Download a ZTL FX payment proof PDF and store it in the company's dokumentarkiv."""
    downloaded = await download_payment_progress_pdf(
        db,
        company=company,
        instruction_id=instruction_id,
        persist_request_id=False,
        client=client,
        post_io_verify=post_io_verify,
    )
    instr = downloaded.instruction
    title = (
        f"Betalingsbevis {instr.creditor_name} "
        f"({instr.amount:.2f} {instr.currency}, {instr.due_date.isoformat()})"
    )[:200]
    doc = await dokumentarkiv_service.upload_document(
        db,
        storage,
        company=company,
        content=downloaded.pdf_bytes,
        filename=downloaded.filename,
        title=title,
        party_id=None,
        loan_id=None,
        contract_id=None,
        uploaded_by_user_id=user_id,
    )
    if post_io_verify is not None:
        await post_io_verify(True)
    if downloaded.ztl_request_id:
        locked_instr = await db.scalar(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.id == instruction_id,
                BankPaymentInstruction.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_instr is not None:
            locked_instr.last_ztl_request_id = downloaded.ztl_request_id
            instr = locked_instr
            await db.flush()
    view = await dokumentarkiv_service.describe(db, company=company, document_id=doc.id)
    return view, instr, downloaded.ztl_request_id


def _build_fx_validation_payload(
    *,
    company: Company,
    orgnr: str,
    src_bban: str,
    src_bic: str,
    src_currency: str,
    item: PaymentLineInput,
    end_to_end_id: str,
    bic_context: str | None = None,
) -> dict[str, Any]:
    """Build a ZTL ``QuoteRequest`` payload for ``POST /api/fx/payments/validate``."""
    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=bic_context,
    )
    to_acct: dict[str, Any]
    if to_type == "iban":
        to_acct = {"iban": to_val}
        if item.creditor_bic:
            to_acct["bic"] = item.creditor_bic.strip().upper()
    else:
        if not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        to_acct = {
            "bban": to_val,
            "bic": item.creditor_bic.strip().upper(),
        }
        if item.clearing_code:
            to_acct["clearingCode"] = item.clearing_code.strip()

    from_addr = _build_debtor_cross_border_address(company)
    to_addr = _build_creditor_cross_border_address(item)

    remit: dict[str, Any] = {
        "unstructured": (item.message or item.kid or "Payment")[:140],
    }
    if item.kid and item.kid.strip():
        remit["structured"] = item.kid.strip()[:35]
    if item.regulatory_reporting_code or item.regulatory_reporting_info:
        add_info: list[dict[str, str]] = []
        if item.regulatory_reporting_code:
            add_info.append({"type": "Purpose", "value": item.regulatory_reporting_code.strip()})
        if item.regulatory_reporting_info:
            add_info.append(
                {"type": "Reason", "value": item.regulatory_reporting_info.strip()[:140]}
            )
        remit["additionalInformation"] = add_info

    return {
        "metadata": {
            "organizationCountryCode": "NO",
            "organizationNumber": orgnr,
            "endToEndId": end_to_end_id,
        },
        "from": {
            "bban": src_bban,
            "bic": src_bic,
            "contactInformation": {
                "name": (company.name or "Selskap")[:70],
                "address": from_addr,
            },
            "currency": src_currency.strip().upper(),
            "country": "NO",
        },
        "to": {
            "account": to_acct,
            "contactInformation": {
                "name": item.creditor_name.strip()[:70],
                "address": to_addr,
            },
        },
        "amount": {
            "amount": f"{_safe_quantize_amount(item.amount):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "remittanceInformation": remit,
    }


async def validate_cross_border_payment_preflight(
    db: AsyncSession,
    *,
    company: Company,
    item: PaymentLineInput,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    allow_psd2_account_lookup: bool = True,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> FxValidationResult:
    """Validate a cross-border FX payment against local cutoff rules and ZTL before initiation."""
    await require_plan_access(db, company=company, now=now)
    src_bban = ""
    src_bic = ""
    src_currency = "NOK"
    bic_context: str | None = None

    if allow_psd2_account_lookup:
        if connected_account_id is not None:
            acct = await get_connected_account(
                db, company=company, connected_account_id=connected_account_id
            )
            src_bban = re.sub(r"[\s.-]+", "", acct.bban or "")
            src_bic = (
                (acct.bic or (acct.consent.bic if acct.consent else None) or "").strip().upper()
            )
            src_currency = (acct.currency or "NOK").strip().upper()
            bic_context = acct.consent.bic if acct.consent else acct.bic
        elif consent_id is not None:
            consent = await get_company_consent(db, company=company, consent_id=consent_id)
            bic_context = consent.bic
            acct_row = next(iter(consent.connected_accounts), None)
            if acct_row is not None:
                src_bban = re.sub(r"[\s.-]+", "", acct_row.bban or "")
                src_bic = (acct_row.bic or consent.bic or "").strip().upper()
                src_currency = (acct_row.currency or "NOK").strip().upper()
            else:
                src_bic = (consent.bic or "").strip().upper()
        else:
            try:
                consent, acct = await _resolve_active_consent_and_account(db, company=company)
                src_bban = re.sub(r"[\s.-]+", "", acct.bban or "")
                src_bic = (acct.bic or consent.bic or "").strip().upper()
                src_currency = (acct.currency or "NOK").strip().upper()
                bic_context = consent.bic
            except OpenBankingConsentRequiredError:
                pass

    if not src_bban or not src_bic:
        primary_ba = await db.scalar(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id.asc())
            .limit(1)
        )
        if primary_ba is not None:
            src_bban = src_bban or re.sub(r"[\s.-]+", "", primary_ba.account or "")
            src_bic = src_bic or (primary_ba.bic or "").strip().upper()
            src_currency = (primary_ba.currency or src_currency or "NOK").strip().upper()

    if not src_bban or not src_bic:
        raise InvalidOpenBankingRequestError(
            "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
        )

    latest_ob = (
        await get_latest_onboarding(db, company=company)
        if ztl.resolve_environment() == "sandbox"
        else None
    )
    orgnr_override = latest_ob.organization_number if latest_ob is not None else None
    orgnr = _resolve_company_orgnr(
        company, organization_number_override=orgnr_override, country_code="NO"
    )

    local_errors: list[str] = []
    warnings: list[str] = []
    is_forward = False
    today = oslo_now(now).date()

    if not item.creditor_name.strip():
        local_errors.append("Mottakers navn mangler.")
    try:
        if _safe_quantize_amount(item.amount) <= ZERO:
            local_errors.append("Betalingsbeløpet må være større enn null.")
    except InvalidOpenBankingRequestError:
        local_errors.append("Betalingsbeløpet må være større enn null.")
    if item.due_date < today:
        local_errors.append(
            "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere."
        )
    else:
        try:
            is_forward, fx_notices = evaluate_cross_border_timing(item.due_date, now=now)
            warnings.extend(fx_notices)
        except InvalidOpenBankingRequestError as err:
            local_errors.append(str(err))

    e2e = (item.end_to_end_id or f"VAL-{uuid.uuid4().hex[:16].upper()}")[:35]
    try:
        payload = _build_fx_validation_payload(
            company=company,
            orgnr=orgnr,
            src_bban=src_bban,
            src_bic=src_bic,
            src_currency=src_currency,
            item=item,
            end_to_end_id=e2e,
            bic_context=bic_context,
        )
    except InvalidOpenBankingRequestError as err:
        local_errors.append(str(err))
        return FxValidationResult(
            valid=False,
            errors=tuple(local_errors),
            warnings=tuple(warnings),
            is_forward=is_forward,
            ztl_request_id=None,
        )

    if local_errors:
        return FxValidationResult(
            valid=False,
            errors=tuple(local_errors),
            warnings=tuple(warnings),
            is_forward=is_forward,
            ztl_request_id=None,
        )

    await release_db_before_io(db)
    valid, remote_errors, req_id = await client.validate_fx_payment(payload)
    if post_io_verify is not None:
        await post_io_verify(False)
    return FxValidationResult(
        valid=valid,
        errors=tuple(remote_errors),
        warnings=tuple(warnings),
        is_forward=is_forward,
        ztl_request_id=req_id,
    )
