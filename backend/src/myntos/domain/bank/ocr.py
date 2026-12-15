"""Nets OCR Giro and ISO 20022 camt.054 incoming KID payment parser and batch settlement.

Supports both Norwegian bank incoming-payment formats:

1. **Nets OCR Giro** (80-character fixed-width records: ``NY000010`` start
   transmission, ``NY090020`` start oppdrag, ``NY09xx30`` amount post 1 with
   DDMMYY settlement date, 17-digit øre amount, and 25-char KID, ``NY09xx31``
   amount post 2 with optional debit account, ``NY090088`` end oppdrag, and
   ``NY000089`` / ``NY090089`` end transmission with strict count/sum checks).
2. **ISO 20022 ``camt.054``** (``BkToCstmrDbtCdtNtfctn``), parsed with the same
   DTD-refusing expat parser as :mod:`myntos.domain.bank.camt` and supporting
   both single-entry notifications and Norwegian batch-credit notifications
   carrying multiple ``TxDtls`` inside one ``Ntry``.

Every imported file is archived byte-for-byte in :mod:`myntos.storage` and
deduplicated per company by SHA-256 (:class:`~myntos.domain.bank.payment_models.OcrImportFile`).
Matched KID payments can be previewed and then settled atomically in one click
via :func:`~myntos.domain.faktura.payments.register_payment` (posting
``innbetaling_faktura`` vouchers on 1920/1500 while enforcing period locks and
company isolation).
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    InvalidOcrFileError,
    OcrAlreadySettledError,
    OcrImportNotFoundError,
)
from myntos.domain.bank.payment_models import (
    OcrFileFormat,
    OcrImportFile,
    OcrImportStatus,
)
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import DocumentType, SalesDocument
from myntos.domain.ledger import period_locks
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.storage.base import DocumentStorage

_CAMT054_NS = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:camt\.054\.001\.(\d{2})$")
_BOOKED = "BOOK"
# Nets OCR Giro transaction types 18-21 indicate reversals/credits out.
_NETS_REVERSAL_TX_TYPES = frozenset({"18", "19", "20", "21"})

OcrItemMatchStatus = Literal[
    "treff",
    "overbetaling",
    "allerede_betalt",
    "ukjent_kid",
    "utgaende",
    "bokfort",
]


@dataclass(frozen=True)
class ParsedOcrPayment:
    """One parsed incoming (or reversal) payment record from Nets OCR or camt.054."""

    index: int
    payment_date: date
    amount: Decimal
    currency: str
    direction: CashFlowDirection
    kid: str | None
    payer_name: str | None
    payer_account: str | None
    remittance: str | None
    reference: str | None


@dataclass(frozen=True)
class ParsedOcrFile:
    """Parsed Nets OCR Giro or ISO 20022 camt.054 file before persistence."""

    file_format: OcrFileFormat
    bank_account_number: str | None
    message_id: str | None
    payments: tuple[ParsedOcrPayment, ...]

    @property
    def total_amount(self) -> Decimal:
        return sum(
            (p.amount for p in self.payments if p.direction is CashFlowDirection.INN),
            ZERO,
        ).quantize(ORE)


@dataclass(frozen=True)
class OcrItemView:
    """One OCR payment item enriched with live customer-invoice KID match status."""

    index: int
    payment_date: date
    amount: Decimal
    currency: str
    direction: CashFlowDirection
    kid: str | None
    payer_name: str | None
    payer_account: str | None
    remittance: str | None
    reference: str | None
    match_status: OcrItemMatchStatus
    document_id: int | None
    document_number: str | None
    buyer_name: str | None
    invoice_outstanding: Decimal | None
    settled_voucher_id: int | None
    settled_voucher_no: str | None


@dataclass(frozen=True)
class OcrImportView:
    """Stored OCR/camt.054 import file together with live-evaluated items."""

    record: OcrImportFile
    already_imported: bool
    items: tuple[OcrItemView, ...]
    matched_count: int
    settled_count: int


@dataclass(frozen=True)
class SettledOcrVoucher:
    """One posted ``innbetaling_faktura`` voucher produced from an OCR item."""

    item_index: int
    document_id: int
    document_number: str | None
    voucher_id: int
    voucher_no: str
    amount: Decimal
    paid_on: date


@dataclass(frozen=True)
class OcrSettleResult:
    """Atomic settlement result for one OCR/camt.054 import."""

    ocr_view: OcrImportView
    vouchers: tuple[SettledOcrVoucher, ...]
    settled_total: Decimal


# --- Nets OCR Giro parser --------------------------------------------------------


def _parse_ddmmyy(raw: str, *, line_no: int) -> date:
    cleaned = raw.strip()
    if len(cleaned) != 6 or not cleaned.isdigit():
        raise InvalidOcrFileError(
            f"linje {line_no}: ugyldig oppgjørsdato «{raw}» i OCR-fil (forventet DDMMYY)"
        )
    day = int(cleaned[0:2])
    month = int(cleaned[2:4])
    yy = int(cleaned[4:6])
    year = 2000 + yy if yy < 80 else 1900 + yy
    try:
        return date(year, month, day)
    except ValueError as error:
        raise InvalidOcrFileError(f"linje {line_no}: ugyldig dato «{cleaned}» i OCR-fil") from error


def _parse_ore_amount(raw: str, *, line_no: int, field_name: str) -> Decimal:
    cleaned = raw.strip()
    if not cleaned or not cleaned.isdigit():
        raise InvalidOcrFileError(f"linje {line_no}: ugyldig {field_name} «{raw}» i OCR-fil")
    return (Decimal(int(cleaned)) / Decimal("100")).quantize(ORE)


def parse_nets_ocr(content: bytes) -> ParsedOcrFile:
    """Parse a Norwegian Nets OCR Giro 80-character fixed-width file.

    Supports record types ``NY000010`` (start transmission), ``NY090020``
    (start oppdrag), ``NY09xx30`` (amount post 1), ``NY09xx31`` (amount post 2),
    ``NY09xx32`` (optional text post 3), ``NY090088`` (end oppdrag), and
    ``NY000089``/``NY090089`` (end transmission). Verifies trailer counts and
    exact øre sums when present.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("iso-8859-1")

    raw_lines = [line.rstrip("\r\n") for line in text.splitlines() if line.strip()]
    if not raw_lines:
        raise InvalidOcrFileError("OCR-filen er tom")

    message_id: str | None = None
    bank_account: str | None = None
    seen_start = False
    payments: list[ParsedOcrPayment] = []

    oppdrag_tx_count = 0
    oppdrag_sum = ZERO
    total_tx_count = 0
    total_sum = ZERO

    last_tx_no: str | None = None
    last_payment_idx: int | None = None

    for line_no, raw_line in enumerate(raw_lines, start=1):
        if len(raw_line) < 8 or not raw_line.startswith("NY"):
            raise InvalidOcrFileError(
                f"linje {line_no}: ukjent record i Nets OCR-fil (må starte med «NY»)"
            )
        # Pad trailing blanks up to 80 chars if a bank or editor stripped trailing spaces.
        line = raw_line.ljust(80)
        service_code = line[2:4]
        tx_type = line[4:6]
        record_type = line[6:8]

        if service_code == "00" and record_type == "10":
            seen_start = True
            forsendelse_nr = line[16:23].strip()
            if forsendelse_nr:
                message_id = forsendelse_nr
            continue

        if service_code == "09" and record_type == "20":
            seen_start = True
            oppdrag_tx_count = 0
            oppdrag_sum = ZERO
            raw_acct = line[24:35].strip()
            if raw_acct and raw_acct.isdigit() and len(raw_acct) == 11 and raw_acct != "0" * 11:
                try:
                    bank_account = validate_bank_account(raw_acct)
                except InvalidBankAccountError:
                    bank_account = raw_acct
            continue

        if service_code == "09" and record_type == "30":
            seen_start = True
            tx_no = line[8:15].strip()
            payment_date = _parse_ddmmyy(line[15:21], line_no=line_no)
            sign_char = line[31:32]
            amount = _parse_ore_amount(line[32:49], line_no=line_no, field_name="beløp")
            if amount <= ZERO:
                raise InvalidOcrFileError(
                    f"linje {line_no}: beløpet i beløpspost 1 (NY09{tx_type}30) må være over null"
                )
            kid_raw = line[49:74].strip()
            kid_val = kid_raw or None
            is_reversal = sign_char == "-" or tx_type in _NETS_REVERSAL_TX_TYPES
            direction = CashFlowDirection.UT if is_reversal else CashFlowDirection.INN

            payment = ParsedOcrPayment(
                index=len(payments),
                payment_date=payment_date,
                amount=amount,
                currency=camt.NOK,
                direction=direction,
                kid=kid_val,
                payer_name=None,
                payer_account=None,
                remittance=None,
                reference=tx_no or None,
            )
            payments.append(payment)
            last_tx_no = tx_no
            last_payment_idx = payment.index
            oppdrag_tx_count += 1
            oppdrag_sum = (oppdrag_sum + amount).quantize(ORE)
            total_tx_count += 1
            total_sum = (total_sum + amount).quantize(ORE)
            continue

        if service_code == "09" and record_type == "31":
            tx_no = line[8:15].strip()
            if last_payment_idx is not None and (not tx_no or tx_no == last_tx_no):
                raw_debit_acct = line[47:58].strip()
                payer_acct: str | None = None
                if (
                    raw_debit_acct
                    and raw_debit_acct.isdigit()
                    and len(raw_debit_acct) == 11
                    and raw_debit_acct != "0" * 11
                ):
                    payer_acct = raw_debit_acct
                blankett = line[15:25].strip()
                prev = payments[last_payment_idx]
                ref = prev.reference
                if blankett and blankett != "0" * len(blankett):
                    ref = f"{ref or ''}/{blankett}".lstrip("/")
                payments[last_payment_idx] = ParsedOcrPayment(
                    index=prev.index,
                    payment_date=prev.payment_date,
                    amount=prev.amount,
                    currency=prev.currency,
                    direction=prev.direction,
                    kid=prev.kid,
                    payer_name=prev.payer_name,
                    payer_account=payer_acct,
                    remittance=prev.remittance,
                    reference=ref,
                )
            continue

        if service_code == "09" and record_type == "32":
            tx_no = line[8:15].strip()
            free_text = line[15:55].strip()
            if free_text and last_payment_idx is not None and (not tx_no or tx_no == last_tx_no):
                prev = payments[last_payment_idx]
                joined = f"{prev.remittance} {free_text}".strip() if prev.remittance else free_text
                payments[last_payment_idx] = ParsedOcrPayment(
                    index=prev.index,
                    payment_date=prev.payment_date,
                    amount=prev.amount,
                    currency=prev.currency,
                    direction=prev.direction,
                    kid=prev.kid,
                    payer_name=prev.payer_name,
                    payer_account=prev.payer_account,
                    remittance=joined[:500],
                    reference=prev.reference,
                )
            continue

        if service_code == "09" and record_type == "88":
            stated_tx_raw = line[8:16].strip()
            stated_sum_raw = line[24:41].strip()
            if stated_tx_raw.isdigit():
                stated_tx = int(stated_tx_raw)
                if stated_tx != oppdrag_tx_count:
                    raise InvalidOcrFileError(
                        f"sluttrecord oppdrag (NY090088) oppgir {stated_tx} transaksjoner, "
                        f"men filen inneholder {oppdrag_tx_count}"
                    )
            if stated_sum_raw.isdigit():
                stated_sum = _parse_ore_amount(
                    stated_sum_raw, line_no=line_no, field_name="oppdragssum"
                )
                if stated_sum != oppdrag_sum:
                    raise InvalidOcrFileError(
                        f"sluttrecord oppdrag (NY090088) oppgir sum {stated_sum} kr, "
                        f"men transaksjonene summerer til {oppdrag_sum} kr"
                    )
            continue

        if service_code in {"00", "09"} and record_type == "89":
            stated_tx_raw = line[8:16].strip()
            stated_sum_raw = line[24:41].strip()
            if stated_tx_raw.isdigit():
                stated_tx = int(stated_tx_raw)
                if stated_tx != total_tx_count:
                    raise InvalidOcrFileError(
                        f"sluttrecord forsendelse (NY{service_code}0089) oppgir {stated_tx} "
                        f"transaksjoner, men filen inneholder {total_tx_count}"
                    )
            if stated_sum_raw.isdigit():
                stated_sum = _parse_ore_amount(
                    stated_sum_raw, line_no=line_no, field_name="totalsum"
                )
                if stated_sum != total_sum:
                    raise InvalidOcrFileError(
                        f"sluttrecord forsendelse (NY{service_code}0089) oppgir sum "
                        f"{stated_sum} kr, men transaksjonene summerer til {total_sum} kr"
                    )
            continue

        raise InvalidOcrFileError(f"linje {line_no}: ukjent Nets OCR-recordtype «{line[:8]}»")

    if not seen_start or not payments:
        raise InvalidOcrFileError("OCR-filen inneholder ingen gyldige betalingsposter (NY09..30)")

    return ParsedOcrFile(
        file_format=OcrFileFormat.NETS_OCR,
        bank_account_number=bank_account,
        message_id=message_id,
        payments=tuple(payments),
    )


