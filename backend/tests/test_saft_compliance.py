"""Independent, zero-trust Norwegian SAF-T Financial compliance test suite.

Validates raw exported XML bytes from first principles against:

1. Official Skatteetaten XSD schemas (v1.30 and v1.40) using both
   ``lxml.etree.XMLSchema`` and ``xmllint``.
2. All semantic rules from Skatteetaten's SAF-T Financial Documentation (v1.7)
   and Technical Description (v1.6), covering the full rule set enforced by
   third-party validators (including Saftlint): XML prolog, no empty elements,
   no not-in-use elements, unsigned numeric values, 2-decimal monetary
   precision, ISO 3166-1 country & ISO 4217 currency enumerations read directly
   from the XSD, MOD-97 IBAN, standard ``Journal/Type`` codes, and valid
   Skatteetaten næringsspesifikasjon groupings and standard tax codes.
3. Namespace-aware XSD ``xs:key`` / ``xs:keyref`` identity constraints that
   standard XSD 1.0 validators miss due to unprefixed XPaths in the official
   OECD schema (notably global ``TransactionID`` uniqueness across journals and
   ``TaxCode`` uniqueness in ``MasterFiles/TaxTable``).
4. Complete double-entry accounting, subledger, and VAT reconciliations:
   - Opening and closing trial balances sum to zero; P&L accounts open at zero.
   - Every GL account reconciles ``Opening + movements == Closing``.
   - ``CustomerID`` and ``SupplierID`` are mutually exclusive and appear only on
     lines whose ``AccountID`` is a declared ``<BalanceAccount>`` of that party.
   - Every customer/supplier ``<BalanceAccount>`` reconciles
     ``Opening + party movements == Closing``, and subledgers tie out to GL
     control accounts (1500, 2400, 1480, 1570, 2900).
   - VAT ``TaxInformation`` reconciles to GL accounts 2700 + 2710 + 2711 across
     ordinary sales/purchases, credit notes, reversals, MVA adjustments,
     proportional VAT, customs declarations, border VAT (14/15), deductible
     reverse charge (81/83/86/88/91 -> 0.00 per Doc v1.7 p. 37), and
     non-deductible reverse charge (82/84/87/89/92 -> output VAT on 2700).
"""

from __future__ import annotations

import functools
import io
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from lxml import etree

from myntos.core.clock import utc_now
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.mva.codes import MVA_CODES, CodeKind
from myntos.saft import check as saft_check
from myntos.saft import codes as saft_codes
from myntos.saft import reader as saft_reader
from myntos.saft import voucher_import
from myntos.saft.export import (
    NAMESPACE,
    BankAccountEntry,
    SaftVersion,
    build_xml,
    money,
)
from tests.conftest import register, write
from tests.test_cashflow_api import record
from tests.test_saft_export import XSD, _audit

FIXTURES = Path(__file__).parent / "fixtures" / "saft"
NS = {"s": NAMESPACE}
ZERO = Decimal("0.00")
CENT = Decimal("0.01")
THIS_YEAR = utc_now().year
LAST_YEAR = THIS_YEAR - 1

STANDARD_JOURNAL_TYPES = frozenset({"GL", "AR", "AP", "A"})
NOT_IN_USE_PATHS = (
    ".//s:SourceDocuments",
    ".//s:GeneralLedgerAccounts/s:Account/s:StandardAccountID",
    ".//s:Transaction/s:CustomerID",
    ".//s:Transaction/s:SupplierID",
    ".//s:ContactPerson/s:Title",
)
MONETARY_TWO_DEC_TAGS = frozenset(
    {
        "Amount",
        "CurrencyAmount",
        "OpeningDebitBalance",
        "OpeningCreditBalance",
        "ClosingDebitBalance",
        "ClosingCreditBalance",
        "TotalDebit",
        "TotalCredit",
        "TaxBase",
    }
)
UNSIGNED_NUMERIC_TAGS = MONETARY_TWO_DEC_TAGS | frozenset(
    {"ExchangeRate", "TaxPercentage", "BaseRate", "NumberOfEntries", "Period", "Quantity"}
)
DATE_TAGS = frozenset(
    {
        "AuditFileDateCreated",
        "AccountCreationDate",
        "TaxVerificationDate",
        "EffectiveDate",
        "ExpirationDate",
        "TransactionDate",
        "SystemEntryDate",
        "GLPostingDate",
        "ModificationDate",
        "ValueDate",
        "DueDate",
        "SelectionStartDate",
        "SelectionEndDate",
        "StartDate",
        "EndDate",
    }
)
_IBAN_RE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")


@functools.lru_cache(maxsize=4)
def _lxml_schema(version: SaftVersion) -> etree.XMLSchema:
    doc = etree.parse(str(XSD[version]))
    return etree.XMLSchema(doc)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(el: etree._Element, path: str) -> str | None:
    node = el.find(path, namespaces=NS)
    return None if node is None else node.text


def _balance_net(el: etree._Element, prefix: str) -> Decimal:
    debit = _text(el, f"s:{prefix}DebitBalance")
    credit = _text(el, f"s:{prefix}CreditBalance")
    if debit is not None and credit is not None:
        raise AssertionError(f"Both {prefix}DebitBalance and {prefix}CreditBalance present")
    if debit is None and credit is None:
        raise AssertionError(f"Neither {prefix}DebitBalance nor {prefix}CreditBalance present")
    return Decimal(debit) if debit is not None else -Decimal(str(credit))


def _valid_iban(iban: str) -> bool:
    if not _IBAN_RE.match(iban):
        return False
    rearranged = iban[4:] + iban[:4]
    expanded = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(expanded) % 97 == 1


def _valid_orgnr(orgnr: str) -> bool:
    if not re.fullmatch(r"\d{9}", orgnr):
        return False
    weights = (3, 2, 7, 6, 5, 4, 3, 2)
    rem = sum(int(d) * w for d, w in zip(orgnr[:8], weights, strict=True)) % 11
    check_digit = 0 if rem == 0 else 11 - rem
    return check_digit < 10 and int(orgnr[8]) == check_digit


