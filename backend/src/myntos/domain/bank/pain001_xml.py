"""Pure ISO 20022 ``pain.001.001.03`` XML builder and ``pain.002`` status parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from myntos.core.clock import utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    InvalidPain002Error,
    InvalidPaymentBatchError,
)
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentItemKind,
)
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.ledger.bankkonto import (
    validate_bank_account,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO

PAIN001_NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
_PAIN002_NS = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:pain\.002\.001\.(\d{2})$")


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


def _is_iban(account: str) -> bool:
    return len(account) >= 15 and account[:2].isalpha()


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


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrib: str) -> ET.Element:
    clean_attrib = {k: strip_illegal_xml_chars(v) for k, v in attrib.items()}
    elem = ET.SubElement(parent, tag, clean_attrib)
    if text is not None:
        elem.text = strip_illegal_xml_chars(text)
    return elem


def _payment_group_key(item: PaymentBatchItem, *, is_iban: bool) -> tuple[str, str]:
    """Group items into ISO 20022 PmtInf blocks by (currency, category)."""
    ccy = item.currency.upper()
    if ccy == "EUR" and is_iban:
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
    if getattr(source_account, "account_kind", "norsk_bank") != "norsk_bank":
        raise InvalidPaymentBatchError(
            "remittering (pain.001) krever en norsk bankkonto som avsenderkonto"
        )

    try:
        debtor_bban = validate_bank_account(source_account.account)
        debtor_iban = validate_iban(source_account.iban) if source_account.iban else None
        debtor_bic = validate_bic(source_account.bic) if source_account.bic else None
    except InvalidBankAccountError as error:
        raise InvalidPaymentBatchError(str(error)) from error

    normalized_creditors: dict[int, tuple[str, bool]] = {}
    for idx, item in enumerate(items):
        normalized_creditors[idx] = validate_creditor_account(
            item.creditor_account, country=item.creditor_country
        )
        if item.creditor_bic:
            try:
                validate_bic(item.creditor_bic)
            except InvalidBankAccountError as error:
                raise InvalidPaymentBatchError(str(error)) from error
        if item.amount <= ZERO:
            raise InvalidPaymentBatchError(f"betalingslinje {item.end_to_end_id} har ugyldig beløp")

    ts = (created_at or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctrl_sum = sum((item.amount.quantize(ORE) for item in items), ZERO)

    root = ET.Element("Document", xmlns=PAIN001_NAMESPACE)
    initn = _sub(root, "CstmrCdtTrfInitn")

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

    grouped: dict[tuple[str, str], list[tuple[PaymentBatchItem, str, bool]]] = defaultdict(list)
    for idx, item in enumerate(items):
        norm_account, is_iban = normalized_creditors[idx]
        grouped[_payment_group_key(item, is_iban=is_iban)].append((item, norm_account, is_iban))

    for block_idx, ((_ccy, cat), block_entries) in enumerate(grouped.items(), start=1):
        pmt_inf = _sub(initn, "PmtInf")
        pmt_inf_id = f"{batch.batch_reference[:28]}-P{block_idx}"[:35]
        block_sum = sum((it.amount.quantize(ORE) for it, _, _ in block_entries), ZERO)

        _sub(pmt_inf, "PmtInfId", pmt_inf_id)
        _sub(pmt_inf, "PmtMtd", "TRF")
        _sub(pmt_inf, "BtchBookg", "true")
        _sub(pmt_inf, "NbOfTxs", str(len(block_entries)))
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

        for tx_idx, (item, norm_account, is_iban) in enumerate(block_entries, start=1):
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
            if is_iban:
                _sub(cdtr_acct_id, "IBAN", norm_account)
            else:
                cdtr_othr = _sub(cdtr_acct_id, "Othr")
                _sub(cdtr_othr, "Id", norm_account)
                _sub(_sub(cdtr_othr, "SchmeNm"), "Cd", "BBAN")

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
    """Parse an ISO 20022 ``pain.002`` (``CstmrPmtStsRpt``) payment status report."""
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise InvalidPain002Error("pain.002-filen er for stor")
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