def build_nets_ocr_file(
    *,
    account_number: str,
    payments: Sequence[tuple[str, Decimal, date, str | None]],
    agreement_id: str = "000123456",
    transmission_no: str = "0000001",
    oppdrag_no: str = "0000001",
) -> bytes:
    """Build a spec-compliant 80-character Nets OCR Giro file for testing and tooling.

    Each tuple in ``payments`` is ``(kid, amount_nok, settlement_date, optional_payer_account)``.
    """
    acct = validate_bank_account(account_number)
    lines: list[str] = []
    # Start transmission NY000010
    lines.append(f"NY000010{'00008080'}{transmission_no[:7].zfill(7)}{'00000001'}".ljust(80, "0"))
    # Start oppdrag NY090020
    lines.append(
        f"NY090020{agreement_id[:9].zfill(9)}{oppdrag_no[:7].zfill(7)}{acct}".ljust(80, "0")
    )
    total_ore = 0
    record_count = 2  # NY090020 + NY090088 counted below
    dates: list[date] = []
    for idx, (kid_val, amount, pay_date, payer_acct) in enumerate(payments, start=1):
        tx_no = str(idx).zfill(7)
        ore = int(amount.quantize(ORE) * 100)
        total_ore += ore
        dates.append(pay_date)
        ddmmyy = pay_date.strftime("%d%m%y")
        # Post 1: NY091030
        post1 = (
            f"NY091030"
            f"{tx_no}"
            f"{ddmmyy}"
            f"{'01011'}{'00001'}"
            f"0"
            f"{str(ore).zfill(17)}"
            f"{kid_val.rjust(25)}"
            f"{' ' * 6}"
        )
        lines.append(post1)
        record_count += 1
        # Post 2: NY091031
        debit_str = (payer_acct or "").ljust(11, "0")[:11]
        post2 = (
            f"NY091031"
            f"{tx_no}"
            f"{str(idx).zfill(10)}"
            f"{agreement_id[:9].zfill(9)}"
            f"{'0' * 7}"
            f"{ddmmyy}"
            f"{debit_str}"
            f"{'0' * 22}"
        )
        lines.append(post2)
        record_count += 1

    first_d = min(dates).strftime("%d%m%y") if dates else "010126"
    last_d = max(dates).strftime("%d%m%y") if dates else "010126"
    tx_cnt_str = str(len(payments)).zfill(8)
    rec_cnt_str = str(record_count).zfill(8)
    sum_str = str(total_ore).zfill(17)
    end_oppdrag = f"NY090088{tx_cnt_str}{rec_cnt_str}{sum_str}{last_d}{first_d}{last_d}"
    lines.append(end_oppdrag.ljust(80, "0"))
    end_trans = f"NY000089{tx_cnt_str}{str(len(lines) + 1).zfill(8)}{sum_str}{last_d}"
    lines.append(end_trans.ljust(80, "0"))
    return ("\n".join(lines) + "\n").encode("utf-8")