def verify_saft_xml(
    xml_bytes: bytes,
    version: SaftVersion,
    *,
    tmp_path: Path | None = None,
    check_vat_gl_reconciliation: bool = True,
    check_subledger_gl_tieout: bool = True,
    allow_midyear_taxcode_split: bool = False,
) -> list[str]:
    """Return a list of all SAF-T compliance violations found in raw ``xml_bytes``.

    An empty list means the file passes XSD, semantic rules, identity keys,
    subledger integrity, GL rollforwards, and VAT reconciliation.
    """
    errors: list[str] = []

    def fail(rule: str, msg: str) -> None:
        errors.append(f"[{rule}] {msg}")

    # --- 1. Encoding & XML prolog ---------------------------------------------
    if xml_bytes.startswith(b"\xef\xbb\xbf"):
        fail("file.encoding.bom", "XML file must not start with a UTF-8 BOM")
    try:
        decoded = xml_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail("file.encoding.utf8", f"Not valid UTF-8: {exc}")
        return errors
    if not decoded.startswith('<?xml version="1.0" encoding="UTF-8"?>'):
        fail(
            "file.xml-declaration",
            f"Expected uppercase double-quoted UTF-8 XML declaration, got {decoded[:50]!r}",
        )

    try:
        doc = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError as exc:
        fail("file.xml.well-formed", f"XML syntax error: {exc}")
        return errors

    if doc.tag != f"{{{NAMESPACE}}}AuditFile":
        fail("file.root", f"Unexpected root element: {doc.tag}")
        return errors

    # --- 2. XSD validation (lxml + xmllint) -----------------------------------
    schema = _lxml_schema(version)
    if not schema.validate(doc):
        for log_entry in schema.error_log:
            fail("xsd.lxml", f"Line {log_entry.line}: {log_entry.message}")

    if tmp_path is not None and shutil.which("xmllint") is not None:
        target = tmp_path / f"verify-{version.value}.xml"
        target.write_bytes(xml_bytes)
        res = subprocess.run(  # noqa: S603 - fixed test command
            ["xmllint", "--noout", "--schema", str(XSD[version]), str(target)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            fail("xsd.xmllint", res.stderr.strip())

    # --- 3. File hygiene (empty elements, not-in-use, numerics, dates) --------
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        lname = _local(el.tag)
        if len(el) == 0:
            if el.text is None or not el.text.strip():
                fail("file.element.empty", f"Empty element <{lname}/>")
                continue
            txt = el.text.strip()
            if lname in UNSIGNED_NUMERIC_TAGS:
                if txt.startswith("-"):
                    fail("file.numeric.unsigned", f"Signed numeric <{lname}>{txt}</{lname}>")
                try:
                    val = Decimal(txt)
                except InvalidOperation:
                    fail("file.numeric.invalid", f"Invalid decimal <{lname}>{txt}</{lname}>")
                else:
                    if val < 0:
                        fail("file.numeric.unsigned", f"Negative value <{lname}>{txt}</{lname}>")
                    if lname in MONETARY_TWO_DEC_TAGS and val != val.quantize(CENT):
                        fail(
                            "file.numeric.decimal-precision",
                            f"More than 2 decimals in <{lname}>{txt}</{lname}>",
                        )
                    if lname == "ExchangeRate" and val <= ZERO:
                        fail(
                            "file.numeric.exchange-rate-positive",
                            f"ExchangeRate must be > 0, got {txt}",
                        )
                    if (
                        lname == "ExchangeRate"
                        and version is SaftVersion.V1_30
                        and val != val.quantize(Decimal("0.00000001"))
                    ):
                        fail(
                            "xsd.v130.exchange-rate",
                            f"v1.30 ExchangeRate exceeds 8 fractional digits: {txt}",
                        )
            if lname in DATE_TAGS:
                try:
                    parsed_date = date.fromisoformat(txt)
                except ValueError:
                    fail("file.date.format", f"Invalid ISO date <{lname}>{txt}</{lname}>")
                else:
                    if not date(1970, 1, 1) <= parsed_date <= date(2100, 12, 31):
                        fail("file.date.range", f"Out-of-range date <{lname}>{txt}</{lname}>")
            if lname in {"Country", "AuditFileCountry"} and txt not in saft_codes.ISO_COUNTRY_CODES:
                fail("file.iso.country", f"Invalid ISO 3166-1 country code: {txt!r}")
            if (
                lname in {"CurrencyCode", "DefaultCurrencyCode"}
                and txt not in saft_codes.ISO_CURRENCY_CODES
            ):
                fail("file.iso.currency", f"Invalid ISO 4217 currency code: {txt!r}")

    for path in NOT_IN_USE_PATHS:
        if doc.find(path, namespaces=NS) is not None:
            fail("file.element.not-in-use", f"Element not in use in Norway present: {path}")

    # --- 4. Header checks -----------------------------------------------------
    header = doc.find("s:Header", namespaces=NS)
    if header is None:
        fail("header.missing", "Missing <Header>")
        return errors

    file_version = _text(header, "s:AuditFileVersion")
    if file_version != version.value:
        fail("header.version", f"AuditFileVersion={file_version!r}, expected {version.value!r}")
    if _text(header, "s:AuditFileCountry") != "NO":
        fail("header.country", "AuditFileCountry must be NO")
    if _text(header, "s:DefaultCurrencyCode") != "NOK":
        fail("header.currency", "DefaultCurrencyCode must be NOK")
    if _text(header, "s:TaxAccountingBasis") != "A":
        fail("header.basis", "TaxAccountingBasis must be A")
    if not _text(header, "s:HeaderComment"):
        fail("header.comment.present", "HeaderComment should be present and non-empty")

    criteria = header.find("s:SelectionCriteria", namespaces=NS)
    if criteria is None:
        fail("header.selection.missing", "Missing SelectionCriteria")
        return errors
    p_start = int(_text(criteria, "s:PeriodStart") or "0")
    p_start_y = int(_text(criteria, "s:PeriodStartYear") or "0")
    p_end = int(_text(criteria, "s:PeriodEnd") or "0")
    p_end_y = int(_text(criteria, "s:PeriodEndYear") or "0")
    if not (1 <= p_start <= 12 and 1 <= p_end <= 12):
        fail("header.selection.periods", f"Invalid period range {p_start}..{p_end}")
    if (p_start_y, p_start) > (p_end_y, p_end):
        fail(
            "header.selection.order",
            f"Start {(p_start_y, p_start)} after end {(p_end_y, p_end)}",
        )
    months_spanned = (p_end_y - p_start_y) * 12 + (p_end - p_start) + 1
    if months_spanned > 12:
        fail("header.selection.max-year", f"Selection spans {months_spanned} months (> 12)")
    if p_start_y >= 2027 and file_version != "1.40":
        fail("header.version.2027", f"Year {p_start_y} requires SAF-T v1.40, got {file_version}")

    comp_orgnr = _text(header, "s:Company/s:RegistrationNumber") or ""
    if re.fullmatch(r"\d{9}", comp_orgnr) and not _valid_orgnr(comp_orgnr):
        fail("header.company.orgnr", f"Invalid Norwegian orgnr mod-11 checksum: {comp_orgnr}")

    contact_first = _text(header, "s:Company/s:Contact/s:ContactPerson/s:FirstName") or ""
    contact_last = _text(header, "s:Company/s:Contact/s:ContactPerson/s:LastName") or ""
    if len(contact_first) > 35:
        fail(
            "header.contact.first-name",
            f"ContactPerson FirstName exceeds 35 chars: {contact_first}",
        )
    if len(contact_last) > 70:
        fail("header.contact.last-name", f"ContactPerson LastName exceeds 70 chars: {contact_last}")

    for iban_el in doc.findall(".//s:BankAccount/s:IBANNumber", namespaces=NS):
        if iban_el.text and not _valid_iban(iban_el.text.strip()):
            fail("header.bank.iban", f"Invalid IBAN checksum: {iban_el.text}")

    # --- 5. MasterFiles keys, groupings & code lists --------------------------
    gl_accounts: dict[str, tuple[Decimal, Decimal]] = {}
    gl_ids_seen: Counter[str] = Counter()
    published_groupings = saft_codes.grouping_pairs(p_start_y)

    for acc in doc.findall("s:MasterFiles/s:GeneralLedgerAccounts/s:Account", namespaces=NS):
        acc_id = _text(acc, "s:AccountID") or ""
        gl_ids_seen[acc_id] += 1
        if _text(acc, "s:AccountType") != "GL":
            fail("master.gl.account-type", f"Account {acc_id} AccountType must be GL")
        gcat = _text(acc, "s:GroupingCategory") or ""
        gcode = _text(acc, "s:GroupingCode") or ""
        if published_groupings is not None and not saft_codes.is_valid_grouping(
            p_start_y, gcat, gcode
        ):
            fail(
                "master.gl.grouping",
                f"Account {acc_id} has invalid grouping ({gcat}, {gcode}) for {p_start_y}",
            )
        try:
            opening = _balance_net(acc, "Opening")
            closing = _balance_net(acc, "Closing")
        except AssertionError as exc:
            fail("master.gl.balance-choice", f"Account {acc_id}: {exc}")
            continue
        gl_accounts[acc_id] = (opening, closing)
        created_str = _text(acc, "s:AccountCreationDate")
        if created_str is not None:
            created_d = date.fromisoformat(created_str)
            if (created_d.year, created_d.month) > (p_end_y, p_end):
                fail(
                    "master.gl.creation-date-future",
                    f"Account {acc_id} AccountCreationDate {created_d} is after exported period",
                )
        if acc_id.isdigit() and 3000 <= int(acc_id) <= 8999 and opening != ZERO:
            fail(
                "accounting.pl.opening-zero",
                f"P&L account {acc_id} must open at 0.00, got {opening}",
            )

    for acc_id, cnt in gl_ids_seen.items():
        if cnt > 1:
            fail("key.account.unique", f"Duplicate GL AccountID {acc_id} ({cnt}x)")

    for bank_gl in doc.findall(".//s:BankAccount/s:GeneralLedgerAccountID", namespaces=NS):
        if bank_gl.text and bank_gl.text not in gl_accounts:
            fail(
                "keyref.bank.gl-account",
                f"BankAccount GeneralLedgerAccountID {bank_gl.text} missing from GL",
            )

    # Customers & Suppliers
    customer_balances: dict[str, dict[str, tuple[Decimal, Decimal]]] = {}
    supplier_balances: dict[str, dict[str, tuple[Decimal, Decimal]]] = {}
    for kind_tag, item_tag, id_tag, store in (
        ("Customers", "Customer", "CustomerID", customer_balances),
        ("Suppliers", "Supplier", "SupplierID", supplier_balances),
    ):
        seen_ids: Counter[str] = Counter()
        for party_el in doc.findall(f"s:MasterFiles/s:{kind_tag}/s:{item_tag}", namespaces=NS):
            pid = _text(party_el, f"s:{id_tag}") or ""
            seen_ids[pid] += 1
            bals: dict[str, tuple[Decimal, Decimal]] = {}
            for bal_el in party_el.findall("s:BalanceAccount", namespaces=NS):
                bal_acc = _text(bal_el, "s:AccountID") or ""
                if bal_acc not in gl_accounts:
                    fail(
                        "keyref.party.balance-account",
                        f"{item_tag} {pid} BalanceAccount {bal_acc} missing from GL",
                    )
                if bal_acc in bals:
                    fail(
                        "master.party.balance-account.unique",
                        f"{item_tag} {pid} lists BalanceAccount {bal_acc} twice",
                    )
                try:
                    bals[bal_acc] = (
                        _balance_net(bal_el, "Opening"),
                        _balance_net(bal_el, "Closing"),
                    )
                except AssertionError as exc:
                    fail("master.party.balance-choice", f"{item_tag} {pid}/{bal_acc}: {exc}")
            store[pid] = bals
        for pid, cnt in seen_ids.items():
            if cnt > 1:
                fail(f"key.{item_tag.lower()}.unique", f"Duplicate {id_tag} {pid} ({cnt}x)")

    # TaxTable
    valid_std_tax = saft_codes.standard_tax_codes()
    tax_code_to_std: dict[str, str] = {}
    tax_code_counts: Counter[str] = Counter()
    tax_types_seen: Counter[str] = Counter()
    for entry_el in doc.findall("s:MasterFiles/s:TaxTable/s:TaxTableEntry", namespaces=NS):
        ttype = _text(entry_el, "s:TaxType") or ""
        tax_types_seen[ttype] += 1
        for det in entry_el.findall("s:TaxCodeDetails", namespaces=NS):
            tcode = _text(det, "s:TaxCode") or ""
            std = _text(det, "s:StandardTaxCode") or ""
            tax_code_counts[tcode] += 1
            tax_code_to_std[tcode] = std
            if std not in valid_std_tax:
                fail("master.tax.standard-code", f"Unknown StandardTaxCode {std!r} on {tcode!r}")
            eff = _text(det, "s:EffectiveDate")
            exp = _text(det, "s:ExpirationDate")
            if eff and exp and date.fromisoformat(eff) > date.fromisoformat(exp):
                fail("master.tax.date-order", f"TaxCode {tcode} EffectiveDate > ExpirationDate")
    for ttype, cnt in tax_types_seen.items():
        if cnt > 1:
            fail("key.tax-type.unique", f"Duplicate TaxType {ttype} ({cnt}x)")
    if not allow_midyear_taxcode_split:
        for tcode, cnt in tax_code_counts.items():
            if cnt > 1:
                fail("key.tax-code.unique", f"Duplicate TaxCode {tcode!r} in TaxTable ({cnt}x)")

    # AnalysisTypeTable
    analysis_pairs: set[tuple[str, str]] = set()
    analysis_counts: Counter[tuple[str, str]] = Counter()
    for at_el in doc.findall(
        "s:MasterFiles/s:AnalysisTypeTable/s:AnalysisTypeTableEntry", namespaces=NS
    ):
        pair = (_text(at_el, "s:AnalysisType") or "", _text(at_el, "s:AnalysisID") or "")
        analysis_counts[pair] += 1
        analysis_pairs.add(pair)
    for pair, cnt in analysis_counts.items():
        if cnt > 1:
            fail("master.analysis.unique", f"Duplicate AnalysisType/ID {pair} ({cnt}x)")

    # Owners (zero personal fnr + required OwnerID + valid AccountID ref)
    owner_counts: Counter[str] = Counter()
    for own_el in doc.findall("s:MasterFiles/s:Owners/s:Owner", namespaces=NS):
        oid = _text(own_el, "s:OwnerID") or ""
        if not oid:
            fail("key.owner.missing", "Owner is missing mandatory OwnerID")
        else:
            owner_counts[oid] += 1
        reg = _text(own_el, "s:RegistrationNumber") or ""
        if re.fullmatch(r"\d{11}", reg):
            fail("privacy.owner.fnr", f"Owner {oid} exposes 11-digit personal identity number")
        for own_acc in own_el.findall("s:AccountID", namespaces=NS):
            if own_acc.text and own_acc.text not in gl_accounts:
                fail(
                    "keyref.owner.account", f"Owner {oid} AccountID {own_acc.text} missing from GL"
                )
    for oid, cnt in owner_counts.items():
        if cnt > 1:
            fail("key.owner.unique", f"Duplicate OwnerID {oid} ({cnt}x)")

    # --- 6. GeneralLedgerEntries, keys, subledgers & VAT ---------------------
    gle = doc.find("s:GeneralLedgerEntries", namespaces=NS)
    if gle is None:
        fail("gl.missing", "Missing GeneralLedgerEntries")
        return errors

    declared_count = int(_text(gle, "s:NumberOfEntries") or "-1")
    declared_debit = Decimal(_text(gle, "s:TotalDebit") or "0")
    declared_credit = Decimal(_text(gle, "s:TotalCredit") or "0")

    journal_ids: Counter[str] = Counter()
    tx_ids_global: Counter[str] = Counter()
    tx_count = 0
    sum_debit = ZERO
    sum_credit = ZERO
    gl_line_net: dict[str, Decimal] = defaultdict(lambda: ZERO)
    cust_line_net: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    supp_line_net: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    vat_taxinfo_net = ZERO
    vat_gl_net = ZERO

    for j_el in gle.findall("s:Journal", namespaces=NS):
        jid = _text(j_el, "s:JournalID") or ""
        jtype = _text(j_el, "s:Type") or ""
        journal_ids[jid] += 1
        if jtype not in STANDARD_JOURNAL_TYPES:
            fail(
                "gl.journal.type",
                f"Journal {jid} uses non-standard Type {jtype!r} "
                f"(expected one of {sorted(STANDARD_JOURNAL_TYPES)})",
            )
        is_vat_settlement_journal = jid == "MVA"

        for tx_el in j_el.findall("s:Transaction", namespaces=NS):
            tx_count += 1
            tx_id = _text(tx_el, "s:TransactionID") or ""
            tx_ids_global[tx_id] += 1
            period = int(_text(tx_el, "s:Period") or "0")
            pyear = int(_text(tx_el, "s:PeriodYear") or "0")
            if not 1 <= period <= 12:
                fail("gl.tx.period", f"Tx {tx_id} invalid Period {period}")
            if not (p_start_y, p_start) <= (pyear, period) <= (p_end_y, p_end):
                fail(
                    "gl.tx.period-range",
                    f"Tx {tx_id} ({pyear}-{period:02d}) outside SelectionCriteria",
                )
            tx_date_str = _text(tx_el, "s:TransactionDate") or ""
            tx_date = date.fromisoformat(tx_date_str)
            if not (p_start_y, p_start) <= (tx_date.year, tx_date.month) <= (p_end_y, p_end):
                fail("gl.tx.date-range", f"Tx {tx_id} date {tx_date} outside SelectionCriteria")

            lines = tx_el.findall("s:Line", namespaces=NS)
            if not lines:
                fail("gl.tx.lines", f"Tx {tx_id} has zero lines")

            tx_debit = ZERO
            tx_credit = ZERO
            rec_ids: Counter[str] = Counter()
            is_vat_settlement_tx = is_vat_settlement_journal or (
                (_text(tx_el, "s:VoucherType") or "") == "mva_avregning"
            )

            for ln in lines:
                rec_id = _text(ln, "s:RecordID") or ""
                rec_ids[rec_id] += 1
                acc_id = _text(ln, "s:AccountID") or ""
                if acc_id not in gl_accounts:
                    fail("keyref.line.account", f"Tx {tx_id}/{rec_id} unknown AccountID {acc_id}")

                deb_el = ln.find("s:DebitAmount", namespaces=NS)
                cred_el = ln.find("s:CreditAmount", namespaces=NS)
                if (deb_el is None) == (cred_el is None):
                    fail(
                        "gl.line.amount-choice",
                        f"Tx {tx_id}/{rec_id} must have exactly one of DebitAmount/CreditAmount",
                    )
                    continue
                is_debit = deb_el is not None
                amt_el = deb_el if deb_el is not None else cred_el
                assert amt_el is not None
                line_amt = Decimal(_text(amt_el, "s:Amount") or "0")
                if is_debit:
                    tx_debit += line_amt
                    sum_debit += line_amt
                    gl_line_net[acc_id] += line_amt
                else:
                    tx_credit += line_amt
                    sum_credit += line_amt
                    gl_line_net[acc_id] -= line_amt

                if not is_vat_settlement_tx and acc_id in {"2700", "2710", "2711"}:
                    vat_gl_net += line_amt if is_debit else -line_amt

                # FX consistency check when ExchangeRate present
                fx_ccy = _text(amt_el, "s:CurrencyCode")
                if fx_ccy is not None:
                    if fx_ccy == "NOK":
                        fail(
                            "gl.line.fx.nok",
                            f"Tx {tx_id}/{rec_id} should not emit CurrencyCode NOK",
                        )
                    fx_amt_str = _text(amt_el, "s:CurrencyAmount")
                    fx_rate_str = _text(amt_el, "s:ExchangeRate")
                    if fx_amt_str is None:
                        fail("gl.line.fx.amount", f"Tx {tx_id}/{rec_id} missing CurrencyAmount")
                    elif fx_rate_str is not None:
                        expected_nok = Decimal(fx_amt_str) * Decimal(fx_rate_str)
                        if abs(expected_nok - line_amt) > Decimal("0.10"):
                            fail(
                                "gl.line.fx.product",
                                f"Tx {tx_id}/{rec_id}: {fx_amt_str} * {fx_rate_str} = "
                                f"{expected_nok:.2f} != {line_amt}",
                            )

                # Subledger placement & mutual exclusivity
                cid = _text(ln, "s:CustomerID")
                sid = _text(ln, "s:SupplierID")
                if cid is not None and sid is not None:
                    fail(
                        "gl.line.party.exclusive",
                        f"Tx {tx_id}/{rec_id} has both CustomerID and SupplierID",
                    )
                if cid is not None:
                    if cid not in customer_balances:
                        fail(
                            "keyref.line.customer", f"Tx {tx_id}/{rec_id} unknown CustomerID {cid}"
                        )
                    elif acc_id not in customer_balances[cid]:
                        fail(
                            "gl.line.customer.subledger-only",
                            f"Tx {tx_id}/{rec_id} places CustomerID {cid} on non-subledger "
                            f"account {acc_id} (declared: {sorted(customer_balances[cid])})",
                        )
                    else:
                        cust_line_net[(cid, acc_id)] += line_amt if is_debit else -line_amt
                if sid is not None:
                    if sid not in supplier_balances:
                        fail(
                            "keyref.line.supplier", f"Tx {tx_id}/{rec_id} unknown SupplierID {sid}"
                        )
                    elif acc_id not in supplier_balances[sid]:
                        fail(
                            "gl.line.supplier.subledger-only",
                            f"Tx {tx_id}/{rec_id} places SupplierID {sid} on non-subledger "
                            f"account {acc_id} (declared: {sorted(supplier_balances[sid])})",
                        )
                    else:
                        supp_line_net[(sid, acc_id)] += line_amt if is_debit else -line_amt

                # Analysis checks
                alloc_by_type: dict[str, Decimal] = defaultdict(lambda: ZERO)
                for an_el in ln.findall("s:Analysis", namespaces=NS):
                    atype = _text(an_el, "s:AnalysisType") or ""
                    aid = _text(an_el, "s:AnalysisID") or ""
                    if (atype, aid) not in analysis_pairs:
                        fail(
                            "keyref.line.analysis",
                            f"Tx {tx_id}/{rec_id} unknown Analysis ({atype}, {aid})",
                        )
                    da = an_el.find("s:DebitAnalysisAmount", namespaces=NS)
                    ca = an_el.find("s:CreditAnalysisAmount", namespaces=NS)
                    if is_debit and ca is not None:
                        fail(
                            "gl.line.analysis.side",
                            f"Tx {tx_id}/{rec_id} debit line has CreditAnalysisAmount",
                        )
                    if not is_debit and da is not None:
                        fail(
                            "gl.line.analysis.side",
                            f"Tx {tx_id}/{rec_id} credit line has DebitAnalysisAmount",
                        )
                    an_amt_el = da if da is not None else ca
                    if an_amt_el is not None:
                        alloc_by_type[atype] += Decimal(_text(an_amt_el, "s:Amount") or "0")
                for atype, total_alloc in alloc_by_type.items():
                    if total_alloc > line_amt:
                        fail(
                            "gl.line.analysis.sum",
                            f"Tx {tx_id}/{rec_id} {atype} sum {total_alloc} > line {line_amt}",
                        )

                # TaxInformation checks
                for tax_el in ln.findall("s:TaxInformation", namespaces=NS):
                    tcode = _text(tax_el, "s:TaxCode") or ""
                    if tcode not in tax_code_to_std:
                        fail("keyref.line.taxcode", f"Tx {tx_id}/{rec_id} unknown TaxCode {tcode}")
                    dtax_el = tax_el.find("s:DebitTaxAmount", namespaces=NS)
                    ctax_el = tax_el.find("s:CreditTaxAmount", namespaces=NS)
                    if (dtax_el is None) == (ctax_el is None):
                        fail(
                            "gl.line.tax.amount-choice",
                            f"Tx {tx_id}/{rec_id} TaxInformation needs exactly one tax amount side",
                        )
                        continue
                    dtax = (
                        Decimal(_text(dtax_el, "s:Amount") or "0") if dtax_el is not None else ZERO
                    )
                    ctax = (
                        Decimal(_text(ctax_el, "s:Amount") or "0") if ctax_el is not None else ZERO
                    )
                    if not is_vat_settlement_tx:
                        vat_taxinfo_net += dtax - ctax

                    std = tax_code_to_std.get(tcode, "")
                    if acc_id in {"2700", "2710", "2711"} and std not in {"14", "15"}:
                        fail(
                            "gl.line.tax.on-vat-account",
                            f"Tx {tx_id}/{rec_id} puts TaxInformation (code {tcode}) "
                            f"on VAT account {acc_id}",
                        )
                    meta = MVA_CODES.get(std)
                    if meta is not None and meta.kind is CodeKind.OMVENDT:
                        if meta.deductible and (dtax != ZERO or ctax != ZERO):
                            fail(
                                "gl.line.tax.reverse-charge-deductible",
                                f"Tx {tx_id}/{rec_id} deductible reverse charge {std} must emit "
                                f"0.00 tax amount (Skatteetaten Doc p. 37), got D={dtax} C={ctax}",
                            )
                        if not meta.deductible and std != "85":
                            if is_debit and dtax > ZERO:
                                fail(
                                    "gl.line.tax.reverse-charge-nondeductible",
                                    f"Tx {tx_id}/{rec_id} non-deductible reverse charge {std} "
                                    f"purchase must use CreditTaxAmount, not DebitTaxAmount={dtax}",
                                )
                            if not is_debit and ctax > ZERO:
                                fail(
                                    "gl.line.tax.reverse-charge-nondeductible",
                                    f"Tx {tx_id}/{rec_id} non-deductible reverse charge {std} "
                                    f"refund must use DebitTaxAmount, not CreditTaxAmount={ctax}",
                                )

            for rec_id, cnt in rec_ids.items():
                if cnt > 1:
                    fail("gl.tx.record-id.unique", f"Tx {tx_id} duplicate RecordID {rec_id}")
            if tx_debit != tx_credit:
                fail("gl.tx.balance", f"Tx {tx_id} unbalanced: D={tx_debit} vs C={tx_credit}")

    for jid, cnt in journal_ids.items():
        if cnt > 1:
            fail("gl.journal.unique", f"Duplicate JournalID {jid} ({cnt}x)")
    for tx_id, cnt in tx_ids_global.items():
        if cnt > 1:
            fail(
                "key.transaction-id.global-unique",
                f"Duplicate TransactionID {tx_id!r} across file ({cnt}x)",
            )

    if declared_count != tx_count:
        fail("gl.control.count", f"NumberOfEntries={declared_count} != actual {tx_count}")
    if declared_debit != sum_debit:
        fail("gl.control.debit", f"TotalDebit={declared_debit} != actual {sum_debit}")
    if declared_credit != sum_credit:
        fail("gl.control.credit", f"TotalCredit={declared_credit} != actual {sum_credit}")
    if sum_debit != sum_credit:
        fail("gl.control.balance", f"TotalDebit {sum_debit} != TotalCredit {sum_credit}")

    # --- 7. Accounting reconciliations ----------------------------------------
    sum_opening = sum((op for op, _ in gl_accounts.values()), ZERO)
    sum_closing = sum((cl for _, cl in gl_accounts.values()), ZERO)
    if sum_opening != ZERO:
        fail("accounting.opening.zero", f"Sum of GL opening balances is {sum_opening} != 0.00")
    if sum_closing != ZERO:
        fail("accounting.closing.zero", f"Sum of GL closing balances is {sum_closing} != 0.00")

    for acc_id, (op, cl) in sorted(gl_accounts.items()):
        expected_cl = op + gl_line_net.get(acc_id, ZERO)
        if expected_cl != cl:
            fail(
                "accounting.gl.rollforward",
                f"Account {acc_id}: Opening {op} + movements {gl_line_net.get(acc_id, ZERO)} "
                f"= {expected_cl} != Closing {cl}",
            )

    subledger_open_by_acc: dict[str, Decimal] = defaultdict(lambda: ZERO)
    subledger_close_by_acc: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for label, store, line_net in (
        ("Customer", customer_balances, cust_line_net),
        ("Supplier", supplier_balances, supp_line_net),
    ):
        for pid, bals in sorted(store.items()):
            for acc_id, (op, cl) in sorted(bals.items()):
                moved = line_net.get((pid, acc_id), ZERO)
                if op + moved != cl:
                    fail(
                        "accounting.subledger.rollforward",
                        f"{label} {pid} on {acc_id}: Opening {op} + movements {moved} "
                        f"= {op + moved} != Closing {cl}",
                    )
                subledger_open_by_acc[acc_id] += op
                subledger_close_by_acc[acc_id] += cl

    if check_subledger_gl_tieout:
        for acc_id in sorted(set(subledger_open_by_acc) | set(subledger_close_by_acc)):
            if acc_id not in gl_accounts:
                continue
            gl_op, gl_cl = gl_accounts[acc_id]
            if subledger_open_by_acc[acc_id] != gl_op:
                fail(
                    "accounting.subledger.gl-opening",
                    f"Control account {acc_id}: subledger opening {subledger_open_by_acc[acc_id]} "
                    f"!= GL opening {gl_op}",
                )
            if subledger_close_by_acc[acc_id] != gl_cl:
                fail(
                    "accounting.subledger.gl-closing",
                    f"Control account {acc_id}: subledger closing {subledger_close_by_acc[acc_id]} "
                    f"!= GL closing {gl_cl}",
                )

    if check_vat_gl_reconciliation and vat_taxinfo_net != vat_gl_net:
        fail(
            "accounting.vat.gl-reconciliation",
            f"Net TaxInformation VAT ({vat_taxinfo_net}) != GL 2700+2710+2711 net ({vat_gl_net})",
        )

    return errors


# --- Pure & Skatteetaten control tests ----------------------------------------


@pytest.mark.parametrize("version", [SaftVersion.V1_30, SaftVersion.V1_40])
def test_pure_audit_snapshot_passes_full_compliance_verifier(
    version: SaftVersion, tmp_path: Path
) -> None:
    xml_bytes = build_xml(_audit(), version)
    assert verify_saft_xml(xml_bytes, version, tmp_path=tmp_path) == []


# --- Self-tests: prove our verifier catches every one of the 5+ real bugs -----


def test_verifier_catches_duplicate_transaction_id_across_journals() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)
    corrupted = xml_bytes.replace(
        b"<TransactionID>SALG-2026-0001</TransactionID>",
        b"<TransactionID>KJOP-2026-0001</TransactionID>",
    )
    errs = verify_saft_xml(corrupted, SaftVersion.V1_40)
    assert any("key.transaction-id.global-unique" in e for e in errs), errs


def test_verifier_catches_party_id_on_non_subledger_pl_line() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)
    # Inject <CustomerID>10000</CustomerID> onto the 3000 income line
    corrupted = xml_bytes.replace(
        b"<AccountID>3000</AccountID><SourceDocumentID>F-1</SourceDocumentID>",
        b"<AccountID>3000</AccountID><SourceDocumentID>F-1</SourceDocumentID><CustomerID>10000</CustomerID>",
    )
    errs = verify_saft_xml(corrupted, SaftVersion.V1_40)
    assert any("gl.line.customer.subledger-only" in e for e in errs), errs


