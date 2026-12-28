"""The SAF-T Financial compliance suite: whole companies, exported and checked from the XML up.

The rules and where they come from are in ``_saft_compliance_verifier``. The first tests prove
that it catches the real bugs; the others build companies through the API and must come out
clean. Companies with customs, foreign currency and VAT adjustments are in
``test_saft_compliance_vat.py``.
"""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from lxml import etree

from myntos.domain.faktura.payments import today_in_norway
from myntos.saft import check as saft_check
from myntos.saft import reader as saft_reader
from myntos.saft import voucher_import
from myntos.saft.export import (
    BankAccountEntry,
    SaftVersion,
    build_xml,
    money,
)
from tests._saft_compliance_verifier import (
    NS,
    THIS_YEAR,
    ZERO,
    _text,
    verify_saft_xml,
)
from tests.conftest import register, write
from tests.test_cashflow_api import record
from tests.test_saft_export import _audit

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