# --- ISO 20022 camt.054 parser ---------------------------------------------------


def _tx_amount(tx: ET.Element, entry: ET.Element, *, where: str) -> tuple[Decimal, str]:
    amt_el: ET.Element | None = None
    for candidate in (
        camt._child(tx, "Amt"),
        camt._child(tx, "AmtDtls", "TxAmt", "Amt"),
        camt._child(tx, "AmtDtls", "InstdAmt", "Amt"),
        camt._child(entry, "Amt"),
    ):
        if candidate is not None:
            amt_el = candidate
            break
    try:
        return camt._amount(amt_el, where=where)
    except InvalidBankStatementError as error:
        raise InvalidOcrFileError(str(error)) from error


def _extract_kid(tx: ET.Element) -> str | None:
    for info in camt._children(tx, "RmtInf"):
        for structured in camt._children(info, "Strd"):
            ref = camt._text(structured, "CdtrRefInf", "Ref")
            if ref:
                return ref.strip()
    return None


def _extract_remittance(tx: ET.Element) -> str | None:
    parts = [
        " ".join(unstructured.text.split())
        for info in camt._children(tx, "RmtInf")
        for unstructured in camt._children(info, "Ustrd")
        if unstructured.text and unstructured.text.strip()
    ]
    return " ".join(parts) or None