def test_verifier_catches_duplicate_tax_code_in_tax_table() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)
    dup_block = (
        b"<TaxCodeDetails><TaxCode>31</TaxCode><EffectiveDate>2025-01-01</EffectiveDate>"
        b"<ExpirationDate>2025-06-30</ExpirationDate><Description>Dup</Description>"
        b"<TaxPercentage>25</TaxPercentage><Country>NO</Country>"
        b"<StandardTaxCode>31</StandardTaxCode><BaseRate>100</BaseRate></TaxCodeDetails>"
    )
    corrupted = xml_bytes.replace(b"</TaxTableEntry>", dup_block + b"</TaxTableEntry>")
    errs = verify_saft_xml(corrupted, SaftVersion.V1_40)
    assert any("key.tax-code.unique" in e for e in errs), errs


def test_verifier_catches_nonstandard_or_overlong_journal_type() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)
    corrupted = xml_bytes.replace(b"<Type>AP</Type>", b"<Type>beholdning</Type>", 1)
    errs = verify_saft_xml(corrupted, SaftVersion.V1_40)
    assert any("xsd.lxml" in e for e in errs) and any("gl.journal.type" in e for e in errs), errs


def test_verifier_catches_empty_xml_container_and_vat_gl_mismatch() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)
    corrupted = xml_bytes.replace(b"</Header>", b"</Header><EmptyTag/>")
    errs = verify_saft_xml(corrupted, SaftVersion.V1_40)
    assert any("file.element.empty" in e for e in errs), errs

    # Corrupt TaxInformation VAT amount so it disagrees with GL 2700+2710
    bad_vat = xml_bytes.replace(
        b"<CreditTaxAmount><Amount>250.00</Amount></CreditTaxAmount>",
        b"<CreditTaxAmount><Amount>200.00</Amount></CreditTaxAmount>",
    )
    vat_errs = verify_saft_xml(bad_vat, SaftVersion.V1_40)
    assert any("accounting.vat.gl-reconciliation" in e for e in vat_errs), vat_errs


