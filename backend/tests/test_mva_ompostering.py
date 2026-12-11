"""Tests for VAT termin transfers (terminflytting) and code-6 pre-registration reclassifications."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, create_company


def _setup_company(
    client: TestClient,
    *,
    vat_registered: bool = True,
    vat_registered_from: date | None = None,
) -> dict[str, Any]:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, vat_registered=vat_registered)
    if vat_registered_from is not None:
        resp = write(
            client,
            "PATCH",
            f"/api/v1/companies/{company['id']}",
            json={"vat_registered_from": vat_registered_from.isoformat()},
        )
        assert resp.status_code == 200, resp.text
        return dict(resp.json())
    return company


def _account_balance(
    client: TestClient, company_id: int, year: int, account_number: str
) -> Decimal:
    """Closing balance (signed debit minus credit) of ``account_number`` for ``year``."""
    resp = client.get(
        f"/api/v1/companies/{company_id}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31", "inkluder_null": "true"},
    )
    assert resp.status_code == 200, resp.text
    for row in resp.json()["rows"]:
        if row["account_number"] == account_number:
            return Decimal(row["closing_balance"])
    return Decimal("0.00")


def test_code6_reclassification_reports_pre_registration_turnover_without_double_counting(
    client: TestClient,
) -> None:
    """Pre-threshold invoices already booked on 3100 without VAT code can be reported on code 6."""
    company = _setup_company(client, vat_registered_from=date(THIS_YEAR, 10, 15))
    cid = company["id"]

    # Step 1: User booked pre-registration invoice on 3100 without a VAT code (40 000 kr).
    book_pre = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": date(THIS_YEAR, 9, 10).isoformat(),
            "description": "Faktura før mva-registrering",
            "explanation": "Faktura under 50 000 kr-grensen, ført uten mva-kode.",
            "lines": [
                {"account_number": "1920", "debit": "40000.00"},
                {"account_number": "3100", "credit": "40000.00"},
            ],
        },
    )
    assert book_pre.status_code == 201, book_pre.text
    revenue_before = _account_balance(client, cid, THIS_YEAR, "3100")

    # Step 2: Reclassify 40 000 kr onto MVA-kode 6 inside the first registered termin
    # (works even on a date before vat_registered_from inside 5. termin).
    reclass = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6",
        json={
            "occurred_on": date(THIS_YEAR, 9, 30).isoformat(),
            "amount": "40000.00",
            "description": "Omsetning før registreringsgrensen i 5. termin",
        },
    )
    assert reclass.status_code == 201, reclass.text
    body = reclass.json()
    assert body["company_id"] == cid
    assert body["tax_code"] == "6"
    assert Decimal(body["basis"]) == Decimal("40000.00")
    assert body["account_number"] == "3100"

    # Revenue on 3100 is unchanged (zero double-counting).
    assert _account_balance(client, cid, THIS_YEAR, "3100") == revenue_before

    # 5. termin MVA-melding now reports 40 000 kr under kode 6 with 0 kr VAT, and reconciles.
    termin5 = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 5},
    ).json()
    code6 = [ln for ln in termin5["lines"] if ln["mva_kode"] == "6"]
    assert len(code6) == 1
    assert Decimal(code6[0]["grunnlag"]) == Decimal("40000.00")
    assert Decimal(code6[0]["merverdiavgift"]) == Decimal("0.00")
    assert Decimal(termin5["reconciliation"]["difference"]) == Decimal("0.00")

    # Listed under /mva/omposteringer, NOT mixed into /mva/spesifikasjoner.
    listed = client.get(
        f"/api/v1/companies/{cid}/mva/omposteringer", params={"aar": THIS_YEAR}
    ).json()
    assert len(listed["code6_reclassifications"]) == 1
    assert listed["code6_reclassifications"][0]["id"] == body["id"]
    spes = client.get(
        f"/api/v1/companies/{cid}/mva/spesifikasjoner", params={"aar": THIS_YEAR}
    ).json()
    assert spes["entries"] == []

    # Cannot be reversed via the spesifikasjoner endpoint (404).
    wrong_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/spesifikasjoner/{body['id']}/reversering",
    )
    assert wrong_rev.status_code == 404

    # Reversing via its own route zeroes code 6 in 5. termin.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6/{body['id']}/reversering",
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["is_reversal"] is True
    assert Decimal(rev.json()["basis"]) == Decimal("-40000.00")

    termin5_after = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 5},
    ).json()
    assert [ln for ln in termin5_after["lines"] if ln["mva_kode"] == "6"] == []

    # Earlier termin before registration is refused.
    too_early = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6",
        json={
            "occurred_on": date(THIS_YEAR, 8, 15).isoformat(),
            "amount": "10000.00",
            "description": "Før registreringstermin",
        },
    )
    assert too_early.status_code == 409
    assert too_early.json()["code"] == "not_vat_registered"

    # Non-income account is refused.
    bad_account = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6",
        json={
            "occurred_on": date(THIS_YEAR, 10, 20).isoformat(),
            "amount": "10000.00",
            "account_number": "4000",
            "description": "Feil kontotype",
        },
    )
    assert bad_account.status_code == 422
    assert bad_account.json()["code"] == "invalid_adjustment"


def test_term_transfer_moves_etterfakturert_mva_between_termins_and_reconciles(
    client: TestClient,
) -> None:
    """Shifting output VAT from 6. to 5. termin keeps revenue unchanged and reconciles both."""
    company = _setup_company(client, vat_registered_from=date(THIS_YEAR, 9, 1))
    cid = company["id"]

    # Book a 12 500 kr gross sale (10 000 basis + 2 500 VAT, code 3) in 6. termin (Nov-Dec).
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": date(THIS_YEAR, 11, 15).isoformat(),
            "gross_amount": "12500.00",
            "description": "Etterfakturering av mva",
            "tax_code": "3",
        },
    )
    assert sale.status_code == 201, sale.text
    revenue_before = _account_balance(client, cid, THIS_YEAR, "3000")

    # Move the 10 000 kr basis (+ 2 500 kr VAT) from 6. termin (Nov 15) to 5. termin (Oct 31).
    moved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": date(THIS_YEAR, 11, 15).isoformat(),
            "to_date": date(THIS_YEAR, 10, 31).isoformat(),
            "tax_code": "3",
            "basis": "10000.00",
            "description": "Flytter etterfakturert mva til 5. termin",
        },
    )
    assert moved.status_code == 201, moved.text
    transfer = moved.json()
    assert transfer["company_id"] == cid
    assert transfer["tax_code"] == "3"
    assert transfer["side"] == "utgaaende"
    assert Decimal(transfer["basis"]) == Decimal("10000.00")
    assert Decimal(transfer["vat_amount"]) == Decimal("2500.00")
    assert transfer["account_number"] == "3000"
    assert transfer["is_reversed"] is False

    # Net revenue on 3000 is unchanged, and clearing account 2990 nets to 0.00 across the year.
    assert _account_balance(client, cid, THIS_YEAR, "3000") == revenue_before
    assert _account_balance(client, cid, THIS_YEAR, "2990") == Decimal("0.00")

    # 6. termin now has 0 VAT (the sale was moved out) and reconciles cleanly.
    t6 = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 6}
    ).json()
    assert t6["lines"] == []
    assert Decimal(t6["fastsatt_merverdiavgift"]) == Decimal("0.00")
    assert Decimal(t6["reconciliation"]["difference"]) == Decimal("0.00")

    # 5. termin now has 10 000 kr basis + 2 500 kr VAT on kode 3 and reconciles cleanly.
    t5 = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 5}
    ).json()
    assert len(t5["lines"]) == 1
    assert t5["lines"][0]["mva_kode"] == "3"
    assert Decimal(t5["lines"][0]["grunnlag"]) == Decimal("10000.00")
    assert Decimal(t5["lines"][0]["merverdiavgift"]) == Decimal("2500.00")
    assert Decimal(t5["reconciliation"]["difference"]) == Decimal("0.00")

    # Reconciliation endpoint (avstemming) also reports 0.00 difference in both termins.
    for termin_idx in (5, 6):
        avst = client.get(
            f"/api/v1/companies/{cid}/mva/avstemming",
            params={"aar": THIS_YEAR, "termin": termin_idx},
        )
        assert avst.status_code == 200, avst.text
        assert Decimal(avst.json()["differanse"]) == Decimal("0.00")

    # Half-reversal through /spesifikasjoner is refused (404).
    half_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/spesifikasjoner/{transfer['from_voucher_id']}/reversering",
    )
    assert half_rev.status_code == 404

    # Reversing via /terminflytting/{id}/reversering reverses both halves atomically.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting/{transfer['to_voucher_id']}/reversering",
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["is_reversed"] is True
    assert rev.json()["reversed_by_from_id"] is not None
    assert rev.json()["reversed_by_to_id"] is not None

    # After reversal: 6. termin is back to 2 500 kr, 5. termin is back to 0 kr, 2990 is 0.00.
    t5_after = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 5}
    ).json()
    t6_after = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 6}
    ).json()
    assert Decimal(t5_after["fastsatt_merverdiavgift"]) == Decimal("0.00")
    assert Decimal(t6_after["fastsatt_merverdiavgift"]) == Decimal("2500.00")
    assert Decimal(t5_after["reconciliation"]["difference"]) == Decimal("0.00")
    assert Decimal(t6_after["reconciliation"]["difference"]) == Decimal("0.00")
    assert _account_balance(client, cid, THIS_YEAR, "2990") == Decimal("0.00")

    # Reversing a second time is refused with 409 already_reversed.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting/{transfer['id']}/reversering",
    )
    assert again.status_code == 409
    assert again.json()["code"] == "already_reversed"


def test_term_transfer_supports_input_vat_and_validates_bounds(client: TestClient) -> None:
    """Input VAT deductions (kode 1) transfer cleanly, and invalid inputs are refused."""
    company = _setup_company(client, vat_registered_from=date(THIS_YEAR, 1, 1))
    cid = company["id"]

    # Same termin is refused.
    same = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": date(THIS_YEAR, 9, 10).isoformat(),
            "to_date": date(THIS_YEAR, 10, 20).isoformat(),
            "tax_code": "3",
            "basis": "5000.00",
            "description": "Samme termin",
        },
    )
    assert same.status_code == 422
    assert same.json()["code"] == "invalid_adjustment"

    # Input VAT code 1 transfer from 5. termin to 6. termin.
    purchase = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": date(THIS_YEAR, 9, 15).isoformat(),
            "gross_amount": "5000.00",
            "description": "Varekjøp",
            "tax_code": "1",
        },
    )
    assert purchase.status_code == 201, purchase.text

    moved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": date(THIS_YEAR, 9, 15).isoformat(),
            "to_date": date(THIS_YEAR, 11, 1).isoformat(),
            "tax_code": "1",
            "basis": "4000.00",
            "description": "Flytter inngående mva til 6. termin",
        },
    )
    assert moved.status_code == 201, moved.text
    assert moved.json()["side"] == "inngaaende"
    assert Decimal(moved.json()["vat_amount"]) == Decimal("1000.00")

    t5 = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 5}
    ).json()
    t6 = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 6}
    ).json()
    assert Decimal(t5["fastsatt_merverdiavgift"]) == Decimal("0.00")
    assert Decimal(t6["fastsatt_merverdiavgift"]) == Decimal("-1000.00")
    assert Decimal(t5["reconciliation"]["difference"]) == Decimal("0.00")
    assert Decimal(t6["reconciliation"]["difference"]) == Decimal("0.00")
    assert _account_balance(client, cid, THIS_YEAR, "2990") == Decimal("0.00")

    # Zero-rate code 6 transfer works without creating VAT lines.
    zero_move = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": date(THIS_YEAR, 9, 15).isoformat(),
            "to_date": date(THIS_YEAR, 11, 1).isoformat(),
            "tax_code": "6",
            "basis": "3000.00",
            "description": "Flytter omsetning kode 6",
        },
    )
    assert zero_move.status_code == 201, zero_move.text
    assert Decimal(zero_move.json()["vat_amount"]) == Decimal("0.00")

    # Company isolation: another company cannot reverse the first company's transfer or code-6 row.
    other = create_company(client, company["organization_id"], orgnr="987654325", name="Annet AS")
    cross_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{other['id']}/mva/terminflytting/{moved.json()['id']}/reversering",
    )
    assert cross_rev.status_code == 404
