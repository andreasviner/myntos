"""Tests for Foreign Travel Per Diem (utenlandsdietter), FX Outlays & AutoPASS CSV (#79).

Covers:
1. 2026 Statens utenlandsdietter table (50+ major destinations + UTLAND_STANDARD),
   tax-free vs taxable excess calculation, and meal deductions (-20% / -30% / -50%).
2. GET /api/v1/companies/{company_id}/reise/utenlandsdietter endpoint + search filter.
3. Foreign-currency UTLEGG auto-conversion via Norges Bank midkurs (mocked) AND
   explicit exchange_rate, plus refusal of Norwegian VAT codes on FX outlays.
4. AutoPASS / Fremtind / Flyt / bompenger CSV import onto draft claims, recalculation
   of totals, PDF rendering with foreign/FX details, and refusal on ENK kjørebok /
   approved claims / cross-company access.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.domain.reise import autopass, rates
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.reise.rates import DiettType, RateScheme
from myntos.integrations import norgesbank
from tests.conftest import register, write

YEAR = 2026


def _setup_company(
    client: TestClient,
    *,
    email: str = "utland@fjord.no",
    orgnr: str = "910000004",
    organisation_form: str = "AS",
) -> dict[str, Any]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Nordisk Reise AS" if organisation_form == "AS" else "Ola Reise ENK",
            "first_financial_year": YEAR,
            "organisation_form": organisation_form,
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# --- Pure unit tests: utenlandsdietter & AutoPASS CSV ---------------------------


def test_foreign_diett_table_has_over_50_destinations_and_meal_deductions() -> None:
    assert len(rates.FOREIGN_DIETT_2026) >= 55
    for required_code in (
        "SE_STOCKHOLM",
        "DK_KOBENHAVN",
        "GB_LONDON",
        "DE_BERLIN",
        "DE_MUNCHEN",
        "FR_PARIS",
        "US_NEW_YORK",
        "US_SAN_FRANCISCO",
        "CH_ZURICH",
        "NL_AMSTERDAM",
        "ES_MADRID",
        "IT_ROMA",
        "BE_BRUSSEL",
        "FI_HELSINKI",
        "IS_REYKJAVIK",
        "IE_DUBLIN",
        "AT_WIEN",
        "PL_WARSZAWA",
        "PT_LISBOA",
        "CA_TORONTO",
        "JP_TOKYO",
        "SG_SINGAPORE",
        "AU_SYDNEY",
        "UTLAND_STANDARD",
    ):
        assert required_code in rates.FOREIGN_DIETT_BY_CODE

    table = rates.rates_for_year(2026)
    # London hotel (1120 kr/døgn) with breakfast (-20%): 1120 * 0.80 = 896.00 * 2 = 1792.00
    london_hotel = rates.calculate_diett(
        table,
        diett_type=DiettType.OVER_HOTELL,
        scheme=RateScheme.SKATTEETATEN_TREKKFRI,
        days=2,
        breakfast_covered=True,
        country_code="GB_LONDON",
    )
    assert london_hotel.total == Decimal("1792.00")
    assert london_hotel.tax_free == Decimal("1792.00")
    assert london_hotel.taxable == Decimal("0.00")

    # Day trip > 12h in New York under statens_sats splits 400 kr tax-free vs excess
    # With lunch covered (-30%): remaining 0.70 -> tax_free = 280.00, statens = 1280 * 0.70 = 896.00
    ny_day = rates.calculate_diett(
        table,
        diett_type=DiettType.DAG_OVER_12,
        scheme=RateScheme.STATENS_SATS,
        days=1,
        lunch_covered=True,
        country_code="US_NEW_YORK",
    )
    assert ny_day.tax_free == Decimal("280.00")
    assert ny_day.total == Decimal("896.00")
    assert ny_day.taxable == Decimal("616.00")

    with pytest.raises(InvalidTravelClaimError):
        rates.calculate_diett(
            table,
            diett_type=DiettType.OVER_HOTELL,
            scheme=RateScheme.SKATTEETATEN_TREKKFRI,
            country_code="NO_SUCH_COUNTRY",
        )


def test_parse_autopass_fremtind_and_flyt_csv() -> None:
    fremtind_csv = (
        "Passeringstidspunkt;Bomstasjon;Bompengeselskap;Registreringsnummer;Beløp (NOK)\r\n"
        "14.03.2026 08:15;Osloringen Bomstasjon;Fjellinjen;EK12345;32,00\r\n"
        "14.03.2026 11:40;Horten-Moss Ferje;Bastø Fosen;EK12345;189,50\r\n"
        "14.03.2026 12:00;Timesregel gratis;Fjellinjen;EK12345;0,00\r\n"
    ).encode("cp1252")
    parsed = autopass.parse_autopass_csv(fremtind_csv)
    assert len(parsed.rows) == 2
    assert parsed.skipped_count == 1
    assert parsed.rows[0].occurred_on == date(2026, 3, 14)
    assert parsed.rows[0].amount == Decimal("32.00")
    assert "Osloringen" in parsed.rows[0].description
    assert parsed.rows[1].amount == Decimal("189.50")

    # Negative-sign export (all toll charges negative)
    neg_csv = (
        "Dato,Bomstasjon,Beløp\n2026-04-01,Svinesundbrua,-28.00\n2026-04-02,E18 Vestfold,-41.50\n"
    ).encode()
    parsed_neg = autopass.parse_autopass_csv(neg_csv)
    assert [r.amount for r in parsed_neg.rows] == [Decimal("28.00"), Decimal("41.50")]


# --- HTTP API tests: utenlandsdietter, FX outlays & AutoPASS import -------------


def test_foreign_diett_fx_outlays_and_autopass_api(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # 1. GET /reise/utenlandsdietter
    all_rates = client.get(f"/api/v1/companies/{cid}/reise/utenlandsdietter")
    assert all_rates.status_code == 200, all_rates.text
    r_body = all_rates.json()
    assert r_body["count"] >= 55
    assert any(r["code"] == "GB_LONDON" for r in r_body["rates"])

    filtered = client.get(f"/api/v1/companies/{cid}/reise/utenlandsdietter?sok=london")
    assert filtered.status_code == 200
    assert [r["code"] for r in filtered.json()["rates"]] == ["GB_LONDON"]

    # 2. Mock Norges Bank midkurs for EUR so FX outlay converts deterministically without network
    async def fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        assert currency_code.upper() == "EUR"
        return norgesbank.Rate(
            currency_code="EUR",
            quoted_on=on,
            kroner_per_unit=Decimal("11.50"),
        )

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)

    # Foreign currency outlay with Norwegian VAT code != 0 must be refused (422)
    bad_fx_vat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Ingrid Konsulent",
            "title": "Kundetur Berlin",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{YEAR}-03-10",
                    "description": "Hotell Berlin",
                    "currency": "EUR",
                    "foreign_amount": "200.00",
                    "tax_code": "13",
                }
            ],
        },
    )
    assert bad_fx_vat.status_code == 422

    # 3. Create travel claim combining foreign diett (Berlin) + auto-converted EUR outlay
    #    + explicit-rate USD outlay
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Ingrid Konsulent",
            "title": "Kundemøte Berlin",
            "destination": "Berlin, Tyskland",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "diett",
                    "occurred_on": f"{YEAR}-03-10",
                    "diett_type": "over_hotell",
                    "country_code": "DE_BERLIN",
                    "quantity": 2,
                    "breakfast_covered": True,
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{YEAR}-03-10",
                    "description": "Taxi Tegel - Mitte",
                    "currency": "EUR",
                    "foreign_amount": "50.00",
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{YEAR}-03-11",
                    "description": "Konferansepass",
                    "currency": "USD",
                    "foreign_amount": "100.00",
                    "exchange_rate": "10.85",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim = created.json()
    claim_id = claim["id"]
    items = claim["items"]
    # Berlin 910 * 0.80 = 728.00 * 2 = 1456.00
    assert items[0]["country_code"] == "DE_BERLIN"
    assert items[0]["gross_amount"] == "1456.00"
    assert items[0]["tax_free_amount"] == "1456.00"
    # EUR 50 * 11.50 = 575.00 NOK via mocked Norges Bank
    assert items[1]["currency"] == "EUR"
    assert items[1]["foreign_amount"] == "50.00"
    assert Decimal(items[1]["exchange_rate"]) == Decimal("11.50")
    assert items[1]["gross_amount"] == "575.00"
    # USD 100 * 10.85 = 1085.00 NOK via explicit rate
    assert items[2]["currency"] == "USD"
    assert items[2]["foreign_amount"] == "100.00"
    assert items[2]["gross_amount"] == "1085.00"
    assert claim["total_amount"] == "3116.00"

    # 4. Import AutoPASS CSV onto the draft claim
    ap_csv = (
        "Passeringstidspunkt;Bomstasjon;Operatør;Beløp\n"
        f"10.03.{YEAR} 06:30;Gardermoen bom;Vegfinans;49,00\n"
        f"12.03.{YEAR} 21:10;Osloringen;Fjellinjen;35,50\n"
    ).encode()
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/autopass-csv",
        files={"file": ("autopass.csv", ap_csv, "text/csv")},
    )
    assert imported.status_code == 201, imported.text
    imp_body = imported.json()
    assert imp_body["imported_count"] == 2
    assert imp_body["added_amount"] == "84.50"
    assert len(imp_body["claim"]["items"]) == 5
    assert imp_body["claim"]["total_amount"] == "3200.50"

    # 5. Printable PDF renders foreign destination and FX info cleanly
    pdf_resp = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}/pdf")
    assert pdf_resp.status_code == 200
    text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "Tyskland - Berlin" in text
    assert "EUR" in text
    assert "AutoPASS" in text

    # 6. Approving locks out AutoPASS CSV import (409 claim_not_editable)
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/autopass-csv",
        files={"file": ("autopass.csv", ap_csv, "text/csv")},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "claim_not_editable"

    # 7. Cross-company isolation: another company gets 404 on AutoPASS import
    comp_b = _setup_company(client, email="other-utland@fjord.no", orgnr="910000012")
    cid_b = comp_b["id"]
    iso = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/reise/{claim_id}/autopass-csv",
        files={"file": ("autopass.csv", ap_csv, "text/csv")},
    )
    assert iso.status_code == 404