def _extract_payer_account(tx: ET.Element) -> str | None:
    raw = camt._text(tx, "RltdPties", "DbtrAcct", "Id", "IBAN") or camt._text(
        tx, "RltdPties", "DbtrAcct", "Id", "Othr", "Id"
    )
    if not raw:
        return None
    try:
        return validate_bank_account(raw)
    except InvalidBankAccountError:
        return raw[:34]


def parse_camt054(content: bytes) -> ParsedOcrFile:
    """Parse an ISO 20022 ``camt.054`` (``BkToCstmrDbtCdtNtfctn``) XML notification.

    Uses the strict DTD-refusing expat parser from :mod:`myntos.domain.bank.camt`.
    Handles both single-transaction entries and Norwegian batch OCR notifications
    where one ``Ntry`` wraps many ``NtryDtls/TxDtls`` items.
    """
    stripped = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not stripped:
        raise InvalidOcrFileError("camt.054-filen er tom")
    try:
        root = camt.parse_xml_strict(stripped)
    except InvalidBankStatementError as error:
        raise InvalidOcrFileError(str(error)) from error

    match = _CAMT054_NS.match(camt._namespace(root.tag))
    if camt._local(root.tag) != "Document" or match is None:
        raise InvalidOcrFileError(
            "filen er ikke en gyldig ISO 20022 camt.054-melding (BkToCstmrDbtCdtNtfctn)"
        )

    body = camt._child(root, "BkToCstmrDbtCdtNtfctn")
    notifications = list(camt._children(body, "Ntfctn")) if body is not None else []
    if not notifications:
        raise InvalidOcrFileError("camt.054-filen inneholder ingen meldinger (Ntfctn)")

    message_id = camt._text(body, "GrpHdr", "MsgId")
    bank_account: str | None = None
    payments: list[ParsedOcrPayment] = []

    for ntfctn_idx, ntfctn in enumerate(notifications, start=1):
        acct_raw = camt._text(ntfctn, "Acct", "Id", "IBAN") or camt._text(
            ntfctn, "Acct", "Id", "Othr", "Id"
        )
        if acct_raw and bank_account is None:
            try:
                bank_account = validate_bank_account(acct_raw)
            except InvalidBankAccountError:
                bank_account = None

        for entry_idx, entry in enumerate(camt._children(ntfctn, "Ntry"), start=1):
            where = f"Melding {ntfctn_idx}, postering {entry_idx}"
            status = camt._text(entry, "Sts") or camt._text(entry, "Sts", "Cd")
            if status is not None and status != _BOOKED:
                continue

            try:
                entry_dir = camt._sign(entry, where=where)
                booking_date = camt._date(camt._child(entry, "BookgDt")) or camt._date(
                    camt._child(entry, "ValDt")
                )
            except InvalidBankStatementError as error:
                raise InvalidOcrFileError(str(error)) from error
            if booking_date is None:
                raise InvalidOcrFileError(f"{where} mangler bokførings- eller valuteringsdato")

            entry_ref = camt._text(entry, "AcctSvcrRef")
            tx_list = [
                tx
                for batch in camt._children(entry, "NtryDtls")
                for tx in camt._children(batch, "TxDtls")
            ]

            if not tx_list:
                try:
                    amt, ccy = camt._amount(camt._child(entry, "Amt"), where=where)
                except InvalidBankStatementError as error:
                    raise InvalidOcrFileError(str(error)) from error
                if amt <= ZERO:
                    raise InvalidOcrFileError(f"{where} må ha beløp større enn null")
                payments.append(
                    ParsedOcrPayment(
                        index=len(payments),
                        payment_date=booking_date,
                        amount=amt,
                        currency=ccy,
                        direction=entry_dir,
                        kid=None,
                        payer_name=None,
                        payer_account=None,
                        remittance=camt._text(entry, "AddtlNtryInf"),
                        reference=entry_ref,
                    )
                )
                continue

            for tx_idx, tx in enumerate(tx_list, start=1):
                tx_where = f"{where}, transaksjon {tx_idx}"
                amt, ccy = _tx_amount(tx, entry, where=tx_where)
                if amt <= ZERO:
                    raise InvalidOcrFileError(f"{tx_where} må ha beløp større enn null")
                tx_ind = camt._text(tx, "CdtDbtInd")
                if tx_ind == "CRDT":
                    tx_dir = CashFlowDirection.INN
                elif tx_ind == "DBIT":
                    tx_dir = CashFlowDirection.UT
                else:
                    tx_dir = entry_dir

                role = "Dbtr" if tx_dir is CashFlowDirection.INN else "Cdtr"
                payer_name = camt._party_name(tx, role)
                payer_account = _extract_payer_account(tx)
                kid_val = _extract_kid(tx)
                remittance = _extract_remittance(tx)
                tx_ref = (
                    camt._text(tx, "Refs", "AcctSvcrRef")
                    or camt._text(tx, "Refs", "EndToEndId")
                    or entry_ref
                )
                if tx_ref == "NOTPROVIDED":
                    tx_ref = entry_ref

                payments.append(
                    ParsedOcrPayment(
                        index=len(payments),
                        payment_date=booking_date,
                        amount=amt,
                        currency=ccy,
                        direction=tx_dir,
                        kid=kid_val,
                        payer_name=payer_name,
                        payer_account=payer_account,
                        remittance=remittance,
                        reference=tx_ref,
                    )
                )

    if not payments:
        raise InvalidOcrFileError("camt.054-filen inneholder ingen bokførte betalinger")

    return ParsedOcrFile(
        file_format=OcrFileFormat.CAMT054,
        bank_account_number=bank_account,
        message_id=message_id,
        payments=tuple(payments),
    )


