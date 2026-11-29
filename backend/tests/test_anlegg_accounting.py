"""Fixed assets accounting depreciation, write-downs, and temporary differences.

End-to-end API tests verifying:
1. Monthly straight-line accounting depreciation (``linear_monthly``): exact
   Decimal monthly rounding with exact final-month exhaustion, residual value
   floor, idempotency against double-booking, reversal via ``build_reversal``
   allowing re-posting, and period-lock enforcement.
2. Asset write-downs (``nedskrivning``, regnskapsloven § 5-3): auto-creation of
   account ``6050``, balanced ``AVSKR`` voucher, mandatory written reason,
   carrying value floor (cannot write below 0.00), tax saldo untouched, impact
   on remaining monthly straight-line depreciation, reversal with written
   reason, and period-lock enforcement.
3. Accounting vs. tax temporary differences (``GET .../anlegg/forskjeller``):
   positive (deferred tax liability basis) and negative (deferred tax asset
   basis) temporary differences, annual accounting vs. tax depreciation,
   write-downs, and 22 % estimated deferred tax.
4. Complete preservation of ``saldo.specification`` and annual tax depreciation
   in ``AVSKR`` alongside monthly and write-down vouchers.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import write
from tests.test_anlegg_api import LAST_YEAR, _asset, _books, _plan, _post

pytestmark = pytest.mark.skipif(
    LAST_YEAR < 2024, reason="Myntos has the depreciation rates from 2024"
)


def _preview_monthly(client: TestClient, cid: int, year: int, month: int) -> dict[str, Any]:
    resp = client.get(
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/forhandsvis",
        params={"year": year, "month": month},
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _post_monthly(
    client: TestClient, cid: int, year: int, month: int, asset_ids: list[int] | None = None
) -> Any:
    payload: dict[str, Any] = {"year": year, "month": month}
    if asset_ids is not None:
        payload["asset_ids"] = asset_ids
    return write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for",
        json=payload,
    )


def _differences(client: TestClient, cid: int, year: int) -> dict[str, Any]:
    resp = client.get(
        f"/api/v1/companies/{cid}/anlegg/forskjeller",
        params={"year": year},
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def test_linear_monthly_exact_rounding_residual_idempotency_and_reversal(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]

    # 10 000.00 cost with 1 000.00 residual over 3 months -> 9 000.00 depreciable -> 3 000.00/mnd.
    # Plus a second asset with uneven division: 10 000.00 / 3 = 3 333.33, 3 333.34, 3 333.33.
    a1 = _asset(
        client,
        cid,
        description="Maskin med restverdi",
        acquired_on=date(LAST_YEAR, 1, 10).isoformat(),
        cost="10000.00",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=3,
        residual_value="1000.00",
    )
    assert a1.status_code == 201, a1.text
    a1_id = a1.json()["id"]

    a2 = _asset(
        client,
        cid,
        description="Maskin med øreavrunding",
        acquired_on=date(LAST_YEAR, 1, 10).isoformat(),
        cost="10000.00",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=3,
        residual_value="0.00",
    )
    assert a2.status_code == 201, a2.text
    a2_id = a2.json()["id"]

    # Preview January: 3000.00 + 3333.33 = 6333.33.
    jan_prev = _preview_monthly(client, cid, LAST_YEAR, 1)
    assert Decimal(jan_prev["total_to_post"]) == Decimal("6333.33")
    assert jan_prev["voucher_date"] == date(LAST_YEAR, 1, 31).isoformat()

    # Post January.
    jan_post = _post_monthly(client, cid, LAST_YEAR, 1)
    assert jan_post.status_code == 201, jan_post.text
    jan_body = jan_post.json()
    assert jan_body["already_posted"] is False
    assert Decimal(jan_body["total"]) == Decimal("6333.33")
    assert len(jan_body["events"]) == 2
    jan_event_id = jan_body["events"][0]["id"]

    # Posting January again is idempotent: returns already_posted=True and same voucher_id.
    jan_repeat = _post_monthly(client, cid, LAST_YEAR, 1)
    assert jan_repeat.status_code == 201, jan_repeat.text
    assert jan_repeat.json()["already_posted"] is True
    assert jan_repeat.json()["voucher_id"] == jan_body["voucher_id"]

    # Reverse January and verify it can be re-posted cleanly.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/{jan_event_id}/reverser",
        json={"reason": "Rettet startdato"},
    )
    assert rev.status_code == 201, rev.text
    assert len(rev.json()["events"]) == 2
    assert all(ev["reversed"] is True for ev in rev.json()["events"])

    # Reversing an already-reversed event fails with 409 already_reversed.
    rev_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/{jan_event_id}/reverser",
        json={"reason": "Igjen"},
    )
    assert rev_again.status_code == 409
    assert rev_again.json()["code"] == "already_reversed"

    # Re-post January, then February, then March.
    totals_by_asset = {a1_id: Decimal("0.00"), a2_id: Decimal("0.00")}
    for m in (1, 2, 3):
        posted = _post_monthly(client, cid, LAST_YEAR, m)
        assert posted.status_code == 201, posted.text
        assert posted.json()["already_posted"] is False
        for ev in posted.json()["events"]:
            totals_by_asset[ev["asset_id"]] += Decimal(ev["amount"])

    assert totals_by_asset[a1_id] == Decimal("9000.00")
    assert totals_by_asset[a2_id] == Decimal("10000.00")

    # April has nothing left to depreciate (a1 sits at residual 1000.00, a2 at 0.00).
    apr_prev = _preview_monthly(client, cid, LAST_YEAR, 4)
    assert apr_prev["items"] == []
    apr_post = _post_monthly(client, cid, LAST_YEAR, 4)
    assert apr_post.status_code == 409
    assert apr_post.json()["code"] == "no_depreciation"

    # Asset with posted accounting events cannot be deleted.
    cant_delete = write(client, "DELETE", f"/api/v1/companies/{cid}/anlegg/{a1_id}")
    assert cant_delete.status_code == 422
    assert cant_delete.json()["code"] == "invalid_fixed_asset"


def test_writedown_auto_creates_6050_leaves_tax_saldo_untouched_and_reverses(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]

    made = _asset(
        client,
        cid,
        description="Produksjonslinje",
        saldogruppe="d",
        account_number="1250",
        acquired_on=date(LAST_YEAR, 1, 15).isoformat(),
        cost="100000.00",
    )
    assert made.status_code == 201, made.text
    asset_id = made.json()["id"]

    # Tax saldo before write-down: 100 000 basis, 20 000 max depreciation, 80 000 closing.
    spec_before = client.get(
        f"/api/v1/companies/{cid}/anlegg/saldo", params={"aar": LAST_YEAR}
    ).json()
    assert Decimal(spec_before["saldi"][0]["closing"]) == Decimal("80000.00")

    # Write-down above carrying value (100 000.01) is refused.
    too_big = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 6, 30).isoformat(),
            "amount": "100000.01",
            "reason": "For høyt",
        },
    )
    assert too_big.status_code == 422
    assert too_big.json()["code"] == "invalid_fixed_asset"

    # Blank reason is refused.
    blank_reason = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 6, 30).isoformat(),
            "amount": "10000.00",
            "reason": "   ",
        },
    )
    assert blank_reason.status_code == 422

    # Valid write-down of 30 000.00 auto-creates account 6050 and posts balanced AVSKR voucher.
    wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 6, 30).isoformat(),
            "amount": "30000.00",
            "reason": "Varig verdifall etter brannskade (regnskapsloven § 5-3)",
        },
    )
    assert wd.status_code == 201, wd.text
    wd_body = wd.json()
    assert wd_body["expense_account_number"] == "6050"
    assert wd_body["asset_account_number"] == "1250"
    assert Decimal(wd_body["amount"]) == Decimal("30000.00")
    wd_id = wd_body["id"]

    # Account 6050 now exists in kontoplan.
    chart = client.get(f"/api/v1/companies/{cid}/kontoplan", params={"aar": LAST_YEAR}).json()
    assert "6050" in {acc["number"] for acc in chart["accounts"]}

    # Tax saldo is 100% untouched by the write-down!
    spec_after = client.get(
        f"/api/v1/companies/{cid}/anlegg/saldo", params={"aar": LAST_YEAR}
    ).json()
    assert spec_after == spec_before

    # Temporary differences report surfaces -30 000.00 (deferred tax asset = -6 600.00 at 22%).
    diff = _differences(client, cid, LAST_YEAR)
    assert Decimal(diff["total_tax_value"]) == Decimal("80000.00")
    assert Decimal(diff["total_accounting_value"]) == Decimal("50000.00")
    assert Decimal(diff["total_temporary_difference"]) == Decimal("-30000.00")
    assert Decimal(diff["total_writedowns_year"]) == Decimal("30000.00")
    assert Decimal(diff["estimated_deferred_tax"]) == Decimal("-6600.00")
    assert len(diff["writedowns"]) == 1

    # Annual tax depreciation in AVSKR posts cleanly alongside the write-down voucher.
    plan = _plan(client, cid, LAST_YEAR)
    assert plan["standing"] is None
    assert plan["postable"] is True
    posted_tax = _post(client, cid, LAST_YEAR)
    assert posted_tax.status_code == 201, posted_tax.text

    # Reversing the write-down restores carrying value and eliminates the temporary difference.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning/{wd_id}/reverser",
        json={"reason": "Verdi gjenopprettet etter reparasjon"},
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["event"]["reversed"] is True

    diff_after_rev = _differences(client, cid, LAST_YEAR)
    assert Decimal(diff_after_rev["total_accounting_value"]) == Decimal("80000.00")
    assert Decimal(diff_after_rev["total_temporary_difference"]) == Decimal("0.00")
    assert Decimal(diff_after_rev["total_writedowns_year"]) == Decimal("0.00")


def test_temporary_differences_positive_and_writedown_reduces_future_monthly_depreciation(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]

    # 120 000 machine in group d (20% tax = 24 000/yr), linear over 120 months (10 yrs = 1 000/mnd).
    made = _asset(
        client,
        cid,
        description="CNC-fres",
        saldogruppe="d",
        account_number="1250",
        acquired_on=date(LAST_YEAR, 1, 1).isoformat(),
        cost="120000.00",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=120,
    )
    assert made.status_code == 201, made.text
    asset_id = made.json()["id"]

    # Post all 12 months of LAST_YEAR -> 12 000.00 accounting dep, carrying = 108 000.00.
    for m in range(1, 13):
        res = _post_monthly(client, cid, LAST_YEAR, m)
        assert res.status_code == 201, res.text

    # Tax saldo: 120 000 - 24 000 = 96 000 -> temporary diff = 108 000 - 96 000 = +12 000.00.
    diff = _differences(client, cid, LAST_YEAR)
    assert Decimal(diff["total_accounting_value"]) == Decimal("108000.00")
    assert Decimal(diff["total_tax_value"]) == Decimal("96000.00")
    assert Decimal(diff["total_temporary_difference"]) == Decimal("12000.00")
    assert Decimal(diff["total_accounting_depreciation_year"]) == Decimal("12000.00")
    assert Decimal(diff["total_tax_depreciation_year"]) == Decimal("24000.00")
    assert Decimal(diff["estimated_deferred_tax"]) == Decimal("2640.00")

    # Write-down of 21 600.00 on Dec 31: carrying = 86 400.00 over 108 months -> 800.00/mnd.
    wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 12, 31).isoformat(),
            "amount": "21600.00",
            "reason": "Teknologisk ukurans",
        },
    )
    assert wd.status_code == 201, wd.text

    next_jan = _preview_monthly(client, cid, LAST_YEAR + 1, 1)
    assert len(next_jan["items"]) == 1
    assert Decimal(next_jan["items"][0]["carrying_value_before"]) == Decimal("86400.00")
    assert next_jan["items"][0]["remaining_months"] == 108
    assert Decimal(next_jan["items"][0]["amount"]) == Decimal("800.00")


def test_period_locks_block_monthly_and_writedown_post_and_reversal(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]

    made = _asset(
        client,
        cid,
        description="Boreutstyr",
        acquired_on=date(LAST_YEAR, 1, 5).isoformat(),
        cost="60000.00",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=60,
    )
    assert made.status_code == 201, made.text
    asset_id = made.json()["id"]

    # Post Jan depreciation and a Jan write-down while period is open.
    jan = _post_monthly(client, cid, LAST_YEAR, 1)
    assert jan.status_code == 201, jan.text
    jan_ev_id = jan.json()["events"][0]["id"]

    wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 1, 20).isoformat(),
            "amount": "5000.00",
            "reason": "Skade",
        },
    )
    assert wd.status_code == 201, wd.text
    wd_id = wd.json()["id"]

    # Lock January and February.
    for m in (1, 2):
        locked = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": LAST_YEAR, "maaned": m, "notat": "Låst"},
        )
        assert locked.status_code == 200, locked.text

    # Posting Feb depreciation is blocked (409 period_locked).
    feb = _post_monthly(client, cid, LAST_YEAR, 2)
    assert feb.status_code == 409
    assert feb.json()["code"] == "period_locked"

    # Posting a Feb write-down is blocked (409 period_locked).
    feb_wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": date(LAST_YEAR, 2, 10).isoformat(),
            "amount": "1000.00",
            "reason": "Mer skade",
        },
    )
    assert feb_wd.status_code == 409
    assert feb_wd.json()["code"] == "period_locked"

    # Reversing Jan monthly depreciation or Jan write-down is also blocked (409 period_locked).
    rev_m = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/{jan_ev_id}/reverser",
        json={"reason": "Prøver"},
    )
    assert rev_m.status_code == 409
    assert rev_m.json()["code"] == "period_locked"

    rev_w = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning/{wd_id}/reverser",
        json={"reason": "Prøver"},
    )
    assert rev_w.status_code == 409
    assert rev_w.json()["code"] == "period_locked"


def test_linear_monthly_validation_refusals(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]

    # linear_monthly without useful_life_months -> 422.
    no_life = _asset(
        client,
        cid,
        description="Mangler levetid",
        accounting_depreciation_method="linear_monthly",
    )
    assert no_life.status_code == 422
    assert no_life.json()["code"] == "invalid_fixed_asset"

    # ikke_avskrivbar + linear_monthly -> 422.
    land = _asset(
        client,
        cid,
        description="Tomt",
        saldogruppe="ikke_avskrivbar",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=120,
    )
    assert land.status_code == 422
    assert land.json()["code"] == "invalid_fixed_asset"

    # residual_value > cost -> 422.
    high_res = _asset(
        client,
        cid,
        description="For høy restverdi",
        cost="50000.00",
        accounting_depreciation_method="linear_monthly",
        useful_life_months=60,
        residual_value="60000.00",
    )
    assert high_res.status_code == 422
    assert high_res.json()["code"] == "invalid_fixed_asset"

    # depreciation_start_date before acquired_on -> 422.
    early_start = _asset(
        client,
        cid,
        description="For tidlig start",
        acquired_on=date(LAST_YEAR, 6, 1).isoformat(),
        accounting_depreciation_method="linear_monthly",
        useful_life_months=60,
        depreciation_start_date=date(LAST_YEAR, 5, 1).isoformat(),
    )
    assert early_start.status_code == 422
    assert early_start.json()["code"] == "invalid_fixed_asset"
