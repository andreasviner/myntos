"""ISO 20022 ``pain.001.001.03`` payment file builder, two-person approval workflow,
and ``pain.002.001.03`` bank payment status report parser (remittering).

Builds Norwegian domestic (BBAN/KID/NURG/SALA/TAXS) and SEPA (IBAN/EUR)
``CstmrCdtTrfInitn`` XML files from:

1. Open supplier invoices on account ``2400``
   (:class:`~myntos.domain.leverandor.models.SupplierInvoice`),
2. Posted payroll runs (:class:`~myntos.domain.lonn.models.PayrollRun`: employee net salaries
   plus direct Skatteetaten ``forskuddstrekk`` to account ``76940524802`` per the 2026
   «Fremtidens innkreving» rules), and
3. Manual tax, MVA, or custom payment lines.

Every Norwegian 11-digit account number is mod-11 verified before persisting and again
before XML emission. Every KID is validated against MOD10/MOD11 and emitted inside
``Strd/CdtrRefInf/Ref`` (never mixed with ``Ustrd`` on Norwegian domestic KID transfers).
"""

from __future__ import annotations

import hashlib
import re
import secrets
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    InvalidPain002Error,
    InvalidPaymentBatchError,
    PaymentBatchNotFoundError,
    PaymentBatchStateError,
    SelfApprovalForbiddenError,
)
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import (
    format_bank_account,
    validate_bank_account,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import (
    BankAccountNotFoundError,
    InvalidBankAccountError,
    InvalidCountryCodeError,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.errors import PayrollRunNotFoundError
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus

PAIN001_NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
_PAIN002_NS = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:pain\.002\.001\.(\d{2})$")

# Skatteetaten's direct withholding-tax collection account (effective 2026-01-01).
SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT = "76940524802"
SKATTEETATEN_NAME = "Skatteetaten"

MAX_BATCH_ITEMS = 500

# ISO 20022 pain.002 status code classification.
_SETTLED_CODES = frozenset({"ACSC", "ACCC"})
_ACCEPTED_CODES = frozenset({"ACCP", "ACSP", "ACTC", "ACWC", "PDNG", "RCVD"})
_REJECTED_CODES = frozenset({"RJCT", "CANC"})


@dataclass(frozen=True)
class SupplierItemInput:
    """Optional overrides when adding a supplier invoice to a payment batch."""

    supplier_invoice_id: int
    amount: Decimal | None = None
    creditor_account: str | None = None
    creditor_bic: str | None = None
    creditor_country: str | None = None
    use_message: bool = False
    remittance_info: str | None = None


@dataclass(frozen=True)
class ManualPaymentInput:
    """Manual tax, MVA, or custom payment line inside a payment batch."""

    item_kind: PaymentItemKind
    creditor_name: str
    creditor_account: str
    amount: Decimal
    currency: str = camt.NOK
    creditor_bic: str | None = None
    creditor_country: str = "NO"
    kid: str | None = None
    remittance_info: str | None = None
    due_date: date | None = None


@dataclass(frozen=True)
class ParsedPain002TxStatus:
    """Status of one credit transfer instruction inside a ``pain.002`` bank report."""

    original_end_to_end_id: str
    status_code: str
    reason_code: str | None
    additional_info: str | None


@dataclass(frozen=True)
class ParsedPain002Report:
    """Parsed ISO 20022 ``pain.002`` (``CstmrPmtStsRpt``) bank status feedback."""

    message_id: str | None
    original_message_id: str | None
    group_status: str | None
    group_reason: str | None
    transactions: tuple[ParsedPain002TxStatus, ...]


# --- Account & remittance validation --------------------------------------------


def validate_creditor_account(raw_account: str, *, country: str = "NO") -> tuple[str, bool]:
    """Validate and normalise a creditor account; returns ``(normalised, is_iban)``.

    Norwegian domestic accounts (11 digits or Norwegian IBAN) are mod-11 checked
    and stored as 11 bare digits (``is_iban=False``). Foreign IBANs (e.g. SEPA)
    are mod-97 checked and stored as compact uppercase IBAN (``is_iban=True``).
    """
    cleaned = re.sub(r"[\s.\-]", "", raw_account.strip()).upper()
    if not cleaned:
        raise InvalidPaymentBatchError("mottakers kontonummer mangler")
    if cleaned.startswith("NO") or (cleaned.isdigit() and country.upper() == "NO"):
        try:
            return validate_bank_account(cleaned), False
        except InvalidBankAccountError as error:
            raise InvalidPaymentBatchError(str(error)) from error
    if len(cleaned) >= 15 and cleaned[:2].isalpha():
        try:
            return validate_iban(cleaned), True
        except InvalidBankAccountError as error:
            raise InvalidPaymentBatchError(str(error)) from error
    try:
        return validate_bank_account(cleaned), False
    except InvalidBankAccountError as error:
        raise InvalidPaymentBatchError(str(error)) from error


def _clean_kid(raw_kid: str | None) -> str | None:
    if raw_kid is None:
        return None
    cleaned = raw_kid.strip()
    if not cleaned:
        return None
    if not kid_module.is_valid(cleaned):
        raise InvalidPaymentBatchError(
            f"KID «{cleaned}» har ugyldig format eller feil kontrollsiffer (MOD10/MOD11)"
        )
    return cleaned


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed[:max_len] if collapsed else None


def _clean_country(raw_country: str | None) -> str:
    if raw_country is None or not raw_country.strip():
        return "NO"
    try:
        return validate_country_code(raw_country)
    except InvalidCountryCodeError as error:
        raise InvalidPaymentBatchError(str(error)) from error


def _clean_bic(raw_bic: str | None) -> str | None:
    if raw_bic is None or not raw_bic.strip():
        return None
    try:
        return validate_bic(raw_bic)
    except InvalidBankAccountError as error:
        raise InvalidPaymentBatchError(str(error)) from error


def _is_iban(account: str) -> bool:
    return len(account) >= 15 and account[:2].isalpha()


# --- ISO 20022 pain.001.001.03 XML builder --------------------------------------


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrib: str) -> ET.Element:
    elem = ET.SubElement(parent, f"{{{PAIN001_NAMESPACE}}}{tag}", attrib)
    if text is not None:
        elem.text = text
    return elem


def _payment_group_key(item: PaymentBatchItem) -> tuple[str, str]:
    """Group items into ISO 20022 PmtInf blocks by (currency, category)."""
    ccy = item.currency.upper()
    if ccy == "EUR" and _is_iban(item.creditor_account):
        return (ccy, "SEPA")
    if item.item_kind == PaymentItemKind.NETTOLONN.value:
        return (ccy, "SALA")
    if item.item_kind in {
        PaymentItemKind.FORSKUDDSTREKK.value,
        PaymentItemKind.MVA.value,
        PaymentItemKind.SKATT.value,
    }:
        return (ccy, "TAXS")
    return (ccy, "NURG")


def build_pain001_xml(
    *,
    batch: PaymentBatch,
    company: Company,
    source_account: CompanyBankAccount,
    items: Sequence[PaymentBatchItem],
    created_at: datetime | None = None,
) -> bytes:
    """Build a valid ISO 20022 ``pain.001.001.03`` XML payment initiation file.

    Re-validates the debtor account and every creditor account (mod-11 for
    Norwegian BBAN, mod-97 for SEPA/international IBAN) before serialising so
    an invalid account number can never reach a bank file.
    """
    if not items:
        raise InvalidPaymentBatchError("betalingsbunten har ingen betalingslinjer å eksportere")

    debtor_bban = validate_bank_account(source_account.account)
    debtor_iban = validate_iban(source_account.iban) if source_account.iban else None
    debtor_bic = validate_bic(source_account.bic) if source_account.bic else None

    for item in items:
        validate_creditor_account(item.creditor_account, country=item.creditor_country)
        if item.creditor_bic:
            try:
                validate_bic(item.creditor_bic)
            except InvalidBankAccountError as error:
                raise InvalidPaymentBatchError(str(error)) from error
        if item.amount <= ZERO:
            raise InvalidPaymentBatchError(f"betalingslinje {item.end_to_end_id} har ugyldig beløp")

    ET.register_namespace("", PAIN001_NAMESPACE)
    ET.register_namespace("xsi", _XSI_NS)

    ts = (created_at or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctrl_sum = sum((item.amount for item in items), ZERO).quantize(ORE)

    root = ET.Element(f"{{{PAIN001_NAMESPACE}}}Document")
    initn = _sub(root, "CstmrCdtTrfInitn")

    # Group Header (GrpHdr)
    grp_hdr = _sub(initn, "GrpHdr")
    _sub(grp_hdr, "MsgId", batch.batch_reference[:35])
    _sub(grp_hdr, "CreDtTm", ts)
    _sub(grp_hdr, "NbOfTxs", str(len(items)))
    _sub(grp_hdr, "CtrlSum", f"{ctrl_sum:.2f}")
    initg_pty = _sub(grp_hdr, "InitgPty")
    _sub(initg_pty, "Nm", company.name[:140])
    if company.orgnr:
        org_id = _sub(_sub(initg_pty, "Id"), "OrgId")
        othr = _sub(org_id, "Othr")
        _sub(othr, "Id", company.orgnr)
        _sub(_sub(othr, "SchmeNm"), "Cd", "CUST")

    # Payment Information (PmtInf), grouped by currency + category.
    grouped: dict[tuple[str, str], list[PaymentBatchItem]] = defaultdict(list)
    for item in items:
        grouped[_payment_group_key(item)].append(item)

    for block_idx, ((_ccy, cat), block_items) in enumerate(grouped.items(), start=1):
        pmt_inf = _sub(initn, "PmtInf")
        pmt_inf_id = f"{batch.batch_reference[:28]}-P{block_idx}"[:35]
        block_sum = sum((it.amount for it in block_items), ZERO).quantize(ORE)

        _sub(pmt_inf, "PmtInfId", pmt_inf_id)
        _sub(pmt_inf, "PmtMtd", "TRF")
        _sub(pmt_inf, "BtchBookg", "true")
        _sub(pmt_inf, "NbOfTxs", str(len(block_items)))
        _sub(pmt_inf, "CtrlSum", f"{block_sum:.2f}")

        pmt_tp = _sub(pmt_inf, "PmtTpInf")
        if cat == "SEPA":
            _sub(_sub(pmt_tp, "SvcLvl"), "Cd", "SEPA")
        else:
            _sub(_sub(pmt_tp, "SvcLvl"), "Cd", "NURG")
            if cat in {"SALA", "TAXS"}:
                _sub(_sub(pmt_tp, "CtgyPurp"), "Cd", cat)

        _sub(pmt_inf, "ReqdExctnDt", batch.execution_date.isoformat())

        dbtr = _sub(pmt_inf, "Dbtr")
        _sub(dbtr, "Nm", company.name[:140])
        _sub(_sub(dbtr, "PstlAdr"), "Ctry", (company.country or "NO").upper()[:2])

        dbtr_acct = _sub(pmt_inf, "DbtrAcct")
        dbtr_id = _sub(dbtr_acct, "Id")
        if cat == "SEPA" and debtor_iban is not None:
            _sub(dbtr_id, "IBAN", debtor_iban)
        else:
            dbtr_othr = _sub(dbtr_id, "Othr")
            _sub(dbtr_othr, "Id", debtor_bban)
            _sub(_sub(dbtr_othr, "SchmeNm"), "Cd", "BBAN")
        debtor_ccy = (getattr(source_account, "currency", None) or "NOK").strip().upper() or "NOK"
        _sub(dbtr_acct, "Ccy", debtor_ccy)

        dbtr_agt = _sub(pmt_inf, "DbtrAgt")
        fin_inst = _sub(dbtr_agt, "FinInstnId")
        if debtor_bic is not None:
            _sub(fin_inst, "BIC", debtor_bic)
        else:
            _sub(_sub(fin_inst, "Othr"), "Id", "NOTPROVIDED")

        _sub(pmt_inf, "ChrgBr", "SLEV" if cat == "SEPA" else "SHAR")

        for tx_idx, item in enumerate(block_items, start=1):
            tx = _sub(pmt_inf, "CdtTrfTxInf")
            pmt_id = _sub(tx, "PmtId")
            _sub(pmt_id, "InstrId", f"{pmt_inf_id[:28]}-{tx_idx}"[:35])
            _sub(pmt_id, "EndToEndId", item.end_to_end_id[:35])

            amt = _sub(tx, "Amt")
            _sub(amt, "InstdAmt", f"{item.amount.quantize(ORE):.2f}", Ccy=item.currency.upper())

            if item.creditor_bic:
                _sub(_sub(_sub(tx, "CdtrAgt"), "FinInstnId"), "BIC", item.creditor_bic.upper())

            cdtr = _sub(tx, "Cdtr")
            _sub(cdtr, "Nm", item.creditor_name[:140])
            _sub(_sub(cdtr, "PstlAdr"), "Ctry", (item.creditor_country or "NO").upper()[:2])

            cdtr_acct_id = _sub(_sub(tx, "CdtrAcct"), "Id")
            if _is_iban(item.creditor_account):
                _sub(cdtr_acct_id, "IBAN", item.creditor_account)
            else:
                cdtr_othr = _sub(cdtr_acct_id, "Othr")
                _sub(cdtr_othr, "Id", item.creditor_account)
                _sub(_sub(cdtr_othr, "SchmeNm"), "Cd", "BBAN")

            # Norwegian domestic rule: EITHER Strd (KID) OR Ustrd (message), never both.
            if item.kid:
                rmt = _sub(tx, "RmtInf")
                strd = _sub(rmt, "Strd")
                ref_inf = _sub(strd, "CdtrRefInf")
                _sub(_sub(_sub(ref_inf, "Tp"), "CdOrPrtry"), "Cd", "SCOR")
                _sub(ref_inf, "Ref", item.kid)
            elif item.remittance_info:
                rmt = _sub(tx, "RmtInf")
                _sub(rmt, "Ustrd", item.remittance_info[:140])

    ET.indent(root, space="  ")
    raw_xml: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return raw_xml


# --- ISO 20022 pain.002.001.03 status report parser -----------------------------


def _extract_reason(parent: ET.Element | None) -> tuple[str | None, str | None]:
    if parent is None:
        return None, None
    rsn_inf = camt._child(parent, "StsRsnInf")
    if rsn_inf is None:
        return None, None
    code = camt._text(rsn_inf, "Rsn", "Cd") or camt._text(rsn_inf, "Rsn", "Prtry")
    addtl = " ".join(
        t.text.strip() for t in camt._children(rsn_inf, "AddtlInf") if t.text and t.text.strip()
    )
    return code, addtl or None


def parse_pain002(content: bytes) -> ParsedPain002Report:
    """Parse an ISO 20022 ``pain.002`` (``CstmrPmtStsRpt``) payment status report.

    Uses the DTD-refusing expat parser from :mod:`myntos.domain.bank.camt`.
    """
    if not content.strip():
        raise InvalidPain002Error("pain.002-filen er tom")
    try:
        root = camt.parse_xml_strict(content)
    except InvalidBankStatementError as error:
        raise InvalidPain002Error(str(error)) from error

    match = _PAIN002_NS.match(camt._namespace(root.tag))
    if camt._local(root.tag) != "Document" or match is None:
        raise InvalidPain002Error(
            "filen er ikke en gyldig ISO 20022 pain.002-statusrapport (CstmrPmtStsRpt)"
        )

    body = camt._child(root, "CstmrPmtStsRpt")
    if body is None:
        raise InvalidPain002Error("pain.002-filen mangler CstmrPmtStsRpt")

    message_id = camt._text(body, "GrpHdr", "MsgId")
    org_grp = camt._child(body, "OrgnlGrpInfAndSts")
    original_message_id = camt._text(org_grp, "OrgnlMsgId")
    group_status = camt._text(org_grp, "GrpSts")
    grp_code, grp_addtl = _extract_reason(org_grp)
    group_reason = ": ".join(p for p in (grp_code, grp_addtl) if p) or None

    tx_statuses: list[ParsedPain002TxStatus] = []
    for pmt_sts in camt._children(body, "OrgnlPmtInfAndSts"):
        pmt_status = camt._text(pmt_sts, "PmtInfSts")
        if group_status is None and pmt_status is not None:
            group_status = pmt_status
        if group_reason is None:
            p_code, p_addtl = _extract_reason(pmt_sts)
            group_reason = ": ".join(p for p in (p_code, p_addtl) if p) or None

        for tx_inf in camt._children(pmt_sts, "TxInfAndSts"):
            e2e = camt._text(tx_inf, "OrgnlEndToEndId")
            tx_sts = camt._text(tx_inf, "TxSts") or pmt_status or group_status
            if not e2e or not tx_sts:
                continue
            r_code, r_addtl = _extract_reason(tx_inf)
            tx_statuses.append(
                ParsedPain002TxStatus(
                    original_end_to_end_id=e2e,
                    status_code=tx_sts.upper(),
                    reason_code=r_code,
                    additional_info=r_addtl,
                )
            )

    if group_status is None and not tx_statuses:
        raise InvalidPain002Error("pain.002-filen inneholder ingen betalingsstatus")

    return ParsedPain002Report(
        message_id=message_id,
        original_message_id=original_message_id,
        group_status=group_status.upper() if group_status else None,
        group_reason=group_reason,
        transactions=tuple(tx_statuses),
    )


# --- DB workflow services -------------------------------------------------------


def _generate_batch_reference(execution_date: date) -> str:
    suffix = secrets.token_hex(4).upper()
    return f"MYNTOS-{execution_date.strftime('%Y%m%d')}-{suffix}"[:35]


def _make_end_to_end(prefix: str, ordinal: int) -> str:
    return f"{prefix}-{ordinal:04d}"[:35]


async def create_payment_batch(
    db: AsyncSession,
    *,
    company: Company,
    source_bank_account_id: int,
    execution_date: date,
    created_by_user_id: int | None,
    require_two_person_approval: bool = True,
    note: str | None = None,
    supplier_invoice_ids: Sequence[int] = (),
    supplier_items: Sequence[SupplierItemInput] = (),
    payroll_run_id: int | None = None,
    include_forskuddstrekk: bool = True,
    forskuddstrekk_kid: str | None = None,
    manual_items: Sequence[ManualPaymentInput] = (),
) -> PaymentBatch:
    """Create a draft ISO 20022 payment batch from supplier invoices, payroll, or manual lines."""
    source_account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == source_bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if source_account is None:
        raise BankAccountNotFoundError("finner ikke bankkontoen for betaling")
    validate_bank_account(source_account.account)

    # Combine supplier_invoice_ids + explicit supplier_items (deduplicated, preserving order).
    supplier_inputs: list[SupplierItemInput] = list(supplier_items)
    seen_supp_ids = {s.supplier_invoice_id for s in supplier_inputs}
    for inv_id in supplier_invoice_ids:
        if inv_id not in seen_supp_ids:
            supplier_inputs.append(SupplierItemInput(supplier_invoice_id=inv_id))
            seen_supp_ids.add(inv_id)

    batch_ref = _generate_batch_reference(execution_date)
    built_items: list[PaymentBatchItem] = []
    source_kinds: set[str] = set()

    # 1. Open supplier invoices (2400)
    if supplier_inputs:
        source_kinds.add(PaymentBatchKind.LEVERANDOR.value)
        loaded_invoices: list[SupplierInvoice] = []
        for s_in in supplier_inputs:
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=s_in.supplier_invoice_id
            )
            loaded_invoices.append(inv)
        settlements = await leverandor_service.settlements(
            db, company=company, invoices=loaded_invoices
        )
        inv_by_id = {inv.id: inv for inv in loaded_invoices}
        for s_in in supplier_inputs:
            inv = inv_by_id[s_in.supplier_invoice_id]
            if inv.is_credit_note:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er en kreditnota og kan ikke "
                    "remitteres"
                )
            from myntos.domain.attestering import service as attestering_service

            await attestering_service.assert_supplier_invoice_approved_for_payment(db, company, inv)
            st = settlements[inv.id]
            if st.reversed_by_voucher_id is not None:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er reversert og kan ikke remitteres"
                )
            if st.outstanding <= ZERO:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt"
                )
            pay_amount = (
                s_in.amount.quantize(ORE)
                if s_in.amount is not None
                else st.outstanding.quantize(ORE)
            )
            if pay_amount <= ZERO or pay_amount > st.outstanding:
                raise InvalidPaymentBatchError(
                    f"betalingsbeløpet for leverandørfaktura {inv.invoice_number} må være mellom "
                    f"0,01 kr og gjenstående beløp ({st.outstanding:.2f} kr)"
                )
            raw_acct = s_in.creditor_account or inv.supplier_bank_account
            if not raw_acct:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} ({inv.party.name}) mangler "
                    "leverandørens kontonummer"
                )
            country = _clean_country(s_in.creditor_country or inv.party.country)
            norm_acct, _ = validate_creditor_account(raw_acct, country=country)
            bic_val = _clean_bic(s_in.creditor_bic)
            kid_val: str | None = None
            remit: str | None = None
            explicit_remit = (s_in.remittance_info or "").strip()
            force_message = s_in.use_message or bool(explicit_remit)
            if (
                not force_message
                and inv.payment_reference
                and kid_module.is_valid(inv.payment_reference)
            ):
                kid_val = inv.payment_reference.strip()
            elif explicit_remit:
                remit = _clean_text(explicit_remit, max_len=140)
            elif force_message:
                remit = _clean_text(f"Faktura {inv.invoice_number}", max_len=140)
            else:
                remit = _clean_text(
                    inv.payment_reference or f"Faktura {inv.invoice_number}",
                    max_len=140,
                )
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(f"SUP-{inv.id}", len(built_items) + 1),
                    item_kind=PaymentItemKind.LEVERANDORFAKTURA.value,
                    creditor_name=inv.party.name[:140],
                    creditor_account=norm_acct,
                    creditor_bic=bic_val,
                    creditor_country=country,
                    amount=pay_amount,
                    currency=(inv.currency or camt.NOK).upper(),
                    kid=kid_val,
                    remittance_info=remit,
                    due_date=inv.due_date,
                    supplier_invoice_id=inv.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    # 2. Posted payroll run (nettolønn + Skatteetaten forskuddstrekk 76940524802)
    if payroll_run_id is not None:
        source_kinds.add(PaymentBatchKind.LONN.value)
        run = await db.scalar(
            select(PayrollRun)
            .where(
                PayrollRun.id == payroll_run_id,
                PayrollRun.company_id == company.id,
            )
            .options(selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee))
        )
        if run is None:
            raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
        if run.status != PayrollRunStatus.BOKFORT.value:
            raise PaymentBatchStateError(
                "lønnskjøringen må være bokført før utbetaling kan legges i remitteringsbunt"
            )
        for line in run.lines:
            if line.net_pay <= ZERO:
                continue
            emp_acct = line.employee.bank_account if line.employee is not None else None
            if not emp_acct:
                raise InvalidPaymentBatchError(
                    f"ansatt {line.employee_name} mangler registrert bankkontonummer "
                    "for lønnsutbetaling"
                )
            norm_emp_acct, _ = validate_creditor_account(emp_acct, country="NO")
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(
                        f"LONN-{run.period}-{line.employee_id}", len(built_items) + 1
                    ),
                    item_kind=PaymentItemKind.NETTOLONN.value,
                    creditor_name=line.employee_name[:140],
                    creditor_account=norm_emp_acct,
                    creditor_country="NO",
                    amount=line.net_pay.quantize(ORE),
                    currency=camt.NOK,
                    kid=None,
                    remittance_info=f"Lønn {run.period}"[:140],
                    due_date=run.payday,
                    payroll_run_id=run.id,
                    employee_id=line.employee_id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )
        if include_forskuddstrekk and run.total_forskuddstrekk > ZERO:
            cleaned_tax_kid = _clean_kid(forskuddstrekk_kid)
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(f"SKATT-{run.period}", len(built_items) + 1),
                    item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                    creditor_name=SKATTEETATEN_NAME,
                    creditor_account=validate_bank_account(SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT),
                    creditor_country="NO",
                    amount=run.total_forskuddstrekk.quantize(ORE),
                    currency=camt.NOK,
                    kid=cleaned_tax_kid,
                    remittance_info=(
                        None
                        if cleaned_tax_kid is not None
                        else (
                            f"Forskuddstrekk {run.period} orgnr {company.orgnr}"
                            if company.orgnr
                            else f"Forskuddstrekk {run.period}"
                        )[:140]
                    ),
                    due_date=run.payday,
                    payroll_run_id=run.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    # 3. Manual tax / MVA / custom payment lines
    if manual_items:
        source_kinds.add(PaymentBatchKind.SKATT_MVA.value)
        for m_item in manual_items:
            name = _clean_text(m_item.creditor_name, max_len=140)
            if not name:
                raise InvalidPaymentBatchError("mottakers navn kan ikke være tomt")
            amount = m_item.amount.quantize(ORE)
            if amount <= ZERO:
                raise InvalidPaymentBatchError(f"beløpet til {name} må være større enn null")
            ccy = m_item.currency.strip().upper()
            if ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
                raise InvalidPaymentBatchError(f"valutaen {ccy} støttes ikke i remitteringsbunt")
            country = _clean_country(m_item.creditor_country)
            norm_acct, _ = validate_creditor_account(m_item.creditor_account, country=country)
            bic_val = _clean_bic(m_item.creditor_bic)
            kid_val = _clean_kid(m_item.kid)
            remit_val = (
                None if kid_val is not None else _clean_text(m_item.remittance_info, max_len=140)
            )
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end("MAN", len(built_items) + 1),
                    item_kind=m_item.item_kind.value,
                    creditor_name=name,
                    creditor_account=norm_acct,
                    creditor_bic=bic_val,
                    creditor_country=country,
                    amount=amount,
                    currency=ccy,
                    kid=kid_val,
                    remittance_info=remit_val,
                    due_date=m_item.due_date,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    if not built_items:
        raise InvalidPaymentBatchError(
            "velg minst en leverandørfaktura, en bokført lønnskjøring "
            "eller en manuell betalingslinje"
        )
    if len(built_items) > MAX_BATCH_ITEMS:
        raise InvalidPaymentBatchError(
            f"en betalingsbunt kan inneholde høyst {MAX_BATCH_ITEMS} betalinger"
        )

    batch_kind = (
        next(iter(source_kinds)) if len(source_kinds) == 1 else PaymentBatchKind.BLANDET.value
    )
    currencies = {item.currency for item in built_items}
    batch_currency = next(iter(currencies)) if len(currencies) == 1 else camt.NOK
    total_amount = sum((item.amount for item in built_items), ZERO).quantize(ORE)

    batch = PaymentBatch(
        company_id=company.id,
        source_bank_account_id=source_account.id,
        batch_reference=batch_ref,
        batch_kind=batch_kind,
        execution_date=execution_date,
        currency=batch_currency,
        status=PaymentBatchStatus.UTKAST.value,
        require_two_person_approval=require_two_person_approval,
        total_amount=total_amount,
        item_count=len(built_items),
        note=_clean_text(note, max_len=500),
        created_by_user_id=created_by_user_id,
    )
    batch.source_bank_account = source_account
    batch.items = built_items
    db.add(batch)
    await db.flush()
    return batch