# --- End-to-end live multi-journal API compliance test ------------------------


def test_full_multi_journal_company_passes_complete_saft_compliance(
    client: TestClient, database_url: str, tmp_path: Path
) -> None:
    """Exercise every major Myntos accounting flow in one company and verify raw SAF-T XML.

    Covers:
    - Opening balance (IB) with open customer (1500) & supplier (2400) items
    - Bank account with BIC, currency & GL account link
    - Active & closed dimensions (AnalysisTypeTable + Line/Analysis)
    - Cashflow purchases & sales tagged with customer/supplier (verifying
      CustomerID/SupplierID are NOT emitted on P&L lines) + reversal
    - Issued sales invoice + credit note + customer overpayment onto 2900
      (verifying Customer exports BOTH 1500 and 2900 BalanceAccounts)
    - FX EUR sales invoice (CurrencyCode + CurrencyAmount + ExchangeRate)
    - Supplier invoices with ordinary VAT (1), deductible reverse charge (86),
      non-deductible reverse charge (87), border VAT (14), credit note, and
      supplier prepayment onto 1480 + partial application (verifying Supplier
      exports BOTH 2400 and 1480 BalanceAccounts)
    - Manual voucher (MANUELT)
    - Legacy 10-char ``beholdning`` journal_type row (verifying safe mapping to GL)
    - Export in both v1.30 and v1.40, plus carry-forward into next year (v1.40)
    - Round-trip import of reverse-charge lines (86 & 87) through ``voucher_import``
    """
    session = register(client, "compliance@example.no", full_name="Ingrid Solberg")
    org_id = session["memberships"][0]["organization_id"]

    year = THIS_YEAR
    today = today_in_norway()

    def _on(month: int, day: int) -> date:
        return min(date(year, month, day), today)

    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Compliance Regnskap AS",
            "first_financial_year": year,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "vat_registered": True,
            "address_line": "Karl Johans gate 12",
            "postal_code": "0154",
            "city": "Oslo",
            "country": "NO",
            "phone": "+47 22 33 44 55",
            "email": "post@compliance.no",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    company = created.json()
    cid = company["id"]

    # Enrich bank account with BIC + IBAN + label
    bank_id = company["bank_accounts"][0]["id"]
    patched_bank = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"label": "Driftskonto", "iban": "NO9386011117947", "bic": "DNBANOKKXXX"},
    )
    assert patched_bank.status_code == 200, patched_bank.text

    # Parties
    cust_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Fjord Handel AS",
            "orgnr": "910000012",
            "address_line": "Bryggen 5",
            "postal_code": "5003",
            "city": "Bergen",
            "country": "NO",
        },
    )
    assert cust_resp.status_code == 201, cust_resp.text
    customer_id = cust_resp.json()["id"]

    supp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Nordisk Leveranse AS",
            "orgnr": "915933149",
            "address_line": "Industriveien 8",
            "postal_code": "7042",
            "city": "Trondheim",
            "country": "NO",
        },
    )
    assert supp_resp.status_code == 201, supp_resp.text
    supplier_id = supp_resp.json()["id"]

    # Dimensions: create AVDELING with one active and one closed value
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = next(d["id"] for d in dim_resp.json() if d["code"] == "AVDELING")
    val_active = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Oslo"},
    )
    assert val_active.status_code == 201, val_active.text
    avd_after_1 = next(d for d in val_active.json() if d["id"] == dim_id)
    val_active_id = next(v["id"] for v in avd_after_1["values"] if v["value"] == "10")
    val_closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "20", "description": "Bergen"},
    )
    assert val_closed.status_code == 201, val_closed.text
    avd_after_2 = next(d for d in val_closed.json() if d["id"] == dim_id)
    val_closed_id = next(v["id"] for v in avd_after_2["values"] if v["value"] == "20")

    # 1. Opening balance (IB) with open customer (1500) and supplier (2400) items
    ib_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "100000.00", "credit": "0.00"},
                {
                    "account_number": "1500",
                    "debit": "15000.00",
                    "credit": "0.00",
                    "party_id": customer_id,
                    "description": "Åpen faktura fra i fjor",
                },
                {"account_number": "2000", "debit": "0.00", "credit": "30000.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "77000.00"},
                {
                    "account_number": "2400",
                    "debit": "0.00",
                    "credit": "8000.00",
                    "party_id": supplier_id,
                    "description": "Åpen leverandørfaktura fra i fjor",
                },
            ]
        },
    )
    assert ib_resp.status_code == 201, ib_resp.text

    # 2. Cashflow entries WITH parties (P&L lines must NOT get CustomerID/SupplierID in SAF-T)
    cf_buy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "gross_amount": "1250.00",
            "party_id": supplier_id,
            "occurred_on": _on(2, 10).isoformat(),
            "dimension_value_ids": [val_active_id],
            "description": "Kontantkjøp med leverandør",
        },
    )
    assert cf_buy.status_code == 201, cf_buy.text

    cf_sell = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "gross_amount": "2500.00",
            "party_id": customer_id,
            "occurred_on": _on(2, 15).isoformat(),
            "dimension_value_ids": [val_closed_id],
            "description": "Kontantsalg med kunde",
        },
    )
    assert cf_sell.status_code == 201, cf_sell.text

    # Close Bergen dimension after posting so AnalysisTypeTable exercises Closed status
    close_dim = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/dimensjonsverdier/{val_closed_id}",
        json={"is_active": False},
    )
    assert close_dim.status_code == 200, close_dim.text

    # Reversal of a cashflow voucher (tests credit/debit flip on VAT)
    cf_rev_target = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="500.00",
        occurred_on=_on(2, 18).isoformat(),
        description="Feilført kjøp",
    )
    assert cf_rev_target.status_code == 201, cf_rev_target.text
    rev_id = cf_rev_target.json()["id"]
    rev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{rev_id}/reversal",
        json={"reason": "Feilført bilag som reverseres i test"},
    )
    assert rev_resp.status_code == 201, rev_resp.text

    # 3. Sales invoice (SALG) + customer overpayment onto 2900 + credit note + FX EUR invoice
    draft1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer_id,
            "due_date": date(year, 12, 31).isoformat(),
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Rådgivning mars",
                    "quantity": "10",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft1.status_code == 201, draft1.text
    inv1 = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{draft1.json()['id']}/utsted")
    assert inv1.status_code == 201, inv1.text
    inv1_id = inv1.json()["id"]

    # Overpay 12 500 invoice with 13 000 -> 500 goes to 2900 (secondary Customer BalanceAccount!)
    overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1_id}/innbetalinger",
        json={
            "paid_on": today.isoformat(),
            "amount": "13000.00",
            "payment_method": "bank",
            "allow_overpayment": True,
        },
    )
    assert overpay.status_code == 201, overpay.text

    # Second sales invoice + full credit note
    draft2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer_id,
            "due_date": date(year, 12, 31).isoformat(),
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Leveranse som krediteres",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft2.status_code == 201, draft2.text
    inv2 = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{draft2.json()['id']}/utsted")
    assert inv2.status_code == 201, inv2.text
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv2.json()['id']}/kreditnota",
        json={"issue_date": today.isoformat()},
    )
    assert cn.status_code == 201, cn.text

    # FX EUR sales invoice
    draft_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer_id,
            "due_date": date(year, 12, 31).isoformat(),
            "delivery_date": today.isoformat(),
            "delivery_place": "Berlin",
            "currency_code": "EUR",
            "exchange_rate": "11.50",
            "exchange_rate_date": today.isoformat(),
            "lines": [
                {
                    "description": "Eksport tjeneste til EU",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert draft_fx.status_code == 201, draft_fx.text
    inv_fx = write(
        client, "POST", f"/api/v1/companies/{cid}/faktura/{draft_fx.json()['id']}/utsted"
    )
    assert inv_fx.status_code == 201, inv_fx.text

    # 4. Supplier invoices (KJOP journal): ordinary (1), deductible reverse charge (86),
    #    non-deductible reverse charge (87), border VAT (14), credit note, and 1480 prepayment!
    supp_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "SUP-1001",
            "invoice_date": _on(4, 1).isoformat(),
            "due_date": date(year, 12, 31).isoformat(),
            "lines": [
                {
                    "type_code": "varekjop",
                    "gross_amount": "2500.00",
                    "tax_code": "1",
                    "description": "Ordinært varekjøp 25%",
                },
                {
                    "type_code": "fremmed_tjeneste",
                    "gross_amount": "4000.00",
                    "tax_code": "86",
                    "description": "SaaS fra utlandet med fradrag (kode 86)",
                },
                {
                    "type_code": "fremmed_tjeneste",
                    "gross_amount": "1000.00",
                    "tax_code": "87",
                    "description": "Tjeneste fra utlandet uten fradrag (kode 87)",
                },
                {
                    "type_code": "mva_innforsel",
                    "gross_amount": "750.00",
                    "tax_code": "14",
                    "description": "Innførselsmva på tollpass (kode 14)",
                },
            ],
        },
    )
    assert supp_inv.status_code == 201, supp_inv.text
    supp_inv_id = supp_inv.json()["id"]

    # Supplier credit note (reversing deductible reverse charge 86 + non-deductible 87)
    supp_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "SUP-CN-1",
            "invoice_date": _on(4, 5).isoformat(),
            "due_date": date(year, 12, 31).isoformat(),
            "is_credit_note": True,
            "lines": [
                {
                    "type_code": "fremmed_tjeneste",
                    "gross_amount": "400.00",
                    "tax_code": "86",
                    "description": "Kreditnota kode 86",
                },
                {
                    "type_code": "fremmed_tjeneste",
                    "gross_amount": "200.00",
                    "tax_code": "87",
                    "description": "Kreditnota kode 87",
                },
            ],
        },
    )
    assert supp_cn.status_code == 201, supp_cn.text

    # Supplier prepayment on 1480 + partial application against SUP-1001
    # (verifying Supplier exports BOTH 2400 and 1480 BalanceAccounts!)
    prep_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_id,
            "payment_date": _on(4, 2).isoformat(),
            "amount": "3000.00",
            "prepayment_account_code": "1480",
            "description": "Forskudd til leverandør",
        },
    )
    assert prep_resp.status_code == 201, prep_resp.text
    prep_id = prep_resp.json()["id"]

    apply_prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prep_id}/avregn",
        json={
            "supplier_invoice_id": supp_inv_id,
            "amount": "2000.00",
            "applied_date": _on(4, 6).isoformat(),
        },
    )
    assert apply_prep.status_code == 201, apply_prep.text

    # 5. Manual voucher (MANUELT journal: guarantees multiple journals starting at {year}-0001)
    man_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": _on(5, 1).isoformat(),
            "description": "Ompostering kontorkostnad",
            "explanation": "Ompostering av kontorkostnad mellom kostnadskontoer.",
            "lines": [
                {"account_number": "6800", "debit": "1200.00", "credit": "0.00"},
                {"account_number": "6700", "debit": "0.00", "credit": "1200.00"},
            ],
        },
    )
    assert man_resp.status_code == 201, man_resp.text

    # 6. Simulate a legacy 10-character journal_type="beholdning" row in DB
    #    (from before COUNT_JOURNAL_TYPE was shortened) and an expired prior-year
    #    tax_rate row on code 31 to verify export maps the journal to "GL" and
    #    filters superseded rates out of MasterFiles/TaxTable.
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE journal SET journal_type = 'beholdning' "
                "WHERE company_id = :cid AND journal_id = 'MANUELT'"
            ),
            {"cid": cid},
        )
        tc31 = conn.execute(
            sa.text("SELECT id FROM tax_code WHERE company_id = :cid AND code = '31'"),
            {"cid": cid},
        ).scalar_one()
        conn.execute(
            sa.text(
                "INSERT INTO tax_rate (tax_code_id, rate, valid_from, valid_to) "
                "VALUES (:tcid, '0.200000', :vf, :vt)"
            ),
            {
                "tcid": tc31,
                "vf": date(year - 1, 1, 1).isoformat(),
                "vt": date(year, 1, 1).isoformat(),
            },
        )
    engine.dispose()

    # 7. Check & export in BOTH v1.30 (if allowed) and v1.40, and run full verifier!
    versions_to_test = (
        [SaftVersion.V1_30, SaftVersion.V1_40] if year < 2027 else [SaftVersion.V1_40]
    )
    exported_xml_by_ver: dict[SaftVersion, bytes] = {}
    for ver in versions_to_test:
        chk = client.get(
            f"/api/v1/companies/{cid}/saft/kontroll",
            params={"aar": year, "versjon": ver.value},
        )
        assert chk.status_code == 200, chk.text
        chk_body = chk.json()
        assert chk_body["exportable"] is True, chk_body["findings"]
        blocking_findings = [f for f in chk_body["findings"] if f["severity"] == "feil"]
        assert blocking_findings == []

        fil = client.get(
            f"/api/v1/companies/{cid}/saft/fil",
            params={"aar": year, "versjon": ver.value},
        )
        assert fil.status_code == 200, fil.text
        exported_xml_by_ver[ver] = fil.content

        violations = verify_saft_xml(fil.content, ver, tmp_path=tmp_path)
        assert violations == [], "\n".join(violations)

    # Verify specific structural guarantees on the exported v1.40 file
    root = etree.fromstring(exported_xml_by_ver[SaftVersion.V1_40])

    # Cross-journal globally unique TransactionIDs (KONTANT, KJOP, MANUELT all start at {year}-0001)
    tx_ids = {el.text or "" for el in root.findall(".//s:Transaction/s:TransactionID", NS)}
    assert {
        f"KONTANT-{year}-0001",
        f"KJOP-{year}-0001",
        f"MANUELT-{year}-0001",
    } <= tx_ids
    assert any(tx_id.startswith("SALG-") for tx_id in tx_ids)

    # Standard SAF-T Journal/Type values (never raw Myntos 'bank'/'beholdning')
    jtypes = {_text(j, "s:JournalID"): _text(j, "s:Type") for j in root.findall(".//s:Journal", NS)}
    assert jtypes == {"KJOP": "AP", "KONTANT": "A", "MANUELT": "GL", "SALG": "AR"}

    # Expired prior-year rate on code 31 was filtered out (strictly unique TaxCode)
    tc31_details = [
        d for d in root.findall(".//s:TaxCodeDetails", NS) if _text(d, "s:TaxCode") == "31"
    ]
    assert len(tc31_details) == 1

    # Primary and secondary BalanceAccounts on Customer (1500, 2900) & Supplier (2400, 1480)
    cust_bal_accs = [
        el.text for el in root.findall(".//s:Customers/s:Customer/s:BalanceAccount/s:AccountID", NS)
    ]
    assert cust_bal_accs == ["1500", "2900"]
    supp_bal_accs = [
        el.text for el in root.findall(".//s:Suppliers/s:Supplier/s:BalanceAccount/s:AccountID", NS)
    ]
    assert supp_bal_accs == ["2400", "1480"]

    # BankAccount carries BIC, CurrencyCode, GeneralLedgerAccountID
    bank_el = root.find("s:Header/s:Company/s:BankAccount", NS)
    assert bank_el is not None
    assert _text(bank_el, "s:BIC") == "DNBANOKKXXX"
    assert _text(bank_el, "s:CurrencyCode") == "NOK"
    assert _text(bank_el, "s:GeneralLedgerAccountID") == "1920"

    # HeaderComment & UserID present
    assert _text(root, "s:Header/s:HeaderComment") is not None
    assert _text(root, "s:Header/s:UserID") is not None

    # Reverse charge 86 emits 0.00 tax amount; 87 purchase emits CreditTaxAmount=250.00
    rc86_taxes = [
        ti
        for ti in root.findall(".//s:Line/s:TaxInformation", NS)
        if _text(ti, "s:TaxCode") == "86"
    ]
    assert len(rc86_taxes) == 2  # purchase + credit note
    for ti in rc86_taxes:
        amt = _text(ti, "s:DebitTaxAmount/s:Amount") or _text(ti, "s:CreditTaxAmount/s:Amount")
        assert amt == "0.00"

    rc87_purchase = [
        ti
        for ti in root.findall(".//s:Line[s:DebitAmount]/s:TaxInformation", NS)
        if _text(ti, "s:TaxCode") == "87"
    ]
    assert len(rc87_purchase) == 1
    assert _text(rc87_purchase[0], "s:CreditTaxAmount/s:Amount") == "250.00"
    assert rc87_purchase[0].find("s:DebitTaxAmount", NS) is None

    # 8. Round-trip verification: parse our exported SAF-T XML back through reader + voucher_import!
    parsed = saft_reader.read_entries(io.BytesIO(exported_xml_by_ver[SaftVersion.V1_40]))
    file_codes = parsed.balances.tax_codes or {}
    rc86_kept: list[tuple[Decimal, Decimal, Decimal]] = []
    rc87_kept: list[tuple[Decimal, Decimal, Decimal]] = []
    for entry in parsed.transactions:
        for line in entry.lines:
            kept = voucher_import.vat_as_kept(line, file_codes)
            for t in kept.taxes:
                if t.code == "86":
                    rc86_kept.append((t.base, t.debit_tax, t.credit_tax))
                if t.code == "87":
                    rc87_kept.append((t.base, t.debit_tax, t.credit_tax))
    # Purchase AND credit note for both 86 and 87 round-trip cleanly onto Myntos's line-side VAT!
    assert rc86_kept == [
        (Decimal("4000.00"), Decimal("1000.00"), ZERO),
        (Decimal("400.00"), ZERO, Decimal("100.00")),
    ]
    assert rc87_kept == [
        (Decimal("1000.00"), Decimal("250.00"), ZERO),
        (Decimal("200.00"), ZERO, Decimal("50.00")),
    ]

    # 9. Next year carry-forward (including 2027 -> v1.40) also passes full compliance!
    next_year = year + 1
    next_cf = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="250.00",
        occurred_on=date(next_year, 1, 15).isoformat(),
        description="Første bilag neste år",
    )
    assert next_cf.status_code == 201, next_cf.text

    next_ver = SaftVersion.V1_40 if next_year >= 2027 else SaftVersion.V1_30
    next_fil = client.get(
        f"/api/v1/companies/{cid}/saft/fil",
        params={"aar": next_year, "versjon": next_ver.value},
    )
    assert next_fil.status_code == 200, next_fil.text
    next_violations = verify_saft_xml(next_fil.content, next_ver, tmp_path=tmp_path)
    assert next_violations == [], "\n".join(next_violations)


