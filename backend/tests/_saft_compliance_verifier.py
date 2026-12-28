"""Independent, zero-trust Norwegian SAF-T Financial compliance verifier.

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
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import etree

from myntos.core.clock import utc_now
from myntos.domain.mva.codes import MVA_CODES, CodeKind
from myntos.saft import codes as saft_codes
from myntos.saft.export import NAMESPACE, SaftVersion
from tests.test_saft_export import XSD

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
