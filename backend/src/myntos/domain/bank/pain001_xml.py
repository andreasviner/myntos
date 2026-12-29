"""Pure ISO 20022 ``pain.001.001.03`` XML builder and ``pain.002`` status parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from myntos.core.clock import utc_now
from myntos.core.xml_safe import local_name, strip_illegal_xml_chars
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
from myntos.domain.faktura import kid as kid_module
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
# Caps each payment line at 1 trillion so both InstdAmt and a 500-item CtrlSum
# fit ISO 20022 DecimalNumber (totalDigits=18) and Python's 28-digit Decimal precision.
MAX_PAYMENT_AMOUNT = Decimal("999999999999.99")
MAX_PAIN002_BLOCKS = 1_000
MAX_PAIN002_TRANSACTIONS = 25_000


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


def clean_iso20022_text(value: str | None, *, max_len: int) -> str | None:
    """Strip XML-illegal control chars and collapse whitespace for single-line ISO 20022 fields."""
    if value is None:
        return None
    sanitized = strip_illegal_xml_chars(value)
    collapsed = " ".join(sanitized.split())
    return collapsed[:max_len] if collapsed else None


def is_valid_ascii_kid(raw_kid: str) -> bool:
    """Return True iff ``raw_kid`` is ASCII digits with a valid MOD10/MOD11 check digit."""
    cleaned = raw_kid.strip()
    if not cleaned or not cleaned.isascii() or not cleaned.isdigit():
        return False
    return kid_module.is_valid(cleaned)


def validate_payment_amount(value: object, *, label: str | None = None) -> Decimal:
    """Validate a positive, finite, bounded, whole-øre ``Decimal`` payment amount."""
    prefix = f"{label}: " if label else ""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidPaymentBatchError(f"{prefix}beløpet må være et gyldig tall")
    if value <= ZERO:
        raise InvalidPaymentBatchError(f"{prefix}beløpet må være større enn null")
    if value > MAX_PAYMENT_AMOUNT:
        raise InvalidPaymentBatchError(f"{prefix}beløpet overstiger maksgrensen for betalingsfiler")
    try:
        quantized = value.quantize(ORE)
    except InvalidOperation as error:
        raise InvalidPaymentBatchError(f"{prefix}beløpet må være et gyldig tall") from error
    if value != quantized:
        raise InvalidPaymentBatchError(
            f"{prefix}beløpet kan ikke ha mer enn to desimaler (hele øre)"
        )
    return quantized


def validate_creditor_account(raw_account: str, *, country: str = "NO") -> tuple[str, bool]:
    """Validate and normalise a creditor account; returns ``(normalised, is_iban)``.

    Norwegian domestic accounts (11 digits or Norwegian IBAN) are mod-11 checked
    (and mod-97 checked when provided as an ``NO`` IBAN) and stored as 11 bare
    digits (``is_iban=False``). Foreign IBANs (e.g. SEPA) are mod-97 checked
    and stored as compact uppercase IBAN (``is_iban=True``).
    """
    cleaned = re.sub(r"[\s.\-]", "", raw_account.strip()).upper()
    if not cleaned:
        raise InvalidPaymentBatchError("mottakers kontonummer mangler")
    if cleaned.startswith("NO"):
        try:
            validate_iban(cleaned)
            return validate_bank_account(cleaned), False
        except InvalidBankAccountError as error:
            raise InvalidPaymentBatchError(str(error)) from error
    if cleaned.isascii() and cleaned.isdigit() and country.upper() == "NO":
        try:
            return validate_bank_account(cleaned), False
        except InvalidBankAccountError as error:
            raise InvalidPaymentBatchError(str(error)) from error
    if len(cleaned) >= 15 and cleaned[:2].isascii() and cleaned[:2].isalpha():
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


def _clean_iso_country(raw_country: str | None) -> str:
    cleaned = (raw_country or "").strip().upper()
    if len(cleaned) == 2 and cleaned.isascii() and cleaned.isalpha():
        return cleaned
    return "NO"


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

    clean_batch_ref = clean_iso20022_text(batch.batch_reference, max_len=35)
    if not clean_batch_ref:
        raise InvalidPaymentBatchError("betalingsreferanse (MsgId) mangler for pain.001-fil")
    clean_company_name = clean_iso20022_text(company.name, max_len=140)
    if not clean_company_name:
        raise InvalidPaymentBatchError("selskapsnavn mangler for pain.001-fil")

    try:
        debtor_bban = validate_bank_account(source_account.account)
        debtor_iban = validate_iban(source_account.iban) if source_account.iban else None
        debtor_bic = validate_bic(source_account.bic) if source_account.bic else None
    except InvalidBankAccountError as error:
        raise InvalidPaymentBatchError(str(error)) from error

    normalized_creditors: dict[int, tuple[str, bool]] = {}
    validated_amounts: dict[int, Decimal] = {}
    cleaned_names: dict[int, str] = {}
    cleaned_e2es: dict[int, str] = {}
    cleaned_bics: dict[int, str | None] = {}
    cleaned_kids: dict[int, str | None] = {}
    seen_e2es: set[str] = set()
    currencies: set[str] = set()

    for idx, item in enumerate(items):
        clean_e2e = clean_iso20022_text(item.end_to_end_id, max_len=35)
        if not clean_e2e or clean_e2e in seen_e2es:
            raise InvalidPaymentBatchError(
                "betalingslinjene i en pain.001-fil må ha unike EndToEndId-referanser"
            )
        seen_e2es.add(clean_e2e)
        cleaned_e2es[idx] = clean_e2e

        clean_name = clean_iso20022_text(item.creditor_name, max_len=140)
        if not clean_name:
            raise InvalidPaymentBatchError(f"mottakers navn mangler på betalingslinje {clean_e2e}")
        cleaned_names[idx] = clean_name

        ccy = (item.currency or "").strip().upper()
        if len(ccy) != 3 or not ccy.isascii() or not ccy.isalpha():
            raise InvalidPaymentBatchError(f"valutaen {ccy or '?'} støttes ikke i remitteringsbunt")
        currencies.add(ccy)

        normalized_creditors[idx] = validate_creditor_account(
            item.creditor_account, country=item.creditor_country
        )
        if item.creditor_bic:
            try:
                cleaned_bics[idx] = validate_bic(item.creditor_bic)
            except InvalidBankAccountError as error:
                raise InvalidPaymentBatchError(str(error)) from error
        else:
            cleaned_bics[idx] = None

        if item.kid is not None and item.kid.strip():
            clean_kid = item.kid.strip()
            if not is_valid_ascii_kid(clean_kid):
                raise InvalidPaymentBatchError(
                    f"KID «{clean_kid}» har ugyldig format eller feil kontrollsiffer (MOD10/MOD11)"
                )
            cleaned_kids[idx] = clean_kid
        else:
            cleaned_kids[idx] = None

        validated_amounts[idx] = validate_payment_amount(
            item.amount, label=f"betalingslinje {clean_e2e}"
        )

    if len(currencies) > 1:
        raise InvalidPaymentBatchError(
            "alle betalinger i samme remitteringsbunt må ha samme valuta"
        )

    ts = (created_at or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctrl_sum = sum((validated_amounts[idx] for idx in range(len(items))), ZERO).quantize(ORE)

    root = ET.Element("Document", xmlns=PAIN001_NAMESPACE)
    initn = _sub(root, "CstmrCdtTrfInitn")

    grp_hdr = _sub(initn, "GrpHdr")
    _sub(grp_hdr, "MsgId", clean_batch_ref)
    _sub(grp_hdr, "CreDtTm", ts)
    _sub(grp_hdr, "NbOfTxs", str(len(items)))
    _sub(grp_hdr, "CtrlSum", f"{ctrl_sum:.2f}")
    initg_pty = _sub(grp_hdr, "InitgPty")
    _sub(initg_pty, "Nm", clean_company_name)
    clean_orgnr = clean_iso20022_text(company.orgnr, max_len=35)
    if clean_orgnr:
        org_id = _sub(_sub(initg_pty, "Id"), "OrgId")
        othr = _sub(org_id, "Othr")
        _sub(othr, "Id", clean_orgnr)
        _sub(_sub(othr, "SchmeNm"), "Cd", "CUST")

    grouped: dict[tuple[str, str], list[tuple[int, PaymentBatchItem, str, bool]]] = defaultdict(
        list
    )
    for idx, item in enumerate(items):
        norm_account, is_iban = normalized_creditors[idx]
        grouped[_payment_group_key(item, is_iban=is_iban)].append(
            (idx, item, norm_account, is_iban)
        )

    for block_idx, ((_ccy, cat), block_entries) in enumerate(grouped.items(), start=1):
        pmt_inf = _sub(initn, "PmtInf")
        # Reserve space for both -P{block_idx} and -{tx_idx} inside ISO 20022's 35-char cap
        # so InstrId stays globally unique across blocks even for 29-char TEST-MYNTOS refs.
        pmt_inf_id = f"{clean_batch_ref[:25]}-P{block_idx}"[:35]
        block_sum = sum((validated_amounts[idx] for idx, _, _, _ in block_entries), ZERO).quantize(
            ORE
        )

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
        _sub(dbtr, "Nm", clean_company_name)
        _sub(_sub(dbtr, "PstlAdr"), "Ctry", _clean_iso_country(company.country))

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

        for tx_idx, (idx, item, norm_account, is_iban) in enumerate(block_entries, start=1):
            tx = _sub(pmt_inf, "CdtTrfTxInf")
            pmt_id = _sub(tx, "PmtId")
            _sub(pmt_id, "InstrId", f"{pmt_inf_id}-{tx_idx}"[:35])
            _sub(pmt_id, "EndToEndId", cleaned_e2es[idx])

            amt = _sub(tx, "Amt")
            _sub(
                amt,
                "InstdAmt",
                f"{validated_amounts[idx]:.2f}",
                Ccy=item.currency.strip().upper(),
            )

            cdtr_bic = cleaned_bics[idx]
            if cdtr_bic:
                _sub(_sub(_sub(tx, "CdtrAgt"), "FinInstnId"), "BIC", cdtr_bic)

            cdtr = _sub(tx, "Cdtr")
            _sub(cdtr, "Nm", cleaned_names[idx])
            _sub(_sub(cdtr, "PstlAdr"), "Ctry", _clean_iso_country(item.creditor_country))

            cdtr_acct_id = _sub(_sub(tx, "CdtrAcct"), "Id")
            if is_iban:
                _sub(cdtr_acct_id, "IBAN", norm_account)
            else:
                cdtr_othr = _sub(cdtr_acct_id, "Othr")
                _sub(cdtr_othr, "Id", norm_account)
                _sub(_sub(cdtr_othr, "SchmeNm"), "Cd", "BBAN")

            tx_kid = cleaned_kids[idx]
            if tx_kid:
                rmt = _sub(tx, "RmtInf")
                strd = _sub(rmt, "Strd")
                ref_inf = _sub(strd, "CdtrRefInf")
                _sub(_sub(_sub(ref_inf, "Tp"), "CdOrPrtry"), "Cd", "SCOR")
                _sub(ref_inf, "Ref", tx_kid)
            else:
                clean_remit = clean_iso20022_text(item.remittance_info, max_len=140)
                if clean_remit:
                    rmt = _sub(tx, "RmtInf")
                    _sub(rmt, "Ustrd", clean_remit)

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
    addtl_parts = [
        cleaned
        for t in camt._children(rsn_inf, "AddtlInf")
        if t.text and (cleaned := clean_iso20022_text(t.text, max_len=500))
    ]
    return code, (" ".join(addtl_parts)[:500] if addtl_parts else None)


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
    if local_name(root.tag) != "Document" or match is None:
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
    pmt_block_statuses: list[str] = []
    pmt_block_reasons: list[str] = []
    block_count = 0
    for pmt_sts in camt._children(body, "OrgnlPmtInfAndSts"):
        block_count += 1
        if block_count > MAX_PAIN002_BLOCKS:
            raise InvalidPain002Error("pain.002-filen er for stor")
        pmt_status = camt._text(pmt_sts, "PmtInfSts")
        if pmt_status is not None:
            pmt_block_statuses.append(pmt_status.upper())
        p_code, p_addtl = _extract_reason(pmt_sts)
        p_reason = ": ".join(p for p in (p_code, p_addtl) if p)
        if p_reason and p_reason not in pmt_block_reasons:
            pmt_block_reasons.append(p_reason)

        for tx_inf in camt._children(pmt_sts, "TxInfAndSts"):
            if len(tx_statuses) >= MAX_PAIN002_TRANSACTIONS:
                raise InvalidPain002Error("pain.002-filen er for stor")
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

    if group_status is None and pmt_block_statuses:
        distinct_pmt_statuses = set(pmt_block_statuses)
        group_status = (
            next(iter(distinct_pmt_statuses)) if len(distinct_pmt_statuses) == 1 else "PART"
        )
    if group_reason is None and pmt_block_reasons:
        group_reason = "; ".join(pmt_block_reasons)

    if group_status is None and not tx_statuses:
        raise InvalidPain002Error("pain.002-filen inneholder ingen betalingsstatus")

    return ParsedPain002Report(
        message_id=message_id,
        original_message_id=original_message_id,
        group_status=group_status.upper() if group_status else None,
        group_reason=group_reason,
        transactions=tuple(tx_statuses),
    )