def test_verifier_catches_invalid_iso_codes_and_future_account_creation_date() -> None:
    xml_bytes = build_xml(_audit(), SaftVersion.V1_40)

    bad_country = xml_bytes.replace(b"<Country>NO</Country>", b"<Country>XX</Country>", 1)
    assert any("file.iso.country" in e for e in verify_saft_xml(bad_country, SaftVersion.V1_40))

    bad_currency = xml_bytes.replace(
        b"<CurrencyCode>NOK</CurrencyCode>", b"<CurrencyCode>ZZZ</CurrencyCode>", 1
    )
    assert any("file.iso.currency" in e for e in verify_saft_xml(bad_currency, SaftVersion.V1_40))

    future_created = xml_bytes.replace(
        b"<AccountCreationDate>2026-01-01</AccountCreationDate>",
        b"<AccountCreationDate>2027-01-01</AccountCreationDate>",
        1,
    )
    assert any(
        "master.gl.creation-date-future" in e
        for e in verify_saft_xml(future_created, SaftVersion.V1_40)
    )


@pytest.mark.parametrize("version", [SaftVersion.V1_30, SaftVersion.V1_40])
def test_sanitization_negative_zero_spaced_iban_and_tax_verification_date(
    version: SaftVersion, tmp_path: Path
) -> None:
    """XML 1.0 control chars, Decimal('-0.00'), spaced IBAN, and TaxVerificationDate."""
    assert money(Decimal("-0.00")) == "0.00"
    assert money(Decimal("-0.0001")) == "0.00"

    base = _audit()
    dirty_company = replace(
        base.company,
        name="Nordmann\x0b Consulting\x00 AS\x08",
        tax_verification_date=date(2025, 4, 15),
        bank_accounts=(
            BankAccountEntry(
                iban="NO93 8601 1117 947",
                bic="dnba nokk xxx",
                currency_code="nok",
                gl_account_id="1920",
            ),
            # Control-char-only bank entry must be dropped rather than emitting <BankAccountNumber/>
            BankAccountEntry(account_number="\x08\x00"),
        ),
    )
    j0 = base.journals[0]
    e0 = j0.entries[0]
    dirty_line = replace(e0.lines[1], description="Papir\x0c og\x1f rekvisita\x00")
    dirty_entry = replace(e0, lines=(e0.lines[0], dirty_line, e0.lines[2]))
    dirty_audit = replace(
        base,
        company=dirty_company,
        journals=(replace(j0, entries=(dirty_entry,)), *base.journals[1:]),
    )

    assert saft_check.check(dirty_audit) == []
    xml_bytes = build_xml(dirty_audit, version)
    assert b"-0.00" not in xml_bytes
    assert verify_saft_xml(xml_bytes, version, tmp_path=tmp_path) == []

    root = etree.fromstring(xml_bytes)
    assert _text(root, "s:Header/s:Company/s:Name") == "Nordmann Consulting AS"
    assert _text(root, "s:Header/s:Company/s:TaxRegistration/s:TaxVerificationDate") == "2025-04-15"
    bank_els = root.findall("s:Header/s:Company/s:BankAccount", NS)
    assert len(bank_els) == 1
    assert _text(bank_els[0], "s:IBANNumber") == "NO9386011117947"
    assert _text(bank_els[0], "s:BIC") == "DNBANOKKXXX"
    assert _text(bank_els[0], "s:CurrencyCode") == "NOK"