async def list_payment_batches(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: PaymentBatchStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[PaymentBatch]:
    """List payment batches for ``company``, newest first."""
    query = (
        select(PaymentBatch)
        .where(PaymentBatch.company_id == company.id)
        .options(
            selectinload(PaymentBatch.items),
            selectinload(PaymentBatch.source_bank_account),
        )
    )
    if status_filter is not None:
        query = query.where(PaymentBatch.status == status_filter.value)
    rows = await db.scalars(
        query.order_by(PaymentBatch.created_at.desc(), PaymentBatch.id.desc())
        .limit(limit)
        .offset(max(0, offset))
    )
    return list(rows)


async def get_payment_batch(db: AsyncSession, *, company: Company, batch_id: int) -> PaymentBatch:
    """Load one payment batch scoped to ``company``, or raise 404."""
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .options(
            selectinload(PaymentBatch.items),
            selectinload(PaymentBatch.source_bank_account),
        )
    )
    if batch is None:
        raise PaymentBatchNotFoundError("finner ikke betalingsbunten")
    return batch


async def approve_payment_batch(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    approver_user_id: int,
) -> PaymentBatch:
    """Approve a draft payment batch, enforcing two-person (four-eyes) control when enabled."""
    locked = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise PaymentBatchNotFoundError("finner ikke betalingsbunten")
    await db.execute(
        select(PaymentBatch.id)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .with_for_update()
    )
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status != PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            f"betalingsbunten har status «{batch.status}» og kan ikke godkjennes på nytt"
        )
    if (
        batch.require_two_person_approval
        and batch.created_by_user_id is not None
        and approver_user_id == batch.created_by_user_id
    ):
        raise SelfApprovalForbiddenError(
            "to-personers godkjenning krever at en annen bruker enn den som opprettet "
            "betalingsbunten godkjenner den"
        )
    # Re-verify attestering rules and open balances on all supplier invoices, plus
    # active posted status on linked payroll runs, under row locks before approving.
    supplier_items = [item for item in batch.items if item.supplier_invoice_id is not None]
    if supplier_items:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.leverandor.models import SupplierInvoice
        from myntos.domain.leverandor.service import SupplierPaymentState

        for inv_id in dict.fromkeys(
            item.supplier_invoice_id for item in supplier_items if item.supplier_invoice_id
        ):
            await db.execute(
                select(SupplierInvoice.id)
                .where(SupplierInvoice.id == inv_id, SupplierInvoice.company_id == company.id)
                .with_for_update()
            )
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id
            )
            settlement = await leverandor_service.settlement_of(db, company=company, invoice=inv)
            if (
                settlement.payment_state is SupplierPaymentState.REVERSERT
                or settlement.outstanding <= ZERO
            ):
                raise PaymentBatchStateError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt eller reversert "
                    "og kan ikke godkjennes for remittering"
                )
            await attestering_service.assert_supplier_invoice_approved_for_payment(db, company, inv)
    payroll_ids = list(
        dict.fromkeys(item.payroll_run_id for item in batch.items if item.payroll_run_id)
    )
    if payroll_ids:
        from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus

        for run_id in payroll_ids:
            run = await db.scalar(
                select(PayrollRun)
                .where(PayrollRun.id == run_id, PayrollRun.company_id == company.id)
                .with_for_update()
            )
            if run is None or run.status != PayrollRunStatus.BOKFORT.value:
                raise PaymentBatchStateError(
                    "en lønnskjøring i betalingsbunten er reversert eller ikke bokført lenger"
                )
    now = utc_now()
    batch.approved_by_user_id = approver_user_id
    batch.approved_at = now
    batch.status = PaymentBatchStatus.GODKJENT.value
    await db.flush()
    return batch