def parse_ocr_file(content: bytes) -> ParsedOcrFile:
    """Auto-detect and parse a Nets OCR Giro or ISO 20022 ``camt.054`` payment file."""
    stripped = content.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not stripped:
        raise InvalidOcrFileError("filen er tom")
    if stripped.startswith(b"<"):
        return parse_camt054(stripped)
    if stripped.startswith(b"NY"):
        return parse_nets_ocr(content)
    raise InvalidOcrFileError(
        "ukjent filformat. Last opp en Nets OCR Giro-fil (starter med «NY») eller en "
        "ISO 20022 camt.054 XML-fil"
    )


# --- DB persistence, live KID matching & atomic batch settlement ------------------


def _serialize_payment(p: ParsedOcrPayment) -> dict[str, object]:
    return {
        "index": p.index,
        "payment_date": p.payment_date.isoformat(),
        "amount": f"{p.amount:.2f}",
        "currency": p.currency,
        "direction": p.direction.value,
        "kid": p.kid,
        "payer_name": p.payer_name,
        "payer_account": p.payer_account,
        "remittance": p.remittance,
        "reference": p.reference,
        "settled_voucher_id": None,
        "settled_voucher_no": None,
        "settled_document_id": None,
    }


def _display_ocr_filename(filename: str | None, *, file_format: OcrFileFormat) -> str:
    raw = (filename or "").strip()
    ct = "application/xml" if file_format is OcrFileFormat.CAMT054 else "text/plain"
    fallback = "camt054.xml" if file_format is OcrFileFormat.CAMT054 else "ocr-giro.txt"
    cleaned = sanitise_filename(raw, content_type=ct) if raw else ""
    if not cleaned or (cleaned == "bilag.pdf" and not raw.lower().endswith(".pdf")):
        return fallback
    return cleaned