def test_advanced_vat_fx_customs_and_yearend_closing_pass_full_saft_compliance(
    client: TestClient, tmp_path: Path
) -> None:
    """End-to-end compliance across FX VAT/revaluation, MVA adjustments, customs 2711, and closing.

    Covers:
    - FX supplier invoice + partial FX payment with realized FX difference + year-end revaluation
    - All four MVA spesifikasjon adjustments (uttak, tapPåKrav, justering +/-, tilbakeføring)
    - Proportional input VAT (forholdsmessig 60 %)
    - Customs declarations on 2711 (deductible 81 and non-deductible 82)
    - AS year-end closing (AVS journal) and closed-year export (v1.30 + v1.40)
    - Next-year carry-forward + FX sales invoice with 25 % Norwegian VAT + FX payment with agio
    """
    session = register(client, "advanced-saft@example.no", full_name="Henrik Dal")
    org_id = session["memberships"][0]["organization_id"]
    year = LAST_YEAR
    next_year = THIS_YEAR
    today = today_in_norway()

    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Avansert SAF-T Test AS",
            "first_financial_year": year,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "vat_registered": True,
            "address_line": "Akersgata 10",
            "postal_code": "0158",
            "city": "Oslo",
            "country": "NO",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Nordisk Kunde AS", "orgnr": "910000012"},
    )
    assert cust.status_code == 201, cust.text
    customer_id = cust.json()["id"]

    supp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Euro Supply GmbH",
            "address_line": "Hauptstrasse 1",
            "postal_code": "10115",
            "city": "Berlin",
            "country": "DE",
        },
    )
    assert supp.status_code == 201, supp.text
    supplier_id = supp.json()["id"]

    # Seed opening bank & equity so closing has positive equity and bank funds
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "200000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "50000.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "150000.00"},
            ]
        },
    )
    assert ib.status_code == 201, ib.text

    # Ordinary revenue in LAST_YEAR so year-end profit is positive
    sale_cf = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="50000.00",
        occurred_on=date(year, 3, 15).isoformat(),
        description="Konsulenttjenester i fjor",
    )
    assert sale_cf.status_code == 201, sale_cf.text

    # FX EUR supplier invoice + partial payment with FX difference + year-end FX revaluation
    fx_supp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "DE-2025-100",
            "invoice_date": date(year, 5, 10).isoformat(),
            "due_date": date(year, 6, 10).isoformat(),
            "currency": "EUR",
            "exchange_rate": "11.50",
            "lines": [
                {
                    "type_code": "fremmed_tjeneste",
                    "gross_amount": "1000.00",
                    "tax_code": "86",
                    "description": "Skyplattform fra Tyskland",
                }
            ],
        },
    )
    assert fx_supp.status_code == 201, fx_supp.text
    fx_supp_id = fx_supp.json()["id"]

    partial_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{fx_supp_id}/betalinger",
        json={
            "paid_on": date(year, 6, 1).isoformat(),
            "amount": "400.00",
            "payment_method": "bank",
            "nok_paid_amount": "4500.00",
        },
    )
    assert partial_pay.status_code == 201, partial_pay.text

    reval = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={
            "as_of_date": date(year, 12, 31).isoformat(),
            "rates": {"EUR": "11.80"},
            "description": "Valutavurdering per 31.12",
        },
    )
    assert reval.status_code == 201, reval.text

    # All four MVA spesifikasjon adjustments (must strictly reconcile with GL 2700+2710+2711)
    for payload in (
        {
            "spesifikasjon": "uttak",
            "occurred_on": date(year, 7, 10).isoformat(),
            "tax_code": "3",
            "amount": "2000.00",
            "description": "Uttak av varer til eier",
        },
        {
            "spesifikasjon": "tapPåKrav",
            "occurred_on": date(year, 8, 12).isoformat(),
            "tax_code": "1",
            "amount": "1250.00",
            "party_id": customer_id,
            "description": "Konstatert tap på kundefordring",
        },
        {
            "spesifikasjon": "justering",
            "occurred_on": date(year, 9, 15).isoformat(),
            "tax_code": "1",
            "amount": "300.00",
            "description": "Positiv justering kapitalvare",
        },
        {
            "spesifikasjon": "justering",
            "occurred_on": date(year, 9, 20).isoformat(),
            "tax_code": "1",
            "amount": "-150.00",
            "description": "Negativ justering kapitalvare",
        },
        {
            "spesifikasjon": "tilbakeføringAvInngåendeMerverdiavgift",
            "occurred_on": date(year, 10, 5).isoformat(),
            "tax_code": "1",
            "amount": "400.00",
            "description": "Tilbakeføring av mva på kjøretøy",
        },
    ):
        adj = write(client, "POST", f"/api/v1/companies/{cid}/mva/spesifikasjoner", json=payload)
        assert adj.status_code == 201, adj.text

    # Proportional input VAT (60 % deductible)
    prop = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": date(year, 10, 20).isoformat(),
            "gross_amount": "10000.00",
            "vat_rate_percent": "25",
            "deductible_percent": "60",
            "cost_account_number": "6300",
            "contra_account_number": "1920",
            "description": "Felles husleie 60 % mva-pliktig",
        },
    )
    assert prop.status_code == 201, prop.text

    # Customs declarations on 2711: deductible code 81 AND non-deductible code 82
    for decl_no, mva_code, val in (
        ("TOLL-2025-001", "81", "10000.00"),
        ("TOLL-2025-002", "82", "2000.00"),
    ):
        decl = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll",
            json={
                "declaration_number": decl_no,
                "declaration_date": date(year, 11, 10).isoformat(),
                "supplier_name": "Euro Supply GmbH",
                "currency": "EUR",
                "customs_value_nok": val,
                "mva_code": mva_code,
            },
        )
        assert decl.status_code == 201, decl.text
        booked = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/{decl.json()['id']}/bokfor",
            json={},
        )
        assert booked.status_code == 200, booked.text

    # Close LAST_YEAR (AS årsavslutning: tax cost + disposition in AVS journal + opens next year)
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": year, "skattekostnad": "2200.00", "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    # Verify LAST_YEAR SAF-T export in BOTH v1.30 and v1.40!
    for ver in (SaftVersion.V1_30, SaftVersion.V1_40):
        chk = client.get(
            f"/api/v1/companies/{cid}/saft/kontroll",
            params={"aar": year, "versjon": ver.value},
        )
        assert chk.status_code == 200, chk.text
        assert chk.json()["exportable"] is True, chk.json()["findings"]

        fil = client.get(
            f"/api/v1/companies/{cid}/saft/fil",
            params={"aar": year, "versjon": ver.value},
        )
        assert fil.status_code == 200, fil.text
        violations = verify_saft_xml(fil.content, ver, tmp_path=tmp_path)
        assert violations == [], f"Year {year} v{ver.value}:\n" + "\n".join(violations)

    # Now in THIS_YEAR: issue FX EUR sales invoice WITH 25 % Norwegian VAT + FX payment with agio
    fx_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer_id,
            "due_date": date(next_year, 12, 31).isoformat(),
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "currency_code": "EUR",
            "exchange_rate": "11.50",
            "exchange_rate_date": today.isoformat(),
            "lines": [
                {
                    "description": "Norsk tjeneste fakturert i EUR med 25 % mva",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert fx_draft.status_code == 201, fx_draft.text
    fx_inv = write(
        client, "POST", f"/api/v1/companies/{cid}/faktura/{fx_draft.json()['id']}/utsted"
    )
    assert fx_inv.status_code == 201, fx_inv.text

    fx_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_inv.json()['id']}/innbetalinger",
        json={
            "paid_on": today.isoformat(),
            "amount": "1250.00",
            "payment_method": "bank",
            "nok_received_amount": "14600.00",
        },
    )
    assert fx_pay.status_code == 201, fx_pay.text

    next_versions = (
        (SaftVersion.V1_30, SaftVersion.V1_40) if next_year < 2027 else (SaftVersion.V1_40,)
    )
    for ver in next_versions:
        fil = client.get(
            f"/api/v1/companies/{cid}/saft/fil",
            params={"aar": next_year, "versjon": ver.value},
        )
        assert fil.status_code == 200, fil.text
        violations = verify_saft_xml(fil.content, ver, tmp_path=tmp_path)
        assert violations == [], f"Year {next_year} v{ver.value}:\n" + "\n".join(violations)


