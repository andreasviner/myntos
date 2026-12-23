"""Tests for travel claims (reiseregning), employee outlays (utlegg), and ENK kjørebok.

Covers verified 2026 Norwegian statutory rates, tax-free vs taxable/AGA splits,
NS 4102 account groupings, ENK < 6 000 km/year cap and flat-rate diett refusal,
VAT handling on receipt outlays, approval/booking/payout/reversal double-entry
postings, period locks and closed years, printable PDF output, SAF-T exports,
GDPR erasure tombstones, and role/agent-key access control.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.ledger.chart import REISE_ACCOUNTS, REISE_JOURNAL_ID
from myntos.domain.reise.errors import InvalidTravelClaimError, UnsupportedRateYearError
from myntos.domain.reise.rates import (
    DiettType,
    RateScheme,
    calculate_diett,
    calculate_kjoring,
    calculate_nattillegg,
    rates_for_year,
)
from myntos.saft import codes as saft_codes
from tests.conftest import agent_header, register, write

AS_ORGNR = "910000004"
ENK_ORGNR = "910000012"
MINIMAL_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def _setup_company(
    client: TestClient,
    *,
    organisation_form: str = "AS",
    vat_registered: bool = True,
    orgnr: str | None = None,
    name: str | None = None,
    email: str | None = None,
    first_financial_year: int = 2026,
) -> dict[str, Any]:
    form = organisation_form.upper()
    resolved_orgnr = orgnr or (ENK_ORGNR if form == "ENK" else AS_ORGNR)
    resolved_name = name or ("Ola Solheim ENK" if form == "ENK" else "Fjord Drift AS")
    resolved_email = email or ("ola@solheim.no" if form == "ENK" else "eier@fjord.no")
    session = register(client, email=resolved_email, organization_name=f"{resolved_name} konto")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": resolved_orgnr,
            "name": resolved_name,
            "first_financial_year": first_financial_year,
            "address_line": "Storgata 10",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": form,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


# --- Pure unit tests: 2026 statutory rates & NS 4102 groupings -------------------


def test_2026_statutory_rates_and_supplements() -> None:
    rates = rates_for_year(2026)
    assert rates.provisional is False
    assert rates.km_tax_free == Decimal("3.50")
    assert rates.km_statens == Decimal("5.30")
    assert rates.km_statens - rates.km_tax_free == Decimal("1.80")
    assert rates.km_passenger_supplement == Decimal("1.00")
    assert rates.km_trailer_supplement == Decimal("1.00")
    assert rates.km_off_road_supplement == Decimal("1.00")
    assert rates.nattillegg_ulegitimert == Decimal("452.00")
    assert rates.meal_deduction_breakfast == Decimal("0.20")
    assert rates.meal_deduction_lunch == Decimal("0.30")
    assert rates.meal_deduction_dinner == Decimal("0.50")

    # Skatteetaten tax-free mileage + supplements
    tf = calculate_kjoring(
        rates,
        km=Decimal("100"),
        scheme=RateScheme.SKATTEETATEN_TREKKFRI,
        passengers=2,
        trailer=True,
        off_road=True,
    )
    # 100 * (3.50 + 2.00 + 1.00 + 1.00) = 750.00 all tax-free
    assert tf.total == Decimal("750.00")
    assert tf.tax_free == Decimal("750.00")
    assert tf.taxable == Decimal("0.00")

    # Statens reiseregulativ splits excess 1.80 kr/km into taxable / AGA basis
    statens = calculate_kjoring(
        rates,
        km=Decimal("100"),
        scheme=RateScheme.STATENS_SATS,
        passengers=1,
        trailer=False,
        off_road=False,
    )
    # Total: 100 * (5.30 + 1.00) = 630.00; tax-free: 100 * (3.50 + 1.00) = 450.00; taxable: 180.00
    assert statens.total == Decimal("630.00")
    assert statens.tax_free == Decimal("450.00")
    assert statens.taxable == Decimal("180.00")


@pytest.mark.parametrize(
    ("diett_type", "expected_tax_free", "expected_statens", "expected_excess"),
    [
        (DiettType.DAG_6_12, Decimal("200.00"), Decimal("397.00"), Decimal("197.00")),
        (DiettType.DAG_OVER_12, Decimal("400.00"), Decimal("736.00"), Decimal("336.00")),
        (DiettType.OVER_HOTELL, Decimal("693.00"), Decimal("1012.00"), Decimal("319.00")),
        (DiettType.OVER_HYBEL_UTEN_KOK, Decimal("400.00"), Decimal("400.00"), Decimal("0.00")),
        (DiettType.OVER_HYBEL_MED_KOK, Decimal("107.00"), Decimal("107.00"), Decimal("0.00")),
        (DiettType.LANGTRANSPORT, Decimal("400.00"), Decimal("400.00"), Decimal("0.00")),
    ],
)
def test_2026_diett_rates_and_meal_deductions(
    diett_type: DiettType,
    expected_tax_free: Decimal,
    expected_statens: Decimal,
    expected_excess: Decimal,
) -> None:
    rates = rates_for_year(2026)
    tf = calculate_diett(rates, diett_type=diett_type, scheme=RateScheme.SKATTEETATEN_TREKKFRI)
    assert tf.total == expected_tax_free
    assert tf.tax_free == expected_tax_free
    assert tf.taxable == Decimal("0.00")

    st = calculate_diett(rates, diett_type=diett_type, scheme=RateScheme.STATENS_SATS)
    assert st.total == expected_statens
    assert st.tax_free == expected_tax_free
    assert st.taxable == expected_excess


def test_meal_deductions_and_nattillegg_and_year_bounds() -> None:
    rates = rates_for_year(2026)
    # Breakfast (-20 %) + dinner (-50 %) => 30 % remaining on Statens hotell (1012) & tax-free (693)
    reduced = calculate_diett(
        rates,
        diett_type=DiettType.OVER_HOTELL,
        scheme=RateScheme.STATENS_SATS,
        days=2,
        breakfast_covered=True,
        dinner_covered=True,
    )
    # Per day: 1012 * 0.30 = 303.60 (total), 693 * 0.30 = 207.90 (tax-free), 95.70 (taxable)
    assert reduced.total == Decimal("607.20")
    assert reduced.tax_free == Decimal("415.80")
    assert reduced.taxable == Decimal("191.40")

    # All three meals covered (100 % deduction) is refused
    with pytest.raises(InvalidTravelClaimError):
        calculate_diett(
            rates,
            diett_type=DiettType.OVER_HOTELL,
            scheme=RateScheme.SKATTEETATEN_TREKKFRI,
            breakfast_covered=True,
            lunch_covered=True,
            dinner_covered=True,
        )

    # Ulegitimert nattillegg: 452 kr/natt tax-free
    nights = calculate_nattillegg(rates, nights=3)
    assert nights.total == Decimal("1356.00")
    assert nights.tax_free == Decimal("1356.00")
    assert nights.taxable == Decimal("0.00")

    # Unsupported year (< 2026) refused; 2027 confirmed (PM-2026-11 domestic state rates:
    # 5.71 kr/km, 1080 kr hotel, 782 kr day >12h, 422 kr day 6-12h; tax-free 712/110 kr);
    # foreign 2027 rates remain provisional; future year (> 2027) returns provisional 2027 rates.
    with pytest.raises(UnsupportedRateYearError):
        rates_for_year(2025)
    confirmed_2027 = rates_for_year(2027)
    assert confirmed_2027.provisional is False
    assert confirmed_2027.foreign_provisional is True
    assert confirmed_2027.year == 2027
    assert confirmed_2027.km_tax_free == Decimal("3.50")
    assert confirmed_2027.km_statens == Decimal("5.71")
    assert confirmed_2027.km_excess == Decimal("2.21")
    assert confirmed_2027.diett[DiettType.DAG_6_12].tax_free == Decimal("200.00")
    assert confirmed_2027.diett[DiettType.DAG_6_12].statens == Decimal("422.00")
    assert confirmed_2027.diett[DiettType.DAG_OVER_12].tax_free == Decimal("400.00")
    assert confirmed_2027.diett[DiettType.DAG_OVER_12].statens == Decimal("782.00")
    assert confirmed_2027.diett[DiettType.OVER_HOTELL].tax_free == Decimal("712.00")
    assert confirmed_2027.diett[DiettType.OVER_HOTELL].statens == Decimal("1080.00")
    assert confirmed_2027.diett[DiettType.OVER_HOTELL].excess == Decimal("368.00")
    assert confirmed_2027.diett[DiettType.OVER_HYBEL_MED_KOK].tax_free == Decimal("110.00")

    provisional = rates_for_year(2028)
    assert provisional.provisional is True
    assert provisional.year == 2028
    assert provisional.km_tax_free == Decimal("3.50")


def test_reise_seed_accounts_match_skatteetaten_groupings() -> None:
    numbers = {acc.number for acc in REISE_ACCOUNTS}
    assert numbers == {"7100", "7130", "7150", "7160", "7080", "2910"}
    for year in (2025, 2026):
        for acc in REISE_ACCOUNTS:
            assert saft_codes.is_choosable_grouping(
                year, acc.grouping_category, acc.grouping_code
            ), f"{acc.number} has invalid grouping {acc.grouping_category}/{acc.grouping_code}"


# --- AS full lifecycle: create, edit, approve, book, receipt, payout, PDF, reverse ---


def test_as_reiseregning_full_lifecycle_vat_split_pdf_and_reversal(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS", vat_registered=True)
    cid = company["id"]

    # 1. Check statutory rates endpoint
    rates_res = client.get(f"/api/v1/companies/{cid}/reise/satser", params={"aar": 2026})
    assert rates_res.status_code == 200, rates_res.text
    assert rates_res.json()["km_tax_free"] == "3.50"
    assert rates_res.json()["km_statens"] == "5.30"
    assert rates_res.json()["is_enk"] is False
    assert len(rates_res.json()["diett"]) == 6

    # 2. Create draft reiseregning under Statens reiseregulativ with all 4 item kinds
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Nordmann",
            "title": "Kundebesøk Bergen",
            "purpose": "Prosjektoppstart og befaring",
            "destination": "Bergen",
            "departure_at": "2026-03-10T07:30:00",
            "return_at": "2026-03-11T19:00:00",
            "rate_scheme": "statens_sats",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-03-10",
                    "from_place": "Oslo",
                    "to_place": "Bergen",
                    "vehicle_reg": "ek 12345",
                    "km": "100",
                    "passengers": 1,
                    "trailer": True,
                },
                {
                    "item_kind": "diett",
                    "occurred_on": "2026-03-10",
                    "diett_type": "over_hotell",
                    "quantity": 1,
                    "breakfast_covered": True,
                },
                {
                    "item_kind": "nattillegg",
                    "occurred_on": "2026-03-10",
                    "quantity": 1,
                    "description": "Privat overnatting hos kollega",
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-11",
                    "description": "Togbillett Vy (12 % mva)",
                    "gross_amount": "1120.00",
                    "tax_code": "13",
                    "account_number": "7140",
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-11",
                    "description": "Bompenger og parkering",
                    "gross_amount": "200.00",
                    "tax_code": "0",
                    "account_number": "7140",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim = created.json()
    cid_claim = claim["id"]
    assert claim["status"] == "utkast"
    assert claim["claim_number"] == 1
    assert claim["journal"] == REISE_JOURNAL_ID
    assert claim["items"][0]["vehicle_reg"] == "EK12345"

    # Expected exact amounts:
    # - kjoring: 100 * (5.30 + 1.00 pass + 1.00 trailer) = 730.00 (550.00 tax-free, 180.00 taxable)
    # - diett over_hotell w/ breakfast (-20% -> 80%):
    #   1012 * 0.8 = 809.60 (693 * 0.8 = 554.40 tax-free, 255.20 taxable)
    # - nattillegg: 452.00 (452.00 tax-free, 0.00 taxable)
    # - utlegg 1: 1120.00 (tax-free)
    # - utlegg 2: 200.00 (tax-free)
    # Total: 3311.60; tax-free: 2876.40; taxable: 435.20
    assert Decimal(claim["total_amount"]) == Decimal("3311.60")
    assert Decimal(claim["tax_free_amount"]) == Decimal("2876.40")
    assert Decimal(claim["taxable_amount"]) == Decimal("435.20")

    # 3. Edit draft title
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/reise/{cid_claim}",
        json={"title": "Kundebesøk Bergen (oppdatert)"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "Kundebesøk Bergen (oppdatert)"

    # 4. Approve draft
    approved = write(client, "POST", f"/api/v1/companies/{cid}/reise/{cid_claim}/godkjenn")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "godkjent"
    assert approved.json()["approved_by_name"] is not None

    # Cannot edit approved claim
    edit_after_approve = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/reise/{cid_claim}",
        json={"title": "Skal feile"},
    )
    assert edit_after_approve.status_code == 409
    assert edit_after_approve.json()["code"] == "claim_not_editable"

    # 5. Book approved claim
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{cid_claim}/bokfor",
        json={"posting_date": "2026-03-12"},
    )
    assert booked.status_code == 200, booked.text
    booked_body = booked.json()
    assert booked_body["claim"]["status"] == "bokfort"
    assert len(booked_body["voucher_ids"]) == 1
    booking_voucher_no = booked_body["voucher_nos"][0]

    # Verify exact double-entry voucher lines in /bilag/
    # (including 12 % VAT split on 1120 -> 1000 net + 120 VAT on 2710)
    bilag_res = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "journal": REISE_JOURNAL_ID}
    )
    assert bilag_res.status_code == 200, bilag_res.text
    vouchers = bilag_res.json()["vouchers"]
    assert len(vouchers) == 1
    v = vouchers[0]
    assert v["voucher_no"] == booking_voucher_no
    debits: dict[str, Decimal] = {}
    credits: dict[str, Decimal] = {}
    for line in v["lines"]:
        acc = line["account_number"]
        debits[acc] = debits.get(acc, Decimal("0.00")) + Decimal(line["debit"])
        credits[acc] = credits.get(acc, Decimal("0.00")) + Decimal(line["credit"])
    assert debits["7100"] == Decimal("730.00")
    assert debits["7150"] == Decimal("1261.60")  # 809.60 diett + 452.00 nattillegg
    assert debits["7140"] == Decimal("1200.00")  # 1000.00 net Vy + 200.00 tolls
    assert debits["2710"] == Decimal("120.00")  # 12 % input VAT on 1120.00
    assert credits["2910"] == Decimal("3311.60")
    assert sum(debits.values()) == sum(credits.values())

    # REISE vouchers must not be reversed via cashflow endpoint
    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{v['id']}/reversal",
    )
    assert cf_rev.status_code == 409
    assert cf_rev.json()["code"] == "cannot_reverse_here"

    # 6. Attach receipt PDF to booked claim
    att_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{cid_claim}/vedlegg",
        files={"file": ("togbillett.pdf", MINIMAL_PDF, "application/pdf")},
    )
    assert att_res.status_code == 201, att_res.text
    assert att_res.json()["filename"] == "togbillett.pdf"
    detail_after_att = client.get(f"/api/v1/companies/{cid}/reise/{cid_claim}")
    assert detail_after_att.status_code == 200
    assert len(detail_after_att.json()["attachments"]) == 1
    assert detail_after_att.json()["attachments"][0]["filename"] == "togbillett.pdf"

    # 7. Direct payout on a claim with taxable excess (435.20 kr) MUST be refused so
    # forskuddstrekk, AGA, and A-melding cannot be bypassed outside payroll.
    paid_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{cid_claim}/utbetal",
        json={"paid_on": "2026-03-15", "payment_method": "bank"},
    )
    assert paid_refused.status_code == 409, paid_refused.text
    assert paid_refused.json()["code"] == "claim_not_payable"

    # 8. Download printable PDF
    pdf_res = client.get(f"/api/v1/companies/{cid}/reise/{cid_claim}/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF-1.4")
    assert b"REISEREGNING" in pdf_res.content
    assert b"Kari Nordmann" in pdf_res.content

    # 9. Reversal requires >= 10 chars explanation
    short_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{cid_claim}/reverser",
        json={"explanation": "Feil"},
    )
    assert short_rev.status_code == 422
    assert short_rev.json()["code"] == "invalid_travel_claim"

    # Full reversal reverses the booking voucher cleanly
    reversed_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{cid_claim}/reverser",
        json={"explanation": "Reisen ble registrert med feil kostnadssted og føres på nytt."},
    )
    assert reversed_res.status_code == 200, reversed_res.text
    rev_body = reversed_res.json()
    assert rev_body["claim"]["status"] == "reversert"
    assert len(rev_body["voucher_ids"]) == 1

    # 10. A tax-free claim (skatteetaten_trekkfri, taxable_amount=0) allows direct
    # payout (Dr 2910 / Cr 1920) and atomic dual reversal of both payout and booking.
    tf_created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Nordmann",
            "title": "Trekkfri dagstur",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-03-14",
                    "from_place": "Oslo",
                    "to_place": "Drammen",
                    "km": "50",
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-14",
                    "description": "Parkering",
                    "gross_amount": "125.00",
                    "tax_code": "0",
                    "account_number": "7140",
                },
            ],
        },
    )
    assert tf_created.status_code == 201, tf_created.text
    tf_id = tf_created.json()["id"]
    assert Decimal(tf_created.json()["taxable_amount"]) == Decimal("0.00")
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{tf_id}/godkjenn").status_code == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{tf_id}/bokfor",
            json={"posting_date": "2026-03-14"},
        ).status_code
        == 200
    )
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{tf_id}/utbetal",
        json={"paid_on": "2026-03-15", "payment_method": "bank"},
    )
    assert paid.status_code == 200, paid.text
    paid_claim = paid.json()["claim"]
    assert paid_claim["status"] == "utbetalt"
    assert paid_claim["payout_voucher_no"] is not None

    tf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{tf_id}/reverser",
        json={"explanation": "Reverserer utbetalt trekkfri reise etter korrigering."},
    )
    assert tf_rev.status_code == 200, tf_rev.text
    assert tf_rev.json()["claim"]["status"] == "reversert"
    assert len(tf_rev.json()["voucher_ids"]) == 2  # payout reversal + booking reversal

    # Verify net balance on 2910, 1920, 7100, 7150, 7140, 2710 is 0.00 after reversal
    sb = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"fra": "2026-01-01", "til": "2026-12-31"},
    )
    assert sb.status_code == 200, sb.text
    for row in sb.json()["rows"]:
        assert Decimal(row["closing_balance"]) == Decimal("0.00"), row


def test_non_vat_company_refuses_deductible_vat_on_outlay(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS", vat_registered=False)
    cid = company["id"]

    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Ola Hansen",
            "title": "Flybillett",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-02",
                    "description": "Flybillett SAS",
                    "gross_amount": "1120.00",
                    "tax_code": "13",
                }
            ],
        },
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "tax_code_not_allowed"

    # Code 0 succeeds cleanly
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Ola Hansen",
            "title": "Flybillett",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-02",
                    "description": "Flybillett SAS",
                    "gross_amount": "1120.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert ok.status_code == 201, ok.text


# --- ENK rules: < 6 000 km cap, 7080/2060 booking, no flat-rate diett ------------


def test_enk_kjorebok_enforces_6000_km_cap_and_books_7080_against_2060(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="ENK", vat_registered=True)
    cid = company["id"]

    # 1. ENK flat-rate diett and nattillegg are refused (skatteloven § 6-1)
    bad_items: list[dict[str, Any]] = [
        {
            "item_kind": "diett",
            "occurred_on": "2026-05-01",
            "diett_type": "over_hotell",
            "quantity": 1,
        },
        {"item_kind": "nattillegg", "occurred_on": "2026-05-01", "quantity": 1},
    ]
    for bad_item in bad_items:
        refused = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise",
            json={
                "claim_type": "reiseregning",
                "claimant_name": "Ola Solheim",
                "title": "Diett i ENK",
                "items": [bad_item],
            },
        )
        assert refused.status_code == 422
        assert refused.json()["code"] == "enk_diett_not_allowed"

    # Documented hotel/meal receipt outlay on 7160 IS allowed in ENK
    outlay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Ola Solheim",
            "title": "Kost og losji yrkesreise",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-05-01",
                    "description": "Middag på yrkesreise (kvittering)",
                    "gross_amount": "345.00",
                    "tax_code": "0",
                    "account_number": "7160",
                }
            ],
        },
    )
    assert outlay.status_code == 201, outlay.text

    # 2. ENK kjørebok refuses statens_sats
    statens_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Ola Solheim",
            "title": "Kjørebok feil sats",
            "rate_scheme": "statens_sats",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-05-02",
                    "description": "Kundemøte",
                    "from_place": "Oslo",
                    "to_place": "Moss",
                    "vehicle_reg": "EL54321",
                    "km": "100",
                }
            ],
        },
    )
    assert statens_refused.status_code == 422
    assert statens_refused.json()["code"] == "invalid_travel_claim"

    # 3. Book 5 900 km on vehicle EL54321 (just under 6 000 km cap)
    kb1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Ola Solheim",
            "title": "Kjørebok vår 2026",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-05-15",
                    "description": "Kundebesøk hele Østlandet",
                    "from_place": "Storgata 1, Oslo",
                    "to_place": "Storgata 99, Hamar",
                    "vehicle_reg": "EL 54321",
                    "km": "5900",
                    "trailer": True,
                }
            ],
        },
    )
    assert kb1.status_code == 201, kb1.text
    kb1_id = kb1.json()["id"]
    # 5900 * (3.50 + 1.00 trailer) = 26 550.00
    assert Decimal(kb1.json()["total_amount"]) == Decimal("26550.00")

    book1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb1_id}/bokfor",
        json={"posting_date": "2026-05-31"},
    )
    assert book1.status_code == 200, book1.text

    # Verify Dr 7080 / Cr 2060 (VAT-free)
    bilag = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "journal": REISE_JOURNAL_ID}
    ).json()["vouchers"]
    assert len(bilag) == 1
    lines = {
        line["account_number"]: (Decimal(line["debit"]), Decimal(line["credit"]))
        for line in bilag[0]["lines"]
    }
    assert lines == {
        "7080": (Decimal("26550.00"), Decimal("0.00")),
        "2060": (Decimal("0.00"), Decimal("26550.00")),
    }

    # Payout is refused on ENK kjørebok (already settled against 2060 Privatkonto)
    payout_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb1_id}/utbetal",
        json={"paid_on": "2026-06-01"},
    )
    assert payout_refused.status_code == 409
    assert payout_refused.json()["code"] == "claim_not_payable"

    # Check kjørebok status reports approaching_cap=True and 100.00 km remaining
    status_res = client.get(f"/api/v1/companies/{cid}/reise/kjorebok/status", params={"aar": 2026})
    assert status_res.status_code == 200, status_res.text
    st = status_res.json()
    assert st["is_enk"] is True
    assert Decimal(st["total_booked_km"]) == Decimal("5900")
    v_stat = st["vehicles"][0]
    assert v_stat["vehicle_reg"] == "EL54321"
    assert Decimal(v_stat["remaining_km"]) == Decimal("100.00")
    assert v_stat["approaching_cap"] is True
    assert v_stat["cap_reached"] is False

    # 4. Adding 100 km reaches exactly 6 000 km (>= 6 000 km -> yrkesbil!) -> REFUSED
    kb_over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Ola Solheim",
            "title": "Kjørebok juni 2026",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-06-05",
                    "description": "Befaring",
                    "from_place": "Oslo",
                    "to_place": "Fredrikstad",
                    "vehicle_reg": "EL54321",
                    "km": "100",
                }
            ],
        },
    )
    assert kb_over.status_code == 201, kb_over.text
    kb_over_id = kb_over.json()["id"]

    book_over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb_over_id}/bokfor",
        json={"posting_date": "2026-06-10"},
    )
    assert book_over.status_code == 422
    assert book_over.json()["code"] == "enk_km_cap_exceeded"
    assert "yrkesbil" in book_over.json()["detail"].lower()

    # 5. Adding 99.5 km stays strictly below 6 000 km -> ALLOWED
    kb_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Ola Solheim",
            "title": "Kjørebok siste lovlige tur",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-06-06",
                    "description": "Befaring",
                    "from_place": "Oslo",
                    "to_place": "Moss",
                    "vehicle_reg": "EL54321",
                    "km": "99.5",
                }
            ],
        },
    )
    assert kb_ok.status_code == 201
    book_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb_ok.json()['id']}/bokfor",
        json={"posting_date": "2026-06-10"},
    )
    assert book_ok.status_code == 200, book_ok.text

    # 6. Reversing kb1 restores 5 900 km of headroom so kb_over can now book
    rev1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb1_id}/reverser",
        json={"explanation": "Korrigert etter avstemming mot bompengeloggen."},
    )
    assert rev1.status_code == 200, rev1.text

    book_over_now = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{kb_over_id}/bokfor",
        json={"posting_date": "2026-06-12"},
    )
    assert book_over_now.status_code == 200, book_over_now.text

    # PDF renders KJØREBOK (ENK) cleanly
    kb_pdf = client.get(f"/api/v1/companies/{cid}/reise/{kb_over_id}/pdf")
    assert kb_pdf.status_code == 200
    assert b"KJ" in kb_pdf.content
    assert b"EL54321" in kb_pdf.content


def test_as_cannot_create_enk_kjorebok(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS")
    cid = company["id"]
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Kari",
            "title": "Feil på AS",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-03-01",
                    "description": "Kundemøte",
                    "from_place": "Oslo",
                    "to_place": "Asker",
                    "km": "40",
                }
            ],
        },
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid_travel_claim"


# --- Period locks, closed financial year, SAF-T export, GDPR & agent keys -------


def test_period_lock_blocks_booking_and_reversal(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS")
    cid = company["id"]

    # Lock March 2026
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 3},
    )
    assert locked.status_code == 200, locked.text

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari",
            "title": "Marsreise",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-03-10",
                    "km": "50",
                }
            ],
        },
    )
    claim_id = created.json()["id"]

    # Unapproved AS reiseregning cannot be booked until approved
    unapproved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-03-15"},
    )
    assert unapproved.status_code == 409
    assert unapproved.json()["code"] == "claim_not_bookable"

    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )

    # Booking into locked March fails with 409 period_locked
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-03-15"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "period_locked"

    # Booking into open April succeeds
    opened = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-04-02"},
    )
    assert opened.status_code == 200, opened.text

    # Lock April, then reversing the April booking is blocked by period_locked
    lock_april = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 4},
    )
    assert lock_april.status_code == 200, lock_april.text
    rev_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/reverser",
        json={"explanation": "Forsøker å reversere i låst måned april."},
    )
    assert rev_blocked.status_code == 409
    assert rev_blocked.json()["code"] == "period_locked"


def test_saft_export_with_reise_journal_passes_kontroll(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS", vat_registered=True)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Nordmann",
            "title": "SAF-T testreise",
            "items": [
                {"item_kind": "kjoring", "occurred_on": "2026-02-10", "km": "60"},
                {
                    "item_kind": "diett",
                    "occurred_on": "2026-02-10",
                    "diett_type": "dag_6_12",
                    "quantity": 1,
                },
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-02-10",
                    "description": "Hotell",
                    "gross_amount": "1120.00",
                    "tax_code": "13",
                },
            ],
        },
    )
    claim_id = created.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-02-12"},
    )
    assert book.status_code == 200, book.text
    payout = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/utbetal",
        json={"paid_on": "2026-02-15"},
    )
    assert payout.status_code == 200, payout.text

    for version in ("1.30", "1.40"):
        kontroll = client.get(
            f"/api/v1/companies/{cid}/saft/kontroll", params={"aar": 2026, "versjon": version}
        )
        assert kontroll.status_code == 200, kontroll.text
        assert kontroll.json()["exportable"] is True, kontroll.json()

        xml_res = client.get(
            f"/api/v1/companies/{cid}/saft/fil", params={"aar": 2026, "versjon": version}
        )
        assert xml_res.status_code == 200, xml_res.text
        assert f"<JournalID>{REISE_JOURNAL_ID}</JournalID>".encode() in xml_res.content
        assert b"<AccountID>7100</AccountID>" in xml_res.content
        assert b"<AccountID>7150</AccountID>" in xml_res.content
        assert b"<AccountID>2910</AccountID>" in xml_res.content


def test_agent_key_scopes_and_approval_target_for_reise(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS")
    cid = company["id"]

    # Read-only key can inspect rates and list claims, refused on creating a draft
    read_headers = agent_header(client, cid, scopes=("read",))
    assert (
        client.get(f"/api/v1/companies/{cid}/reise/satser", headers=read_headers).status_code == 200
    )
    assert (
        client.post(
            f"/api/v1/companies/{cid}/reise",
            json={
                "claim_type": "utlegg",
                "claimant_name": "Agent",
                "title": "Avvist",
                "items": [
                    {
                        "item_kind": "utlegg",
                        "occurred_on": "2026-03-01",
                        "description": "Parkering",
                        "gross_amount": "100.00",
                    }
                ],
            },
            headers=read_headers,
        ).status_code
        == 403
    )

    # Write key with approval_scopes=("post",) creates a draft directly, then booking waits
    key_headers = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    draft = client.post(
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Parkering kundemøte",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-05",
                    "description": "P-hus Sentrum",
                    "gross_amount": "240.00",
                }
            ],
        },
        headers=key_headers,
    )
    assert draft.status_code == 201, draft.text
    claim_id = draft.json()["id"]

    # Booking enters /godkjenning/ with a human-readable target from approval_targets._travel_claim
    held = client.post(
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-03-06"},
        headers=key_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]
    approval = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert any("Parkering kundemøte" in line and "240,00 kr" in line for line in approval["target"])


def test_delete_unposted_claim_and_gdpr_has_books_for_draft_claim(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="AS")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Utkast som sjekkes",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-01",
                    "description": "Billett",
                    "gross_amount": "150.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    claim_id = created.json()["id"]

    # Company closure preview sees has_books=True while draft TravelClaim exists
    preview = client.get(f"/api/v1/companies/{cid}/sletting")
    assert preview.status_code == 200, preview.text
    assert preview.json()["outcome"] == "kept"

    # Delete unposted draft
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/reise/{claim_id}")
    assert deleted.status_code == 204, deleted.text

    # After deletion, nothing remains so empty company can be deleted immediately
    preview_after = client.get(f"/api/v1/companies/{cid}/sletting")
    assert preview_after.status_code == 200
    assert preview_after.json()["outcome"] == "deleted"


def test_travel_pdf_uses_claim_year_rate_table_labels_and_km_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify domain/reise/pdf.py resolves diett labels and ENK km rate via rates_for_year."""
    import io
    from dataclasses import replace
    from datetime import UTC, date, datetime

    from pypdf import PdfReader

    from myntos.domain.ledger.models import Company
    from myntos.domain.reise import pdf as reise_pdf
    from myntos.domain.reise import rates as reise_rates
    from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind
    from myntos.domain.reise.service import ClaimItemView, ClaimView

    diett_2027 = dict(reise_rates.RATES_2026.diett)
    diett_2027[DiettType.DAG_6_12] = replace(
        diett_2027[DiettType.DAG_6_12],
        label="Dagsreise 6 til 12 timer (2027-etikett)",
    )
    rates_2027 = replace(
        reise_rates.RATES_2026,
        year=2027,
        provisional=False,
        km_tax_free=Decimal("3.85"),
        diett=diett_2027,
    )
    monkeypatch.setitem(reise_rates.RATES_BY_YEAR, 2027, rates_2027)

    company = Company(name="Reise Test AS", orgnr="910000004")

    # 1) Diett label comes from 2027 rate table, not hardcoded RATES_2026.
    diett_claim = ClaimView(
        id=1,
        company_id=1,
        claim_number=1,
        claim_type=ClaimType.REISEREGNING,
        status=ClaimStatus.GODKJENT,
        journal="REISE",
        employee_id=None,
        payroll_run_id=None,
        claimant_name="Kari Nordmann",
        title="Kundemøte Bergen",
        purpose="Møte",
        departure_at=None,
        return_at=None,
        destination="Bergen",
        rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
        total_amount=Decimal("200.00"),
        tax_free_amount=Decimal("200.00"),
        taxable_amount=Decimal("0.00"),
        transaction_id=None,
        voucher_no=None,
        payout_transaction_id=None,
        payout_voucher_no=None,
        reversal_transaction_id=None,
        reversal_voucher_no=None,
        payout_reversal_transaction_id=None,
        payout_reversal_voucher_no=None,
        approved_by_id=None,
        approved_by_name=None,
        approved_at=None,
        created_by_id=None,
        created_by_name=None,
        created_at=datetime(2027, 2, 10, 12, 0, tzinfo=UTC),
        items=[
            ClaimItemView(
                id=1,
                line_no=1,
                item_kind=ItemKind.DIETT,
                occurred_on=date(2027, 2, 10),
                description="Diett",
                from_place=None,
                to_place=None,
                vehicle_reg=None,
                km=None,
                passengers=0,
                trailer=False,
                off_road=False,
                diett_type=DiettType.DAG_6_12,
                country_code=None,
                quantity=1,
                breakfast_covered=False,
                lunch_covered=False,
                dinner_covered=False,
                gross_amount=Decimal("200.00"),
                currency="NOK",
                foreign_amount=None,
                exchange_rate=None,
                tax_code="0",
                account_number="7140",
                tax_free_amount=Decimal("200.00"),
                taxable_amount=Decimal("0.00"),
            ),
        ],
        attachments=[],
    )
    diett_pdf = reise_pdf.render(company, diett_claim)
    diett_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(diett_pdf)).pages)
    assert "Dagsreise 6 til 12 timer (2027-etikett)" in diett_text

    # 2) ENK kjørebok footer pulls km_tax_free from 2027 rate table (3,85 kr/km).
    kb_claim = replace(
        diett_claim,
        claim_type=ClaimType.KJOREBOK,
        items=[
            ClaimItemView(
                id=2,
                line_no=1,
                item_kind=ItemKind.KJORING,
                occurred_on=date(2027, 2, 11),
                description="Kundebesøk",
                from_place="Oslo",
                to_place="Drammen",
                vehicle_reg="EL12345",
                km=Decimal("40.00"),
                passengers=0,
                trailer=False,
                off_road=False,
                diett_type=None,
                country_code=None,
                quantity=1,
                breakfast_covered=False,
                lunch_covered=False,
                dinner_covered=False,
                gross_amount=Decimal("154.00"),
                currency="NOK",
                foreign_amount=None,
                exchange_rate=None,
                tax_code="0",
                account_number="7080",
                tax_free_amount=Decimal("154.00"),
                taxable_amount=Decimal("0.00"),
            ),
        ],
    )
    kb_pdf = reise_pdf.render(company, kb_claim)
    kb_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(kb_pdf)).pages)
    assert "3,85 kr/km" in kb_text