async def _evaluate_items(
    db: AsyncSession,
    *,
    company: Company,
    raw_items: Sequence[dict[str, object]],
) -> tuple[tuple[OcrItemView, ...], int, int]:
    kids = sorted({str(item["kid"]) for item in raw_items if item.get("kid")})
    settled_doc_ids = {
        int(doc_id)
        for item in raw_items
        if isinstance(doc_id := item.get("settled_document_id"), int)
    }

    docs_by_kid: dict[str, SalesDocument] = {}
    docs_by_id: dict[int, SalesDocument] = {}
    if kids or settled_doc_ids:
        query = (
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.document_number.is_not(None),
                SalesDocument.document_type == DocumentType.FAKTURA,
            )
            .options(selectinload(SalesDocument.lines))
        )
        documents = list(await db.scalars(query))
        for doc in documents:
            docs_by_id[doc.id] = doc
            if doc.payment_reference and doc.payment_reference in kids:
                docs_by_kid[doc.payment_reference] = doc

    matched_docs = list({doc.id: doc for doc in docs_by_kid.values()}.values())
    settlement_map = (
        await faktura_payments.settlements(db, company=company, documents=matched_docs)
        if matched_docs
        else {}
    )

    views: list[OcrItemView] = []
    matched_count = 0
    settled_count = 0

    for item in raw_items:
        idx = int(str(item["index"]))
        pay_date = date.fromisoformat(str(item["payment_date"]))
        amount = Decimal(str(item["amount"])).quantize(ORE)
        currency = str(item.get("currency") or camt.NOK)
        direction = CashFlowDirection(str(item.get("direction") or CashFlowDirection.INN.value))
        kid_val = str(item["kid"]) if item.get("kid") is not None else None
        payer_name = str(item["payer_name"]) if item.get("payer_name") is not None else None
        payer_account = (
            str(item["payer_account"]) if item.get("payer_account") is not None else None
        )
        remittance = str(item["remittance"]) if item.get("remittance") is not None else None
        reference = str(item["reference"]) if item.get("reference") is not None else None

        raw_vid = item.get("settled_voucher_id")
        settled_voucher_id = int(raw_vid) if isinstance(raw_vid, int) else None
        settled_voucher_no = (
            str(item["settled_voucher_no"]) if item.get("settled_voucher_no") is not None else None
        )
        raw_sdoc = item.get("settled_document_id")
        settled_doc_id = int(raw_sdoc) if isinstance(raw_sdoc, int) else None

        matched_doc: SalesDocument | None = None
        if settled_doc_id is not None:
            matched_doc = docs_by_id.get(settled_doc_id)
        if matched_doc is None and kid_val is not None:
            matched_doc = docs_by_kid.get(kid_val)

        outstanding: Decimal | None = None
        if settled_voucher_id is not None:
            match_status: OcrItemMatchStatus = "bokfort"
            matched_count += 1
            settled_count += 1
            if matched_doc is not None and matched_doc.id in settlement_map:
                outstanding = settlement_map[matched_doc.id].outstanding
        elif direction is not CashFlowDirection.INN:
            match_status = "utgaende"
        elif matched_doc is None:
            match_status = "ukjent_kid"
        else:
            st = settlement_map.get(matched_doc.id)
            if (
                st is None
                or st.outstanding <= ZERO
                or st.state
                in {
                    faktura_payments.PaymentState.BETALT,
                    faktura_payments.PaymentState.KREDITERT,
                    faktura_payments.PaymentState.TAPSFORT,
                }
            ):
                match_status = "allerede_betalt"
                outstanding = st.outstanding if st is not None else ZERO
            elif amount > st.outstanding:
                match_status = "overbetaling"
                outstanding = st.outstanding
                matched_count += 1
            else:
                match_status = "treff"
                outstanding = st.outstanding
                matched_count += 1

        views.append(
            OcrItemView(
                index=idx,
                payment_date=pay_date,
                amount=amount,
                currency=currency,
                direction=direction,
                kid=kid_val,
                payer_name=payer_name,
                payer_account=payer_account,
                remittance=remittance,
                reference=reference,
                match_status=match_status,
                document_id=matched_doc.id if matched_doc is not None else None,
                document_number=matched_doc.document_number if matched_doc is not None else None,
                buyer_name=matched_doc.buyer_name if matched_doc is not None else None,
                invoice_outstanding=outstanding,
                settled_voucher_id=settled_voucher_id,
                settled_voucher_no=settled_voucher_no,
            )
        )

    return tuple(views), matched_count, settled_count