async def export_payment_batch_pain001(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    user_id: int | None,
    mark_exported: bool = True,
) -> tuple[PaymentBatch, bytes]:
    """Generate ISO 20022 ``pain.001.001.03`` XML for an approved payment batch."""
    if mark_exported:
        await db.execute(
            select(PaymentBatch.id)
            .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
            .with_for_update()
        )
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status == PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            "betalingsbunten er fortsatt et utkast og må godkjennes før pain.001-filen "
            "kan lastes ned"
        )
    if batch.status == PaymentBatchStatus.AVVIST.value:
        raise PaymentBatchStateError(
            "betalingsbunten er avvist av banken og kan ikke eksporteres på nytt"
        )

    xml_bytes = build_pain001_xml(
        batch=batch,
        company=company,
        source_account=batch.source_bank_account,
        items=batch.items,
    )
    if batch.status == PaymentBatchStatus.GODKJENT.value and mark_exported:
        batch.pain001_sha256 = hashlib.sha256(xml_bytes).hexdigest()
        batch.status = PaymentBatchStatus.EKSPORTERT.value
        batch.exported_at = utc_now()
        batch.exported_by_user_id = user_id
        await db.flush()
    return batch, xml_bytes


def _item_status_from_code(code: str) -> PaymentItemStatus:
    upper = code.upper()
    if upper in _SETTLED_CODES:
        return PaymentItemStatus.BETALT
    if upper in _REJECTED_CODES:
        return PaymentItemStatus.AVVIST
    if upper in _ACCEPTED_CODES:
        return PaymentItemStatus.AKSEPTERT
    return PaymentItemStatus.VENTER