def test_historical_vat_window_future_metadata_and_empty_enk_saft_compliance(
    client: TestClient, database_url: str, tmp_path: Path
) -> None:
    """Historical VAT window, future-dated metadata suppression, and minimal empty ENK."""
    session = register(client, "hist-saft@example.no", full_name="Marte Lind")
    org_id = session["memberships"][0]["organization_id"]
    year = LAST_YEAR
    next_year = THIS_YEAR

    # 1. Company that was VAT-registered in LAST_YEAR (from March 1 to Dec 31),
    #    then deregistered before THIS_YEAR started.
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Historisk Mva AS",
            "first_financial_year": year,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={
            "vat_registered": False,
            "vat_registered_from": date(year, 3, 1).isoformat(),
            "vat_registered_until": date(year, 12, 31).isoformat(),
        },
    )
    assert patched.status_code == 200, patched.text

    # Ensure THIS_YEAR exists and simulate an account created in THIS_YEAR plus a
    # future-only unused TaxRate starting in THIS_YEAR+1.
    sale_last = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="1250.00",
        occurred_on=date(year, 6, 1).isoformat(),
        description="Salg mens selskapet var mva-registrert",
    )
    assert sale_last.status_code == 201, sale_last.text

    sale_this = record(
        client,
        cid,
        type_code="salg_utenfor_loven",
        gross_amount="1000.00",
        occurred_on=date(next_year, 1, 10).isoformat(),
        description="Salg etter utmelding av mva-registeret",
    )
    assert sale_this.status_code == 201, sale_this.text

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as conn:
        # Mark an account used in LAST_YEAR with a future created_date (as happens
        # when historical years are imported into a newly created company).
        conn.execute(
            sa.text(
                "UPDATE account SET created_date = :future "
                "WHERE company_id = :cid AND account_number = '3000'"
            ),
            {"cid": cid, "future": date(next_year, 2, 1).isoformat()},
        )
        # Add an unused future-only TaxCode whose rate begins after LAST_YEAR.
        res = conn.execute(
            sa.text(
                "INSERT INTO tax_code "
                "(company_id, code, description, standard_tax_code, is_reportable) "
                "VALUES (:cid, '99', 'Fremtidig mva-kode', '3', 1) RETURNING id"
            ),
            {"cid": cid},
        )
        tc_future = res.scalar_one()
        conn.execute(
            sa.text(
                "INSERT INTO tax_rate (tax_code_id, rate, valid_from, valid_to) "
                "VALUES (:tcid, '0.250000', :vf, NULL)"
            ),
            {"tcid": tc_future, "vf": date(next_year, 1, 1).isoformat()},
        )
    engine.dispose()

    # LAST_YEAR export MUST carry <TaxRegistration> + <TaxVerificationDate>,
    # MUST omit future AccountCreationDate on 3000, and MUST omit unused future TaxCode 99.
    fil_last = client.get(
        f"/api/v1/companies/{cid}/saft/fil",
        params={"aar": year, "versjon": SaftVersion.V1_40.value},
    )
    assert fil_last.status_code == 200, fil_last.text
    assert verify_saft_xml(fil_last.content, SaftVersion.V1_40, tmp_path=tmp_path) == []

    root_last = etree.fromstring(fil_last.content)
    tax_reg_last = root_last.find("s:Header/s:Company/s:TaxRegistration", NS)
    assert tax_reg_last is not None
    assert _text(tax_reg_last, "s:TaxRegistrationNumber") == "910000004"
    assert _text(tax_reg_last, "s:TaxVerificationDate") == date(year, 3, 1).isoformat()
    acc_3000 = root_last.find(
        "s:MasterFiles/s:GeneralLedgerAccounts/s:Account[s:AccountID='3000']", NS
    )
    assert acc_3000 is not None
    assert acc_3000.find("s:AccountCreationDate", NS) is None
    exported_tax_codes = {
        _text(d, "s:TaxCode") for d in root_last.findall(".//s:TaxCodeDetails", NS)
    }
    assert "99" not in exported_tax_codes

    # THIS_YEAR export MUST omit <TaxRegistration> because company deregistered on Dec 31 LAST_YEAR
    fil_this = client.get(
        f"/api/v1/companies/{cid}/saft/fil",
        params={"aar": next_year, "versjon": SaftVersion.V1_40.value},
    )
    assert fil_this.status_code == 200, fil_this.text
    assert verify_saft_xml(fil_this.content, SaftVersion.V1_40, tmp_path=tmp_path) == []
    root_this = etree.fromstring(fil_this.content)
    assert root_this.find("s:Header/s:Company/s:TaxRegistration", NS) is None

    # 2. Minimal empty non-VAT ENK (no bank accounts, no parties, no vouchers)
    enk = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Tomt Enkeltpersonforetak",
            "first_financial_year": year,
            "organisation_form": "ENK",
            "vat_registered": False,
        },
    )
    assert enk.status_code == 201, enk.text
    enk_id = enk.json()["id"]
    for ver in (SaftVersion.V1_30, SaftVersion.V1_40):
        enk_fil = client.get(
            f"/api/v1/companies/{enk_id}/saft/fil",
            params={"aar": year, "versjon": ver.value},
        )
        assert enk_fil.status_code == 200, enk_fil.text
        assert verify_saft_xml(enk_fil.content, ver, tmp_path=tmp_path) == []