async def import_ocr_file(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
    filename: str | None,
    uploaded_by_user_id: int | None,
) -> OcrImportView:
    """Parse, SHA-256 deduplicate, archive, and preview an OCR Giro or camt.054 file."""
    if not content:
        raise InvalidOcrFileError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")

    digest = hashlib.sha256(content).hexdigest()
    existing = await db.scalar(
        select(OcrImportFile).where(
            OcrImportFile.company_id == company.id,
            OcrImportFile.sha256 == digest,
        )
    )
    if existing is not None:
        items, matched_count, settled_count = await _evaluate_items(
            db, company=company, raw_items=existing.items_json
        )
        return OcrImportView(
            record=existing,
            already_imported=True,
            items=items,
            matched_count=matched_count,
            settled_count=settled_count,
        )

    parsed = parse_ocr_file(content)
    raw_items = [_serialize_payment(p) for p in parsed.payments]
    items, matched_count, settled_count = await _evaluate_items(
        db, company=company, raw_items=raw_items
    )

    display_name = _display_ocr_filename(filename, file_format=parsed.file_format)
    content_type = (
        "application/xml" if parsed.file_format is OcrFileFormat.CAMT054 else "text/plain"
    )
    storage_key = await storage.save(
        content=content, filename=display_name, content_type=content_type
    )

    record = OcrImportFile(
        company_id=company.id,
        filename=display_name,
        file_format=parsed.file_format.value,
        byte_size=len(content),
        sha256=digest,
        storage_key=storage_key,
        bank_account_number=parsed.bank_account_number,
        message_id=parsed.message_id[:128] if parsed.message_id else None,
        status=OcrImportStatus.IMPORTERT.value,
        total_count=len(parsed.payments),
        matched_count=matched_count,
        settled_count=settled_count,
        total_amount=parsed.total_amount,
        items_json=raw_items,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    db.add(record)
    await db.flush()

    return OcrImportView(
        record=record,
        already_imported=False,
        items=items,
        matched_count=matched_count,
        settled_count=settled_count,
    )


async def list_ocr_imports(
    db: AsyncSession, *, company: Company, limit: int = 50, offset: int = 0
) -> list[OcrImportView]:
    """List imported OCR / camt.054 files for ``company`` newest first with live KID matches."""
    records = list(
        await db.scalars(
            select(OcrImportFile)
            .where(OcrImportFile.company_id == company.id)
            .order_by(OcrImportFile.uploaded_at.desc(), OcrImportFile.id.desc())
            .offset(max(0, offset))
            .limit(limit)
        )
    )
    views: list[OcrImportView] = []
    for record in records:
        items, matched_count, settled_count = await _evaluate_items(
            db, company=company, raw_items=record.items_json
        )
        views.append(
            OcrImportView(
                record=record,
                already_imported=False,
                items=items,
                matched_count=matched_count,
                settled_count=settled_count,
            )
        )
    return views


async def get_ocr_import(db: AsyncSession, *, company: Company, ocr_file_id: int) -> OcrImportView:
    """Fetch one OCR import scoped to ``company``, or raise 404."""
    record = await db.scalar(
        select(OcrImportFile).where(
            OcrImportFile.id == ocr_file_id,
            OcrImportFile.company_id == company.id,
        )
    )
    if record is None:
        raise OcrImportNotFoundError("finner ikke OCR-importfilen")
    items, matched_count, settled_count = await _evaluate_items(
        db, company=company, raw_items=record.items_json
    )
    return OcrImportView(
        record=record,
        already_imported=False,
        items=items,
        matched_count=matched_count,
        settled_count=settled_count,
    )


async def settle_ocr_import(
    db: AsyncSession,
    *,
    company: Company,
    ocr_file_id: int,
    user_id: int | None,
    item_indices: Sequence[int] | None = None,
    allow_overpayment: bool = False,
) -> OcrSettleResult:
    """Atomically post ``innbetaling_faktura`` vouchers for matched KID payments in an OCR import.

    All selected items run inside the caller's single database transaction: if any
    period is locked, any financial year is closed, or any invoice refuses payment,
    the exception rolls back the entire batch with nothing half-posted.
    """
    record = await db.scalar(
        select(OcrImportFile)
        .where(
            OcrImportFile.id == ocr_file_id,
            OcrImportFile.company_id == company.id,
        )
        .with_for_update()
    )
    if record is None:
        raise OcrImportNotFoundError("finner ikke OCR-importfilen")

    items, _, _ = await _evaluate_items(db, company=company, raw_items=record.items_json)
    wanted_indices = set(item_indices) if item_indices is not None else None
    if wanted_indices is not None:
        valid_indices = {item.index for item in items}
        unknown = sorted(wanted_indices - valid_indices)
        if unknown:
            raise InvalidOcrFileError(f"ugyldig linjeindeks i OCR-import: {unknown}")

    eligible_statuses: set[OcrItemMatchStatus] = {"treff"}
    if allow_overpayment:
        eligible_statuses.add("overbetaling")

    targets = [
        item
        for item in items
        if (wanted_indices is None or item.index in wanted_indices)
        and item.match_status in eligible_statuses
        and item.document_id is not None
    ]
    if not targets:
        if any(item.match_status == "bokfort" for item in items):
            raise OcrAlreadySettledError(
                "alle matchede betalinger i denne OCR-filen er allerede bokført"
            )
        raise InvalidOcrFileError(
            "ingen åpne kundefakturaer matcher KID-betalingene i denne OCR-filen"
        )

    # Copy JSON payload so SQLAlchemy always marks the JSON column dirty.
    updated_raw = [dict(entry) for entry in record.items_json]
    raw_by_index = {int(str(entry["index"])): entry for entry in updated_raw}

    vouchers: list[SettledOcrVoucher] = []
    settled_total = ZERO

    for item in targets:
        assert item.document_id is not None  # noqa: S101 - guaranteed by filter above
        target_doc = await db.scalar(
            select(SalesDocument).where(
                SalesDocument.id == item.document_id,
                SalesDocument.company_id == company.id,
            )
        )
        if target_doc is not None and target_doc.currency_code != "NOK":
            raise InvalidOcrFileError(
                f"faktura {target_doc.document_number} er i {target_doc.currency_code} og kan "
                "ikke bokføres automatisk fra en NOK OCR-fil uten valutabeløp"
            )
        await period_locks.require_period_open(db, company=company, on=item.payment_date)
        doc, tx = await faktura_payments.register_payment(
            db,
            company=company,
            document_pk=item.document_id,
            paid_on=item.payment_date,
            amount=item.amount,
            allow_overpayment=allow_overpayment,
            payment_method=PaymentMethod.BANK,
            created_by_user_id=user_id,
        )
        raw_entry = raw_by_index[item.index]
        raw_entry["settled_voucher_id"] = tx.id
        raw_entry["settled_voucher_no"] = tx.transaction_id
        raw_entry["settled_document_id"] = doc.id
        vouchers.append(
            SettledOcrVoucher(
                item_index=item.index,
                document_id=doc.id,
                document_number=doc.document_number,
                voucher_id=tx.id,
                voucher_no=tx.transaction_id,
                amount=item.amount,
                paid_on=item.payment_date,
            )
        )
        settled_total = (settled_total + item.amount).quantize(ORE)

    refreshed_items, matched_count, settled_count = await _evaluate_items(
        db, company=company, raw_items=updated_raw
    )
    remaining_matchable = sum(
        1 for it in refreshed_items if it.match_status in {"treff", "overbetaling"}
    )
    record.items_json = updated_raw
    record.matched_count = matched_count
    record.settled_count = settled_count
    record.status = (
        OcrImportStatus.BOKFORT.value
        if remaining_matchable == 0
        else OcrImportStatus.DELVIS_BOKFORT.value
    )
    record.settled_at = utc_now()
    record.settled_by_user_id = user_id
    await db.flush()

    return OcrSettleResult(
        ocr_view=OcrImportView(
            record=record,
            already_imported=False,
            items=refreshed_items,
            matched_count=matched_count,
            settled_count=settled_count,
        ),
        vouchers=tuple(vouchers),
        settled_total=settled_total,
    )
