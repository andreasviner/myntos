"""Tests for accruals (periodisering): splitting, posting, reversals, SAF-T and access."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.ledger.chart import ACCRUAL_JOURNAL_ID, PERIODISERING_ACCOUNTS
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.periodisering.errors import InvalidAccrualError
from myntos.domain.periodisering.service import (
    build_installment_plan,
    parse_start_month,
    split_amount,
)
from myntos.saft import codes as saft_codes
from tests.conftest import agent_header, register, write

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    first_financial_year: int = 2026,
    vat_registered: bool = True,
    orgnr: str = ORGNR,
    name: str = "Fjord Drift AS",
    email: str = "eier@fjord.no",
) -> dict[str, Any]:
    session = register(client, email=email, organization_name=f"{name} konto")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": first_financial_year,
            "address_line": "Storgata 10",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


# --- Pure unit tests: exact Decimal øre splitting & month sequences --------------


@pytest.mark.parametrize(
    ("total", "months", "expected_first", "expected_last"),
    [
        (Decimal("12000.00"), 12, Decimal("1000.00"), Decimal("1000.00")),
        (Decimal("1000.00"), 3, Decimal("333.33"), Decimal("333.34")),
        (Decimal("1000.00"), 6, Decimal("166.67"), Decimal("166.65")),
        (Decimal("1000.00"), 12, Decimal("83.33"), Decimal("83.37")),
        # Tiny amount where ROUND_HALF_UP (0.02 * 59 = 1.18) would overflow 1.00:
        # falls back to ROUND_DOWN (0.01 * 59 + 0.41 = 1.00).
        (Decimal("1.00"), 60, Decimal("0.01"), Decimal("0.41")),
        (Decimal("60000.01"), 60, Decimal("1000.00"), Decimal("1000.01")),
        (Decimal("0.02"), 2, Decimal("0.01"), Decimal("0.01")),
    ],
)
def test_split_amount_exact_ore_sum_and_positive_parts(
    total: Decimal,
    months: int,
    expected_first: Decimal,
    expected_last: Decimal,
) -> None:
    parts = split_amount(total, months)
    assert len(parts) == months
    assert parts[0] == expected_first
    assert parts[-1] == expected_last
    assert sum(parts, Decimal("0.00")) == total
    assert all(part >= Decimal("0.01") for part in parts)


def test_split_amount_rejects_invalid_inputs() -> None:
    with pytest.raises(InvalidAmountError):
        split_amount(Decimal("0.00"), 6)
    with pytest.raises(InvalidAmountError):
        split_amount(Decimal("-100.00"), 6)
    with pytest.raises(InvalidAmountError):
        split_amount(Decimal("100.001"), 6)
    with pytest.raises(InvalidAccrualError):
        split_amount(Decimal("100.00"), 1)
    with pytest.raises(InvalidAccrualError):
        split_amount(Decimal("100.00"), 61)
    with pytest.raises(InvalidAccrualError):
        split_amount(Decimal("0.05"), 6)


def test_build_installment_plan_spans_years_on_first_of_month() -> None:
    plan = build_installment_plan(2026, 10, 6, Decimal("6000.00"))
    assert [(p.installment_no, p.period_year, p.period_month, p.posting_date) for p in plan] == [
        (1, 2026, 10, date(2026, 10, 1)),
        (2, 2026, 11, date(2026, 11, 1)),
        (3, 2026, 12, date(2026, 12, 1)),
        (4, 2027, 1, date(2027, 1, 1)),
        (5, 2027, 2, date(2027, 2, 1)),
        (6, 2027, 3, date(2027, 3, 1)),
    ]


def test_parse_start_month_validation() -> None:
    assert parse_start_month("2026-01") == (2026, 1)
    assert parse_start_month("2026-12") == (2026, 12)
    for bad in ("2026-00", "2026-13", "2026-1", "26-01", "2026/01", "1999-01"):
        with pytest.raises(InvalidAccrualError):
            parse_start_month(bad)


def test_periodisering_seed_accounts_match_skatteetaten_groupings() -> None:
    numbers = {acc.number for acc in PERIODISERING_ACCOUNTS}
    assert numbers == {"1700", "2900", "2970"}
    for year in (2025, 2026):
        for acc in PERIODISERING_ACCOUNTS:
            assert saft_codes.is_choosable_grouping(
                year, acc.grouping_category, acc.grouping_code
            ), f"{acc.number} has invalid grouping {acc.grouping_category}/{acc.grouping_code}"


# --- Preview & create ------------------------------------------------------------


def test_preview_returns_exact_plan_without_persisting_anything(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Årsforsikring drift 2026",
            "total_amount": "1000.00",
            "result_account_number": "7500",
            "start_month": "2026-10",
            "months": 6,
            "for_omklassifisering": True,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["postable"] is True
    assert body["balance_account_number"] == "1700"
    assert body["will_create_balance_account"] is True
    assert body["reclassification"] == {
        "posting_date": "2026-10-01",
        "debit_account_number": "1700",
        "debit_account_description": "Forskuddsbetalte kostnader",
        "credit_account_number": "7500",
        "credit_account_description": "Forsikringspremie",
        "amount": "1000.00",
    }
    assert [i["amount"] for i in body["installments"]] == [
        "166.67",
        "166.67",
        "166.67",
        "166.67",
        "166.67",
        "166.65",
    ]
    warning_codes = {w["code"] for w in body["warnings"]}
    assert "oppretter_balansekonto" in warning_codes
    assert "aar_ikke_aapnet" in warning_codes

    # Verify nothing was persisted: no schedules, no account 1700, no 2027 year.
    listed = client.get(f"/api/v1/companies/{cid}/periodisering")
    assert listed.status_code == 200
    assert listed.json()["schedules"] == []

    chart = client.get(f"/api/v1/companies/{cid}/kontoplan", params={"aar": 2026}).json()
    assert "1700" not in {a["number"] for a in chart["accounts"]}


def test_prepaid_cost_full_lifecycle_with_reclassification_and_posting(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Record original insurance expense on 7500 (no VAT, 12 000 kr) so we can link it.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "forsikring",
            "occurred_on": "2026-01-05",
            "gross_amount": "12000.00",
            "description": "Bedriftsforsikring hele 2026",
        },
    )
    assert paid.status_code == 201, paid.text
    source_tx_id = paid.json()["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Bedriftsforsikring 2026",
            "total_amount": "12000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 12,
            "for_omklassifisering": True,
            "source_transaction_id": source_tx_id,
            "note": "Polise nr 4412, dekker jan-des 2026.",
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    assert sched["status"] == "aktiv"
    assert sched["journal"] == ACCRUAL_JOURNAL_ID
    assert sched["balance_account_number"] == "1700"
    assert sched["reclassification_date"] == "2026-01-05"
    assert sched["reclassification_voucher_no"] == "2026-0001"
    assert sched["source_transaction_id"] == source_tx_id
    assert sched["posted_count"] == 0
    assert sched["remaining_count"] == 12
    assert sched["remaining_amount"] == "12000.00"

    # Account 1700 was auto-created in the chart with valid grouping.
    chart = client.get(f"/api/v1/companies/{cid}/kontoplan", params={"aar": 2026}).json()
    acc_1700 = next(a for a in chart["accounts"] if a["number"] == "1700")
    assert acc_1700["grouping_category"] == "balanseverdiForOmloepsmiddel"
    assert acc_1700["grouping_code"] == "1570"

    # Post Q1 installments (up_to_date = 2026-03-31 -> Jan, Feb, Mar).
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
        json={"up_to_date": "2026-03-31"},
    )
    assert posted.status_code == 200, posted.text
    post_body = posted.json()
    assert len(post_body["posted_voucher_ids"]) == 3
    assert post_body["posted_voucher_nos"] == ["2026-0002", "2026-0003", "2026-0004"]
    assert post_body["schedule"]["posted_count"] == 3
    assert post_body["schedule"]["posted_amount"] == "3000.00"
    assert post_body["schedule"]["remaining_count"] == 9
    assert post_body["schedule"]["remaining_amount"] == "9000.00"

    # Nothing more due through 2026-03-31 -> 409 accrual_nothing_to_post.
    nothing = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
        json={"up_to_date": "2026-03-31"},
    )
    assert nothing.status_code == 409
    assert nothing.json()["code"] == "accrual_nothing_to_post"

    # Cashflow register excludes PERIOD vouchers, while /bilag lists them with zero VAT.
    cashflows = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    assert len(cashflows) == 1  # only the original insurance payment

    bilag = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "journal": "PERIOD"}
    ).json()
    assert bilag["total_count"] == 4
    for v in bilag["vouchers"]:
        for line in v["lines"]:
            assert line["tax_code"] is None

    # /regnskap shows net cost of 3000 on 7500 (12000 paid - 12000 deferred + 3000 released)
    # and prepaid asset balance of 9000 on 1700.
    report = client.get(f"/api/v1/companies/{cid}/regnskap").json()
    year_2026 = next(y for y in report["years"] if y["year"] == 2026)
    by_acc: dict[str, dict[str, Any]] = {}
    for line in year_2026["resultat"] + year_2026["balanse"]:
        for row in line["accounts"]:
            by_acc[row["account_number"]] = row
    assert Decimal(by_acc["7500"]["amount"]).copy_abs() == Decimal("3000.00")
    assert Decimal(by_acc["1700"]["amount"]) == Decimal("9000.00")

    # Reversing a PERIOD voucher via /cashflow/{id}/reversal is refused.
    period_tx_id = post_body["posted_voucher_ids"][0]
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{period_tx_id}/reversal",
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "cannot_reverse_here"


def test_deferred_income_without_reclassification_and_explicit_installment_posting(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Create deferred revenue schedule on 2900 (Forskudd fra kunder), no initial reclass.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsfakturert_inntekt",
            "description": "Årsabonnement kunde A",
            "total_amount": "3000.00",
            "result_account_number": "3000",
            "balance_account_number": "2900",
            "start_month": "2026-04",
            "months": 3,
            "for_omklassifisering": False,
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    assert sched["balance_account_number"] == "2900"
    assert sched["reclassification_transaction_id"] is None
    assert sched["status"] == "aktiv"

    # Post installments individually by id.
    inst_ids = [i["id"] for i in sched["installments"]]
    res1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
        json={"installment_ids": [inst_ids[0]]},
    )
    assert res1.status_code == 200, res1.text
    assert res1.json()["schedule"]["posted_count"] == 1
    assert res1.json()["schedule"]["status"] == "aktiv"

    # Verify debit 2900 / credit 3000 on the posted voucher.
    bilag = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "journal": "PERIOD"}
    ).json()
    lines = bilag["vouchers"][0]["lines"]
    assert {(ln["account_number"], ln["debit"], ln["credit"]) for ln in lines} == {
        ("2900", "1000.00", "0.00"),
        ("3000", "0.00", "1000.00"),
    }

    # Post the remaining two -> schedule becomes fullfort.
    res2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
        json={"installment_ids": inst_ids[1:]},
    )
    assert res2.status_code == 200, res2.text
    assert res2.json()["schedule"]["status"] == "fullfort"
    assert res2.json()["schedule"]["posted_count"] == 3
    assert res2.json()["schedule"]["remaining_count"] == 0


def test_party_and_dimensions_flow_through_reclassification_and_releases(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Nordisk Husleie AS"},
    )
    assert party.status_code == 201
    party_id = party.json()["id"]

    dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    )
    assert dim.status_code == 201
    dim_id = next(d["id"] for d in dim.json() if d["code"] == "AVD")

    val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Oslo kontor"},
    )
    assert val.status_code == 201
    val_id = next(d for d in val.json() if d["id"] == dim_id)["values"][0]["id"]

    # Book upfront rent payment allocated to Oslo kontor.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "husleie",
            "occurred_on": "2026-01-02",
            "gross_amount": "6000.00",
            "tax_code": "0",
            "description": "Husleie Q1",
            "party_id": party_id,
            "dimension_value_ids": [val_id],
        },
    )
    assert paid.status_code == 201, paid.text

    # Spread over 3 months with same party and dimension, posting Jan only.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Husleie Q1 2026",
            "total_amount": "6000.00",
            "result_account_number": "6300",
            "start_month": "2026-01",
            "months": 3,
            "for_omklassifisering": True,
            "source_transaction_id": paid.json()["id"],
            "party_id": party_id,
            "dimension_value_ids": [val_id],
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    assert sched["party_name"] == "Nordisk Husleie AS"
    assert sched["dimension_value_ids"] == [val_id]

    post_jan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
        json={"up_to_date": "2026-01-31"},
    )
    assert post_jan.status_code == 200, post_jan.text

    # Result per avdeling for 2026 should show exactly 2000.00 cost on Oslo kontor
    # (6000 paid - 6000 deferred + 2000 Jan release).
    dim_res = client.get(
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/resultat", params={"aar": 2026}
    )
    assert dim_res.status_code == 200, dim_res.text
    oslo_row = next(r for r in dim_res.json()["rows"] if r["value_id"] == val_id)
    assert oslo_row["total"]["costs"] == "2000.00"


def test_cancel_stops_unposted_installments_and_preserves_posted_vouchers(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Programvarelisens",
            "total_amount": "6000.00",
            "result_account_number": "6810",
            "start_month": "2026-01",
            "months": 6,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201
    sched_id = created.json()["id"]

    # Post Jan and Feb.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-02-28"},
    )
    assert posted.status_code == 200

    # Cancel remaining 4 months.
    cancelled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt",
        json={"reason": "Abonnementet ble sagt opp fra mars."},
    )
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "avbrutt"
    assert body["posted_count"] == 2
    assert body["cancelled_count"] == 4
    assert body["remaining_count"] == 0
    assert body["cancel_reason"] == "Abonnementet ble sagt opp fra mars."

    # Posted vouchers are untouched.
    posted_rows = [i for i in body["installments"] if i["status"] == "bokfort"]
    assert len(posted_rows) == 2
    assert all(i["voucher_no"] is not None for i in posted_rows)

    # Cancelling again returns 409.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt",
        json={},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "accrual_not_cancellable"


def test_partial_and_full_reversal_net_ledger_to_zero(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring som ble feilført",
            "total_amount": "4000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 4,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201
    sched = created.json()
    sched_id = sched["id"]

    # Post Jan and Feb.
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-02-28"},
    )

    # Short explanation rejected (< 10 chars).
    short_reason = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={"explanation": "Feil"},
    )
    assert short_reason.status_code == 422

    # Partial reversal of installment 2 only.
    inst2_id = sched["installments"][1]["id"]
    partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={
            "explanation": "Februar ble bokført for tidlig før avtalen startet.",
            "installment_ids": [inst2_id],
        },
    )
    assert partial.status_code == 200, partial.text
    pbody = partial.json()
    assert len(pbody["reversal_voucher_ids"]) == 1
    assert pbody["schedule"]["posted_count"] == 1
    assert pbody["schedule"]["reversed_count"] == 1
    assert pbody["schedule"]["remaining_count"] == 2
    assert pbody["schedule"]["reclassification_reversal_transaction_id"] is None

    # Full reversal of the rest (installment 1 + reclassification + cancels Mar/Apr).
    full = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={"explanation": "Hele forsikringsavtalen ble kansellert av forsikringsselskapet."},
    )
    assert full.status_code == 200, full.text
    fbody = full.json()
    assert len(fbody["reversal_voucher_ids"]) == 2  # installment 1 + reclassification
    assert fbody["schedule"]["status"] == "reversert"
    assert fbody["schedule"]["posted_count"] == 0
    assert fbody["schedule"]["reversed_count"] == 2
    assert fbody["schedule"]["cancelled_count"] == 2
    assert fbody["schedule"]["reclassification_reversal_voucher_no"] is not None

    # Ledger balances on both 1700 and 7500 net to exact 0.00.
    report = client.get(f"/api/v1/companies/{cid}/regnskap").json()
    year_2026 = next(y for y in report["years"] if y["year"] == 2026)
    for line in year_2026["resultat"] + year_2026["balanse"]:
        for row in line["accounts"]:
            assert Decimal(row["amount"]) == Decimal("0.00"), (
                f"{row['account_number']} did not net to zero: {row}"
            )

    # Reversing again returns 409 accrual_nothing_to_reverse.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={"explanation": "Forsøk på å reversere på nytt."},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "accrual_nothing_to_reverse"


def test_closed_financial_year_refuses_create_post_and_reverse(client: TestClient) -> None:
    company = _setup_company(client, first_financial_year=2025)
    cid = company["id"]

    # Create a cross-year schedule starting Dec 2025 -> Feb 2026 (3 months).
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Vinterforsikring 2025-2026",
            "total_amount": "3000.00",
            "result_account_number": "7500",
            "start_month": "2025-12",
            "months": 3,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    sched_id = sched["id"]

    # Close financial year 2025 via årsavslutning.
    close_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": 2025, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert close_res.status_code == 201, close_res.text

    # Creating a new schedule with reclassification in closed 2025 -> 409 closed_financial_year.
    new_in_closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "For sen avsetning",
            "total_amount": "2000.00",
            "result_account_number": "7500",
            "start_month": "2025-11",
            "months": 2,
            "for_omklassifisering": True,
        },
    )
    assert new_in_closed.status_code == 409
    assert new_in_closed.json()["code"] == "closed_financial_year"

    # Trying to post Dec 2025 + Jan 2026 together refuses atomically (Jan 2026 not posted!).
    post_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-01-31"},
    )
    assert post_batch.status_code == 409
    assert post_batch.json()["code"] == "closed_financial_year"

    after_failed = client.get(f"/api/v1/companies/{cid}/periodisering/{sched_id}").json()
    assert after_failed["posted_count"] == 0

    # Posting only Jan 2026 (open year) succeeds!
    jan_id = after_failed["installments"][1]["id"]
    post_jan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"installment_ids": [jan_id]},
    )
    assert post_jan.status_code == 200, post_jan.text
    assert post_jan.json()["schedule"]["posted_count"] == 1

    # Full reversal tries to reverse the 2025 reclassification voucher -> refused atomically!
    rev_closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={"explanation": "Forsøker å reversere i et allerede avsluttet regnskapsår."},
    )
    assert rev_closed.status_code == 409
    assert rev_closed.json()["code"] == "closed_financial_year"
    # Jan 2026 was NOT reversed because the batch failed atomically.
    still_posted = client.get(f"/api/v1/companies/{cid}/periodisering/{sched_id}").json()
    assert still_posted["posted_count"] == 1


def test_account_validation_refuses_wrong_types_and_system_accounts(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Prepaid cost with an income account as result -> 422.
    bad_result = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Feil resultatkonto",
            "total_amount": "1200.00",
            "result_account_number": "3000",
            "start_month": "2026-01",
            "months": 3,
        },
    )
    assert bad_result.status_code == 422

    # Prepaid cost with 1920 (bank) as balance account -> 422.
    bad_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Feil balansekonto",
            "total_amount": "1200.00",
            "result_account_number": "7500",
            "balance_account_number": "1920",
            "start_month": "2026-01",
            "months": 3,
        },
    )
    assert bad_bank.status_code == 422

    # Deferred income with 1700 (asset) as balance account -> 422.
    bad_balance_type = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsfakturert_inntekt",
            "description": "Feil side",
            "total_amount": "1200.00",
            "result_account_number": "3000",
            "balance_account_number": "1700",
            "start_month": "2026-01",
            "months": 3,
        },
    )
    assert bad_balance_type.status_code == 422


def test_saft_export_v130_and_v140_include_period_journal_cleanly(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Årsleie kontor",
            "total_amount": "12000.00",
            "result_account_number": "6300",
            "start_month": "2026-01",
            "months": 12,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201
    sched_id = created.json()["id"]

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-03-31"},
    )
    assert posted.status_code == 200

    for version in ("1.30", "1.40"):
        check = client.get(
            f"/api/v1/companies/{cid}/saft/kontroll",
            params={"aar": 2026, "versjon": version},
        )
        assert check.status_code == 200, check.text
        assert check.json()["exportable"] is True
        assert [f for f in check.json()["findings"] if f["severity"] == "feil"] == []

        exported = client.get(
            f"/api/v1/companies/{cid}/saft/fil",
            params={"aar": 2026, "versjon": version},
        )
        assert exported.status_code == 200, exported.text
        xml = exported.text
        assert "<JournalID>PERIOD</JournalID>" in xml
        assert "<AccountID>1700</AccountID>" in xml


def test_viewer_can_read_and_preview_but_cannot_write(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    sched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring",
            "total_amount": "2400.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 2,
        },
    ).json()

    # Invite a viewer and accept in a separate browser client.
    invited = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "leser@fjord.no", "role": "viewer"},
    )
    assert invited.status_code == 201
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]

    viewer = TestClient(client.app, base_url=str(client.base_url))
    register(viewer, email="leser@fjord.no")
    assert (
        write(viewer, "POST", "/api/v1/auth/invitations/accept", json={"token": token}).status_code
        == 200
    )

    # Reads and preview succeed for viewer.
    assert viewer.get(f"/api/v1/companies/{cid}/periodisering").status_code == 200
    assert viewer.get(f"/api/v1/companies/{cid}/periodisering/{sched['id']}").status_code == 200
    preview_res = write(
        viewer,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Test",
            "total_amount": "1200.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 2,
        },
    )
    assert preview_res.status_code == 200

    # Writes are 403 for viewer.
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/periodisering",
            json={
                "kind": "forskuddsbetalt_kostnad",
                "description": "Test",
                "total_amount": "1200.00",
                "result_account_number": "7500",
                "start_month": "2026-01",
                "months": 2,
            },
        ).status_code
        == 403
    )
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{sched['id']}/bokfor",
            json={},
        ).status_code
        == 403
    )
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{sched['id']}/avbryt",
            json={},
        ).status_code
        == 403
    )
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{sched['id']}/reverser",
            json={"explanation": "Tilgangstest for leser-rolle."},
        ).status_code
        == 403
    )


def test_agent_key_preview_runs_immediately_and_post_waits_for_approval(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Create a schedule as owner first so we can test approval target description on /bokfor.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Husleie kontor",
            "total_amount": "6000.00",
            "result_account_number": "6300",
            "start_month": "2026-01",
            "months": 3,
        },
    )
    assert created.status_code == 201
    sched_id = created.json()["id"]

    header = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))

    # KEY_PREVIEW runs immediately without waiting for approval.
    preview_res = client.post(
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring",
            "total_amount": "2400.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 2,
        },
        headers=header,
    )
    assert preview_res.status_code == 200, preview_res.text

    # POST /bokfor has scope post -> held for approval (202) with Bokmål target description.
    held = client.post(
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-01-31"},
        headers=header,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    detail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert detail["label"] == "bokføre forfalte periodiseringsbilag"
    assert any("Husleie kontor" in target for target in detail["target"])

    # Owner approves -> executes and returns 200 with the posted voucher.
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 200


def test_create_with_bokfor_forfalte_and_cross_year_auto_opens_next_year(
    client: TestClient,
) -> None:
    company = _setup_company(client, first_financial_year=2025)
    cid = company["id"]

    # Schedule spanning Dec 2025 -> Feb 2026 with bokfor_forfalte=True posts all 3 immediately
    # (since today in the test environment is in 2026) and opens 2026 automatically.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsfakturert_inntekt",
            "description": "Vinterabonnement 2025-2026",
            "total_amount": "3000.00",
            "result_account_number": "3000",
            "start_month": "2025-12",
            "months": 3,
            "for_omklassifisering": True,
            "bokfor_forfalte": True,
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    assert sched["balance_account_number"] == "2970"
    assert sched["status"] == "fullfort"
    assert sched["posted_count"] == 3
    assert sched["posted_amount"] == "3000.00"
    assert [i["voucher_no"] for i in sched["installments"]] == [
        "2025-0002",
        "2026-0001",
        "2026-0002",
    ]
