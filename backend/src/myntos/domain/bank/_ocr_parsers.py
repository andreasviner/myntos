"""Pure Nets OCR Giro and ISO 20022 camt.054 incoming-payment file parsers."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.domain.bank import camt
from myntos.domain.bank.errors import InvalidBankStatementError, InvalidOcrFileError
from myntos.domain.bank.payment_models import OcrFileFormat
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.posting import ORE, ZERO

_CAMT054_NS = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:camt\.054\.001\.(\d{2})$")
_BOOKED = "BOOK"
# Nets OCR Giro transaction types 18-21 indicate reversals/credits out.
_NETS_REVERSAL_TX_TYPES = frozenset({"18", "19", "20", "21"})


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
    """Build a spec-compliant 80-character Nets OCR Giro file for testing and tooling."""
    acct = validate_bank_account(account_number)
    lines: list[str] = []
    lines.append(f"NY000010{'00008080'}{transmission_no[:7].zfill(7)}{'00000001'}".ljust(80, "0"))
    lines.append(
        f"NY090020{agreement_id[:9].zfill(9)}{oppdrag_no[:7].zfill(7)}{acct}".ljust(80, "0")
    )
    total_ore = 0
    record_count = 2
    dates: list[date] = []
    for idx, (kid_val, amount, pay_date, payer_acct) in enumerate(payments, start=1):
        tx_no = str(idx).zfill(7)
        ore = int(amount.quantize(ORE) * 100)
        total_ore += ore
        dates.append(pay_date)
        ddmmyy = pay_date.strftime("%d%m%y")
        post1 = (
            f"NY091030{tx_no}{ddmmyy}01011000010{str(ore).zfill(17)}{kid_val.rjust(25)}{' ' * 6}"
        )
        debit_str = (payer_acct or "").ljust(11, "0")[:11]
        post2 = (
            f"NY091031{tx_no}{str(idx).zfill(10)}{agreement_id[:9].zfill(9)}"
            f"{'0' * 7}{ddmmyy}{debit_str}{'0' * 22}"
        )
        lines.extend((post1, post2))
        record_count += 2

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
    """Parse an ISO 20022 ``camt.054`` (``BkToCstmrDbtCdtNtfctn``) XML notification."""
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
                tx_dir = (
                    CashFlowDirection.INN
                    if tx_ind == "CRDT"
                    else (CashFlowDirection.UT if tx_ind == "DBIT" else entry_dir)
                )
                role = "Dbtr" if tx_dir is CashFlowDirection.INN else "Cdtr"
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
                        kid=_extract_kid(tx),
                        payer_name=camt._party_name(tx, role),
                        payer_account=_extract_payer_account(tx),
                        remittance=_extract_remittance(tx),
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
