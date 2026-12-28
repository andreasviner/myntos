"""SAF-T compliance of whole companies whose VAT is out of the ordinary.

Customs declarations, foreign currency, VAT adjustments, a closed year, and a company that was
only VAT-registered for part of its life. Checked by ``_saft_compliance_verifier``, like the
rest of the suite in ``test_saft_compliance.py``.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import sqlalchemy as sa
from fastapi.testclient import TestClient
from lxml import etree

from myntos.domain.faktura.payments import today_in_norway
from myntos.saft.export import SaftVersion
from tests._saft_compliance_verifier import (
    LAST_YEAR,
    NS,
    THIS_YEAR,
    _text,
    verify_saft_xml,
)
from tests.conftest import register, write
from tests.test_cashflow_api import record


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

    # Customs declarations on 2711: deductible code 81 AND non-deductible code 82. Duty is in
    # the VAT basis, freight is not.
    for decl_no, mva_code, val, duty, freight in (
        ("TOLL-2025-001", "81", "10000.00", "500.00", "300.00"),
        ("TOLL-2025-002", "82", "2000.00", "0", "0"),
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
                "import_charges_nok": duty,
                "freight_nok": freight,
            },
        )
        assert decl.status_code == 201, decl.text
        booked = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utvidet/toll/{decl.json()['id']}/bokfor",
            # Duty and freight are on the forwarder's invoice, so only the VAT is posted here.
            json={"book_freight_duty": False},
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