async def apply_pain002_status_report(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    content: bytes,
) -> PaymentBatch:
    """Apply an uploaded ISO 20022 ``pain.002`` status report to ``batch_id``."""
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status == PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            "kan ikke registrere pain.002-status før betalingsbunten er godkjent og eksportert"
        )

    report = parse_pain002(content)
    if (
        report.original_message_id is not None
        and report.original_message_id != batch.batch_reference
    ):
        raise InvalidPain002Error(
            f"pain.002-filen gjelder meldingsreferanse «{report.original_message_id}», ikke "
            f"denne betalingsbunten («{batch.batch_reference}»)"
        )

    items_by_e2e = {item.end_to_end_id: item for item in batch.items}
    matched_any_tx = False
    for tx_sts in report.transactions:
        item = items_by_e2e.get(tx_sts.original_end_to_end_id)
        if item is None:
            continue
        matched_any_tx = True
        item.status = _item_status_from_code(tx_sts.status_code).value
        item.bank_status_code = tx_sts.status_code[:16]
        reason_parts = [p for p in (tx_sts.reason_code, tx_sts.additional_info) if p]
        item.bank_status_reason = (": ".join(reason_parts))[:500] if reason_parts else None

    if not matched_any_tx and report.group_status is not None:
        # Group-level status report (no individual TxInfAndSts): apply uniformly.
        grp_item_status = _item_status_from_code(report.group_status).value
        for item in batch.items:
            item.status = grp_item_status
            item.bank_status_code = report.group_status[:16]
            if report.group_reason:
                item.bank_status_reason = report.group_reason[:500]

    item_statuses = {item.status for item in batch.items}
    has_partial_settlement = (
        PaymentItemStatus.BETALT.value in item_statuses and len(item_statuses) > 1
    ) or (PaymentItemStatus.AVVIST.value in item_statuses and len(item_statuses) > 1)
    if item_statuses == {PaymentItemStatus.BETALT.value}:
        batch.status = PaymentBatchStatus.BETALT.value
    elif item_statuses == {PaymentItemStatus.AVVIST.value}:
        batch.status = PaymentBatchStatus.AVVIST.value
    elif has_partial_settlement:
        batch.status = PaymentBatchStatus.DELVIS_BETALT.value
    else:
        batch.status = PaymentBatchStatus.SENDT.value

    batch.pain002_status = (
        report.group_status[:16]
        if report.group_status
        else ("PART" if batch.status == PaymentBatchStatus.DELVIS_BETALT.value else "ACCP")
    )
    batch.pain002_received_at = utc_now()
    batch.pain002_reason = report.group_reason[:500] if report.group_reason else None
    await db.flush()
    return batch


def format_creditor_account_display(account: str) -> str:
    """Format an 11-digit Norwegian BBAN as XXXX.XX.XXXXX or return IBAN intact."""
    return format_bank_account(account) if not _is_iban(account) else account
