"""Workflow payment initiation for supplier invoices, MVA filings, and tax claims."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import (
    date,
    datetime,
)
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.db.session import release_db_before_io
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError
from myntos.domain.bank import pain001 as pain001_module
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
)
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mva import melding as mva_melding
from myntos.domain.mva.models import MvaFiling
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    _IBAN_PREFIX_RE,
    InitiatePaymentsResult,
    PaymentLineInput,
    PostIoVerify,
    _safe_quantize_amount,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._guards import (
    find_active_supplier_invoice_payment as _find_active_supplier_invoice_payment,
)
from ._guards import (
    raise_supplier_invoice_conflict as _raise_supplier_invoice_conflict,
)
from .gating import (
    require_payment_fee_agreement,
    require_plan_access,
)
from .payments import (
    _normalise_payment_account,
    initiate_payments,
)


def _supplier_invoice_fallback_message(inv: SupplierInvoice) -> str:
    """Short, bank-safe plain payment message referencing a supplier invoice number."""
    inv_no = (inv.invoice_number or "").strip()
    if not inv_no:
        return "Faktura"
    if inv_no.lower().startswith("faktura"):
        return inv_no[:140]
    return f"Faktura {inv_no}"[:140]


async def initiate_supplier_invoice_payments(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_ids: Sequence[int],
    psu: PsuContext,
    amounts: dict[int, Decimal] | None = None,
    creditor_accounts: dict[int, str] | None = None,
    creditor_bics: dict[int, str] | None = None,
    creditor_countries: dict[int, str] | None = None,
    messages: dict[int, str] | None = None,
    use_message_instead_of_kid: Sequence[int] | None = None,
    due_date: date | None = None,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePaymentsResult:
    """Initiate live PSD2 payment(s) for one or more open supplier invoices (human-only).

    Applies Myntos's accounting safety rules from :mod:`myntos.domain.bank.pain001`:
    - Strict company ownership check on every invoice (404 if missing or another company's).
    - Refuses credit notes, reversed invoices, already-paid bills, and overpayments.
    - Enforces purchase approval rules (``attestering``) before initiating bank payout.
    - Supports both Norwegian domestic NOK (BBAN + MOD10/MOD11 KID or message) and
      cross-border FX supplier invoices (IBAN/BIC + creditor address).
    """
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    unique_ids = list(dict.fromkeys(supplier_invoice_ids))
    if not unique_ids:
        raise InvalidOpenBankingRequestError("Velg minst en leverandørfaktura å betale.")
    if len(unique_ids) > 500:
        raise InvalidOpenBankingRequestError(
            "Du kan betale maksimalt 500 leverandørfakturaer samtidig."
        )

    loaded_invoices: list[SupplierInvoice] = []
    for inv_id in unique_ids:
        inv = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=inv_id
        )
        loaded_invoices.append(inv)

    today = oslo_now(now).date()
    settlement_map = await leverandor_service.settlements(
        db, company=company, invoices=loaded_invoices, today=today
    )
    amount_overrides = amounts or {}
    account_overrides = creditor_accounts or {}
    bic_overrides = creditor_bics or {}
    country_overrides = creditor_countries or {}
    message_overrides = messages or {}
    force_message_ids = set(use_message_instead_of_kid or ())

    lines: list[PaymentLineInput] = []
    for inv in loaded_invoices:
        if inv.is_credit_note:
            raise InvalidOpenBankingRequestError(
                f"Leverandørkreditnota {inv.invoice_number} kan ikke betales som utbetaling."
            )

        st = settlement_map[inv.id]
        if st.reversed_by_voucher_id is not None:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {inv.invoice_number} er reversert og kan ikke betales."
            )
        if st.outstanding <= ZERO:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {inv.invoice_number} er allerede betalt."
            )

        currency = (inv.currency or "NOK").strip().upper()
        override_amt = amount_overrides.get(inv.id)
        pay_amount = (
            _safe_quantize_amount(override_amt)
            if override_amt is not None
            else st.outstanding.quantize(ORE)
        )
        if pay_amount <= ZERO or pay_amount > st.outstanding:
            raise InvalidOpenBankingRequestError(
                f"Betalingsbeløpet for leverandørfaktura {inv.invoice_number} må være mellom "
                f"0,01 og gjenstående beløp ({st.outstanding:.2f} {currency})."
            )

        existing_payment = await _find_active_supplier_invoice_payment(
            db,
            company_id=company.id,
            supplier_invoice_id=inv.id,
            invoice_total=inv.gross_amount,
            requested_amount=pay_amount,
            invoice_currency=currency,
        )
        if existing_payment is not None:
            _raise_supplier_invoice_conflict(existing_payment, invoice_number=inv.invoice_number)

        raw_acct = (
            (account_overrides.get(inv.id) or "").strip()
            or (inv.supplier_bank_account or "").strip()
            or str(getattr(inv.party, "bank_account", None) or "").strip()
            or str(getattr(inv.party, "iban", None) or "").strip()
        )
        if not raw_acct:
            raise InvalidOpenBankingRequestError(
                f"Leverandørfaktura {inv.invoice_number} ({inv.party.name}) mangler "
                "leverandørens kontonummer."
            )
        try:
            await attestering_service.assert_supplier_invoice_approved_for_payment(
                db, company, inv, payment_account=raw_acct
            )
        except ApprovalRequiredBeforePaymentError as err:
            raise OpenBankingConflictError(str(err)) from err

        explicit_country = (country_overrides.get(inv.id) or "").strip().upper()
        party_country = (inv.party.country or "NO").strip().upper()
        compact_acct = re.sub(r"[\s.-]+", "", raw_acct.upper())
        iban_match = _IBAN_PREFIX_RE.fullmatch(compact_acct)
        if explicit_country:
            creditor_country = explicit_country
        elif party_country != "NO":
            creditor_country = party_country
        elif iban_match is not None and iban_match.group(1) != "NO":
            creditor_country = iban_match.group(1)
        else:
            creditor_country = "NO"

        raw_bic = (
            (bic_overrides.get(inv.id) or "").strip().upper()
            or str(getattr(inv.party, "bic", None) or "").strip().upper()
            or None
        )

        ref_clean = (inv.payment_reference or "").strip()
        explicit_msg = (message_overrides.get(inv.id) or "").strip()
        force_message = inv.id in force_message_ids or bool(explicit_msg)
        fallback_msg = _supplier_invoice_fallback_message(inv)
        is_domestic_nok = creditor_country == "NO" and currency == "NOK"
        kid_val: str | None = None
        msg_val: str | None = None
        ocr_fallback_msg: str | None = None
        if not force_message and is_domestic_nok and ref_clean and kid_module.is_valid(ref_clean):
            kid_val = ref_clean
            ocr_fallback_msg = fallback_msg
        elif explicit_msg:
            msg_val = explicit_msg[:140]
        elif force_message:
            msg_val = fallback_msg
        else:
            msg_val = (ref_clean or fallback_msg)[:140]

        effective_due = due_date if due_date is not None else max(inv.due_date, today)
        lines.append(
            PaymentLineInput(
                creditor_name=inv.party.name[:140],
                creditor_account=raw_acct,
                amount=pay_amount,
                due_date=effective_due,
                currency=currency,
                creditor_country=creditor_country,
                creditor_bic=raw_bic,
                kid=kid_val,
                message=msg_val,
                purpose_code="SUPP",
                creditor_street=inv.party.address_line,
                creditor_city=inv.party.city,
                creditor_post_code=inv.party.postal_code,
                supplier_invoice_id=inv.id,
                ocr_fallback_message=ocr_fallback_msg,
            )
        )

    return await initiate_payments(
        db,
        company=company,
        items=lines,
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        user_id=user_id,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
    )


async def initiate_mva_filing_payment(
    db: AsyncSession,
    *,
    company: Company,
    filing_id: int,
    psu: PsuContext,
    due_date: date | None = None,
    amount: Decimal | None = None,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    storage: DocumentStorage | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePaymentsResult:
    """Initiate a live PSD2 VAT payment (``VATX``) from a filed MVA return's payment info."""
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    filing = await db.scalar(
        select(MvaFiling)
        .where(MvaFiling.id == filing_id, MvaFiling.company_id == company.id)
        .options(selectinload(MvaFiling.documents))
    )
    if filing is None:
        raise OpenBankingNotFoundError("Fant ikke mva-meldingen for dette selskapet.")

    pay_account = (filing.payment_account or "").strip() or None
    pay_kid = (filing.payment_kid or "").strip() or None
    pay_amount = filing.payment_amount
    pay_due = filing.payment_due

    if (pay_account is None or pay_kid is None or pay_amount is None) and storage is not None:
        payment_doc = next(
            (doc for doc in filing.documents if doc.data_type == "betalingsinformasjon"),
            None,
        )
        if payment_doc is not None:
            payment_doc_key = payment_doc.storage_key
            payment_doc_id = payment_doc.id
            await release_db_before_io(db)
            try:
                raw_xml = await storage.load(payment_doc_key)
                parsed_pay = mva_melding.parse_payment(raw_xml)
            except Exception:
                logger.exception("Failed to load or parse MVA payment document %s", payment_doc_id)
                parsed_pay = None
            if parsed_pay is not None:
                pay_account = pay_account or (parsed_pay.kontonummer or "").strip() or None
                pay_kid = pay_kid or (parsed_pay.kid or "").strip() or None
                if pay_amount is None:
                    pay_amount = parsed_pay.beloep
                if pay_due is None:
                    pay_due = parsed_pay.betalingsfrist

    if pay_amount is None and pay_account is None and pay_kid is None:
        raise OpenBankingConflictError(
            "Mva-meldingen har ikke mottatt betalingsinformasjon fra Skatteetaten ennå."
        )
    if pay_amount is not None and pay_amount <= ZERO:
        raise InvalidOpenBankingRequestError(
            "Mva-meldingen viser beløp til gode eller null å betale og skal ikke betales via bank."
        )
    if not pay_account:
        raise InvalidOpenBankingRequestError(
            "Mva-meldingen mangler kontonummer i betalingsinformasjonen fra Skatteetaten."
        )
    if not pay_kid:
        raise InvalidOpenBankingRequestError(
            "Mva-meldingen mangler KID-nummer i betalingsinformasjonen fra Skatteetaten."
        )

    effective_amount = (
        _safe_quantize_amount(amount)
        if amount is not None
        else (_safe_quantize_amount(pay_amount) if pay_amount is not None else ZERO)
    )
    if effective_amount <= ZERO:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")

    today = oslo_now(now).date()
    effective_due = (
        due_date
        if due_date is not None
        else (max(pay_due, today) if pay_due is not None else today)
    )
    line = PaymentLineInput(
        creditor_name=pain001_module.SKATTEETATEN_NAME,
        creditor_account=pay_account,
        amount=effective_amount,
        due_date=effective_due,
        currency="NOK",
        creditor_country="NO",
        kid=pay_kid,
        message=None,
        purpose_code="VATX",
        mva_filing_id=filing.id,
    )
    return await initiate_payments(
        db,
        company=company,
        items=[line],
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        user_id=user_id,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
    )


async def initiate_tax_claim_payment(
    db: AsyncSession,
    *,
    company: Company,
    creditor_account: str,
    amount: Decimal,
    due_date: date,
    psu: PsuContext,
    kid: str | None = None,
    description: str | None = None,
    creditor_name: str = pain001_module.SKATTEETATEN_NAME,
    purpose_code: Literal["TAXS", "VATX"] = "TAXS",
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> InitiatePaymentsResult:
    """Initiate a live PSD2 domestic payment (``TAXS`` / ``VATX``) for a Skatteetaten claim."""
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    acct_type, norm_acct = _normalise_payment_account(
        creditor_account,
        country_code="NO",
        bic_context=None,
    )
    if acct_type != "bban":
        raise InvalidOpenBankingRequestError(
            "Skattekrav må betales til et norsk 11-sifret kontonummer."
        )

    quantized_amount = _safe_quantize_amount(amount)
    if quantized_amount <= ZERO:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")

    cleaned_kid = (kid or "").strip() or None
    if cleaned_kid is not None and not kid_module.is_valid(cleaned_kid):
        raise InvalidOpenBankingRequestError(
            f"KID-nummeret ({cleaned_kid}) feilet MOD10/MOD11-kontroll."
        )
    cleaned_desc = (description or "").strip() or None
    cleaned_name = (creditor_name or pain001_module.SKATTEETATEN_NAME).strip() or (
        pain001_module.SKATTEETATEN_NAME
    )

    line = PaymentLineInput(
        creditor_name=cleaned_name[:140],
        creditor_account=norm_acct,
        amount=quantized_amount,
        due_date=due_date,
        currency="NOK",
        creditor_country="NO",
        kid=cleaned_kid,
        message=(
            None if cleaned_kid is not None else (cleaned_desc or "Skattekrav Skatteetaten")[:140]
        ),
        purpose_code=purpose_code,
    )
    return await initiate_payments(
        db,
        company=company,
        items=[line],
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        user_id=user_id,
        now=now,
        client=client,
        post_io_verify=post_io_verify,
    )