def test_spreadsheet_a07_and_mva_imports_pass_full_saft_v130_and_v140_compliance(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Books built via spreadsheet invoice/expense import, A07 employee bootstrap + payroll,
    and MVA XML must pass Skatteetaten's SAF-T Financial v1.30 and v1.40 XSDs
    (lxml + xmllint), all semantic rules, GL/subledger/VAT tie-outs, and zero-PII checks.
    """
    from cryptography.fernet import Fernet

    from myntos.core.config import get_settings

    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        _run_spreadsheet_a07_mva_saft_compliance(client, tmp_path)
    finally:
        get_settings.cache_clear()


def _run_spreadsheet_a07_mva_saft_compliance(
    client: TestClient,
    tmp_path: Path,
) -> None:
    import json

    from tests.test_faktura_api import make_company

    session = register(client, email="saft-imports-e2e@example.no")
    org_id = session["memberships"][0]["organization_id"]
    year = 2026  # overlap year accepting both SAF-T v1.30 and v1.40
    company_orgnr = "910000020"
    cust_no_orgnr = "910000039"
    supp_orgnr = "910000047"
    # Official synthetic Tenor fnr passing mod-11 (never persisted in plaintext or exported).
    synthetic_fnr = "26829398612"

    created = make_company(
        client,
        org_id,
        orgnr=company_orgnr,
        vat_registered=True,
        first_financial_year=year,
    )
    cid = created["id"]

    # 1. Sales invoices CSV: issued + paid Norwegian invoice, unpaid SE & DK invoices
    #    (testing Norwegian country-name -> ISO normalization), plus an invalid country
    #    that must be rejected cleanly so it cannot break SAF-T ISOCountryCode.
    inv_csv = (
        "\ufeffFakturanr;Kunde;Orgnr;Adresse;Postnr;Poststed;Land;Fakturadato;Forfallsdato;"
        "Beskrivelse;Antall;Enhetspris;MVA;Betalt_dato\n"
        f"S1;Fjord Kunde AS;{cust_no_orgnr};Storgata 1;0150;Oslo;Norge;"
        f"{year}-01-10;{year}-01-24;Rådgivning;10;1000,00;25%;{year}-01-20\n"
        f"S1;Fjord Kunde AS;{cust_no_orgnr};Storgata 1;0150;Oslo;Norge;"
        f"{year}-01-10;{year}-01-24;Servering mat;2;500,00;15%;{year}-01-20\n"
        f"S2;Svensk Partner AB;;Kungsgatan 5;11143;Stockholm;Sverige;"
        f"{year}-01-15;{year}-01-29;Eksport tjeneste;5;1200,00;0%;\n"
        f"S3;Dansk Klient ApS;;Bredgade 12;1260;København;Danmark;"
        f"{year}-01-18;{year}-02-01;Lisens;1;3000,00;0%;\n"
        f"S4;Ugyldig Land AS;;Gate 9;0101;Oslo;Atlantis;"
        f"{year}-01-19;{year}-02-02;Feil land;1;500,00;25%;\n"
    ).encode()
    inv_resp = write(
        client,
        "POST",
        (
            f"/api/v1/companies/{cid}/utvidet/migrering/fakturaer-csv"
            "?mode=utstedt&register_payments=true"
        ),
        files={"file": ("salgsfakturaer.csv", inv_csv, "text/csv")},
    )
    assert inv_resp.status_code == 200, inv_resp.text
    inv_body = inv_resp.json()
    assert inv_body["issued_count"] == 3, inv_body
    assert inv_body["payments_recorded_count"] == 1
    assert inv_body["error_count"] == 1

    # 2. Expenses CSV: paid bank, paid cash, unpaid 2400 supplier invoice, plus a >35-char
    #    invoice number that must be rejected so SourceDocumentID stays SAF-T compliant.
    overlong_inv = "INV-" + "X" * 36
    exp_csv = (
        "\ufeffDato;Forfallsdato;Fakturanr;Leverandør;Orgnr;Kategori;Beskrivelse;"
        "Beløp;MVA;Status;Betalt_via\n"
        f"{year}-01-12;;;Skyhost AS;{supp_orgnr};Programvare;Skytjeneste;1250,00;25%;Betalt;Bank\n"
        f"{year}-01-14;;;Kontor AS;;Kontor;Papir og rekvisita;500,00;25%;Betalt;Kontant\n"
        f"{year}-01-16;{year}-01-31;LEV-2026-42;Regnskap AS;{supp_orgnr};Regnskap;"
        "Månedsregnskap;2500,00;25%;Ubetalt;\n"
        f"{year}-01-17;{year}-02-01;{overlong_inv};Lang Nr AS;;Programvare;"
        "Skal avvises;1000,00;25%;Ubetalt;\n"
    ).encode()
    exp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?dry_run=false",
        files={"file": ("utgifter.csv", exp_csv, "text/csv")},
    )
    assert exp_resp.status_code == 200, exp_resp.text
    exp_body = exp_resp.json()
    assert exp_body["booked_paid_count"] == 2
    assert exp_body["registered_unpaid_count"] == 1
    assert exp_body["error_count"] == 1

    # 3. Altinn A07 JSON bootstrap with historical YTD LONN payroll voucher.
    a07_payload = {
        "mottatt": {
            "fomKalendermaaned": f"{year}-01",
            "tomKalendermaaned": f"{year}-02",
            "opplysningspliktig": {"norskIdentifikator": company_orgnr},
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": "910000055",
                        "inntektsmottaker": [
                            {
                                "norskIdentifikator": synthetic_fnr,
                                "navn": "Kari Testesen",
                                "arbeidsforhold": [
                                    {
                                        "arbeidsforholdId": "AF-2026-1",
                                        "typeArbeidsforhold": "ordinaertArbeidsforhold",
                                        "startdato": f"{year}-01-01",
                                        "yrke": "2512113",
                                        "stillingsprosent": "100.0",
                                        "antallTimerPerUkeSomEnFullStillingTilsvarer": "37.5",
                                    }
                                ],
                                "inntekt": [
                                    {
                                        "beloep": "100000.00",
                                        "inngaarIGrunnlagForFeriepenger": True,
                                        "loennsinntekt": {"beskrivelse": "fastloenn"},
                                    }
                                ],
                                "forskuddstrekk": [{"beloep": "-30000.00"}],
                            }
                        ],
                        "arbeidsgiveravgift": {
                            "loennOgGodtgjoerelse": [
                                {
                                    "sone": "1",
                                    "avgiftsgrunnlagBeloep": "100000.00",
                                    "prosentsatsForAvgiftsberegning": "14.1",
                                }
                            ]
                        },
                    }
                ],
                "betalingsinformasjon": {
                    "sumForskuddstrekk": "-30000.00",
                    "sumArbeidsgiveravgift": "14100.00",
                },
            },
        }
    }
    a07_resp = write(
        client,
        "POST",
        (
            f"/api/v1/companies/{cid}/amelding/import-a07/fil"
            f"?year={year}&month_from=1&month_to=2&save_reconciliation=true&dry_run=false"
        ),
        files={"file": ("a07.json", json.dumps(a07_payload).encode(), "application/json")},
    )
    assert a07_resp.status_code == 200, a07_resp.text
    a07_body = a07_resp.json()
    assert a07_body["employees_created"] == 1
    assert a07_body["employments_created"] == 1
    assert a07_body["ytd_payroll_imported"] is False
    assert a07_body["reconciliation_id"] is not None

    # 3b. Run and post a real monthly payroll run for the A07-bootstrapped employee so
    #     the LONN journal is verified in SAF-T v1.30/v1.40 with zero fnr PII leakage.
    emp_id = a07_body["recipients"][0]["employee_id"]
    assert emp_id is not None
    run_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": year,
            "month": 3,
            "payday": f"{year}-03-25",
            "overrides": [{"employee_id": emp_id, "base_salary": "50000.00"}],
        },
    )
    assert run_draft.status_code == 201, run_draft.text
    run_posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_draft.json()['id']}/bokfor",
    )
    assert run_posted.status_code == 200, run_posted.text

    # 4. Altinn MVA-melding XML import for Termin 1 (recorded as filed elsewhere).
    mva_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="no:skatteetaten:fastsetting:avgift:mva:skattemeldingformerverdiavgift:v1.0">
  <innsending><regnskapssystemsreferanse>ref-t1</regnskapssystemsreferanse></innsending>
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>{year}</aar>
    </skattleggingsperiode>
    <fastsattMerverdiavgift>1800</fastsattMerverdiavgift>
    <mvaSpesifikasjonslinje>
      <mvaKode>3</mvaKode><grunnlag>10000</grunnlag><sats>25</sats><merverdiavgift>2500</merverdiavgift>
    </mvaSpesifikasjonslinje>
    <mvaSpesifikasjonslinje>
      <mvaKode>31</mvaKode><grunnlag>1000</grunnlag><sats>15</sats><merverdiavgift>150</merverdiavgift>
    </mvaSpesifikasjonslinje>
    <mvaSpesifikasjonslinje>
      <mvaKode>1</mvaKode><merverdiavgift>-850</merverdiavgift>
    </mvaSpesifikasjonslinje>
  </skattegrunnlagOgBeregnetSkatt>
  <meldingskategori>alminnelig</meldingskategori>
  <skattepliktig><organisasjonsnummer>{company_orgnr}</organisasjonsnummer></skattepliktig>
</mvaMeldingDto>""".encode()
    mva_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml?dry_run=false&filed_on={year}-04-10",
        files={"file": ("mva-t1.xml", mva_xml, "application/xml")},
    )
    assert mva_resp.status_code == 200, mva_resp.text
    assert mva_resp.json()["marked"] is True

    # 5. Pre-export SAF-T check must have ZERO blocking errors.
    check_resp = client.get(f"/api/v1/companies/{cid}/saft/kontroll", params={"aar": year})
    assert check_resp.status_code == 200, check_resp.text
    check_body = check_resp.json()
    assert check_body["exportable"] is True, check_body
    blocking_findings = [f for f in check_body["findings"] if f["severity"] == "feil"]
    assert blocking_findings == [], blocking_findings

    # 6. Export BOTH SAF-T v1.30 and v1.40 and validate with lxml XSD + xmllint + full
    #    Skatteetaten semantic, GL rollforward, AR/AP subledger, VAT, and zero-PII checks.
    for ver in (SaftVersion.V1_30, SaftVersion.V1_40):
        fil = client.get(
            f"/api/v1/companies/{cid}/saft/fil",
            params={"aar": year, "versjon": ver.value},
        )
        assert fil.status_code == 200, fil.text
        violations = verify_saft_xml(fil.content, ver, tmp_path=tmp_path)
        assert violations == [], f"SAF-T {ver.value} violations: {violations}"

        # Zero employee PII: fødselsnummer from A07 must NEVER appear in SAF-T XML.
        assert synthetic_fnr.encode() not in fil.content

        root = etree.fromstring(fil.content)
        journals = {
            _text(j, "s:JournalID") for j in root.findall("s:GeneralLedgerEntries/s:Journal", NS)
        }
        assert {"SALG", "KONTANT", "KJOP", "LONN"} <= journals

        cust_countries = {
            _text(c, "s:Address/s:Country")
            for c in root.findall("s:MasterFiles/s:Customers/s:Customer", NS)
        }
        assert cust_countries == {"NO", "SE", "DK"}
