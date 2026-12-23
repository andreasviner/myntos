"""Tests verifying clean Decimal ``rate_percent`` serialization across API routes."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.domain.faktura.vat import percent
from tests.conftest import register
from tests.test_mottak_email import create_company


@pytest.mark.parametrize(
    ("fraction", "expected"),
    [
        (Decimal("0.000000"), "0"),
        (Decimal("0.00"), "0"),
        (Decimal("0.100000"), "10"),
        (Decimal("0.111100"), "11.11"),
        (Decimal("0.120000"), "12"),
        (Decimal("0.150000"), "15"),
        (Decimal("0.250000"), "25"),
        (Decimal("1.000000"), "100"),
    ],
)
def test_percent_strips_trailing_zeros_without_scientific_notation(
    fraction: Decimal, expected: str
) -> None:
    """``percent()`` produces compact decimal strings with no trailing zeroes or exponents."""
    rendered = str(percent(fraction))
    assert rendered == expected
    assert "E" not in rendered and "e" not in rendered


def test_catalogue_and_vat_endpoints_serialize_clean_rate_percent(client: TestClient) -> None:
    """All VAT code catalogues return clean ``rate_percent`` strings ('0', '25', '15', '12')."""
    session = register(client, "rates-clean@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, orgnr="910000004", name="Sats Test AS")["id"]

    expected_by_code = {
        "0": "0",
        "1": "25",
        "11": "15",
        "12": "11.11",
        "13": "12",
        "14": "25",
        "15": "15",
        "3": "25",
        "31": "15",
        "32": "11.11",
        "33": "12",
        "5": "0",
        "81": "25",
        "86": "25",
    }

    # 1. Shared cashflow catalogue
    shared_resp = client.get("/api/v1/cashflow/types")
    assert shared_resp.status_code == 200, shared_resp.text
    shared_rates = {c["code"]: c["rate_percent"] for c in shared_resp.json()["tax_codes"]}
    for code, expected in expected_by_code.items():
        assert shared_rates[code] == expected

    # 2. Company cashflow catalogue
    comp_resp = client.get(f"/api/v1/companies/{company_id}/cashflow/types")
    assert comp_resp.status_code == 200, comp_resp.text
    comp_rates = {c["code"]: c["rate_percent"] for c in comp_resp.json()["tax_codes"]}
    for code, expected in expected_by_code.items():
        assert comp_rates[code] == expected

    # 3. Faktura catalogue
    faktura_resp = client.get("/api/v1/faktura/katalog")
    assert faktura_resp.status_code == 200, faktura_resp.text
    faktura_rates = {o["tax_code"]: o["rate_percent"] for o in faktura_resp.json()["tax_options"]}
    assert faktura_rates["3"] == "25"
    assert faktura_rates["31"] == "15"
    assert faktura_rates["33"] == "12"
    assert faktura_rates["5"] == "0"
    assert faktura_rates["0"] == "0"
    for raw_rate in faktura_rates.values():
        assert "0000" not in raw_rate
        assert "E" not in raw_rate and "e" not in raw_rate

    # 4. Manual voucher tax codes
    manual_resp = client.get(f"/api/v1/companies/{company_id}/manuelt-bilag")
    assert manual_resp.status_code == 200, manual_resp.text
    manual_rates = {c["code"]: c["rate_percent"] for c in manual_resp.json()["tax_codes"]}
    assert manual_rates["0"] == "0"
    assert manual_rates["1"] == "25"
    assert manual_rates["11"] == "15"
    assert manual_rates["12"] == "11.11"
    assert manual_rates["13"] == "12"

    # 5. MVA reclassification transfer codes
    reclass_resp = client.get(f"/api/v1/companies/{company_id}/mva/omposteringer")
    assert reclass_resp.status_code == 200, reclass_resp.text
    transfer_rates = {c["code"]: c["rate_percent"] for c in reclass_resp.json()["transfer_codes"]}
    assert transfer_rates["3"] == "25"
    assert transfer_rates["1"] == "25"
    for raw_rate in transfer_rates.values():
        assert "0000" not in raw_rate
        assert "E" not in raw_rate and "e" not in raw_rate
