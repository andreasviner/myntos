"""End-to-end and domain tests for Cash Flow Forecast (likviditetsprognose, Tier 3 #45).

Covers:
- Empty company baseline, horizon validation, and weekly/monthly bucket continuity.
- Opening cash balance across 1920, 1900, custom 19xx asset cash accounts, and
  explicitly marked ``is_bank_account`` accounts (e.g. 2390 driftskreditt),
  strictly up to ``as_of`` with exact Decimal precision.
- Open customer invoices (1500): full, partial, paid (excluded), overdue
  (reported separately without distorting opening balance), and foreign-currency
  (EUR) invoices using locked NOK outstanding balances.
- Open supplier invoices and supplier credit notes (2400): outflows, inflows,
  partial payments, reversals (excluded), and overdue payables.
- Active recurring invoice templates (faste fakturaer): projected inflows on
  ``next_issue_date + payment_terms_days``, end-date cut-off, and toggle flag.
- MVA settlements: unsettled 2700/2710 placed on statutory holiday-adjusted
  deadlines, refunds (positive inflows), settled 2740 without double-counting,
  paid 2740 disappearing, unregistered companies, and toggle flag.
- Payroll obligations: active employees projected onto ``default_payday_day``
  (including month-end clamping), 2026 next-Norwegian-business-day
  forskuddstrekk (skipping weekends and Easter holidays), bimonthly holiday-
  adjusted AGA, already-posted runs and unpaid 2930/2600/2770 without double-
  counting, and toggle flag.
- Negative-balance detection, exact lowest balance and date, Bokmal warnings,
  and Norwegian Excel CSV export (UTF-8 BOM, semicolon delimiter, comma
  decimals, formula-injection guard).
- Permissions (revisor, viewer, read-scoped agent key) and sibling-company
  isolation within the same organization.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.core.i18n import _current_lang
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.db.session import get_session
from myntos.domain.ledger.models import Company
from myntos.domain.likviditet import service as likviditet_service
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.server_errors import recorder
from myntos.integrations import norgesbank
from tests.conftest import PASSWORD, agent_header, join_company, register, write
from tests.test_cashflow_api import record
from tests.test_faktura_api import create_draft, issue, make_company, signed_in_company
from tests.test_lonn import TENOR_FNR_1

ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_ORGNR = "915933149"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
    orgnr: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"party_type": party_type, "name": name}
    if orgnr is not None:
        payload["orgnr"] = orgnr
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _post_manual(
    client: TestClient,
    company_id: int,
    *,
    occurred_on: date,
    description: str,
    lines: list[dict[str, Any]],
    explanation: str = "Testbilag for likviditetsprognose",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": occurred_on.isoformat(),
            "description": description,
            "explanation": explanation,
            "lines": lines,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _get_forecast(
    client: TestClient,
    company_id: int,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    resp = client.get(
        f"/api/v1/companies/{company_id}/likviditet",
        params=params,
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _assert_timeline_invariants(forecast: dict[str, Any]) -> None:
    """Every weekly and monthly bucket must chain opening->closing cleanly."""
    opening = Decimal(forecast["opening_balance"])
    ending = Decimal(forecast["ending_balance"])
    as_of = date.fromisoformat(forecast["as_of"])
    horizon_end = date.fromisoformat(forecast["horizon_end"])

    for key in ("weekly_points", "monthly_points"):
        points = forecast[key]
        assert len(points) >= 1
        assert date.fromisoformat(points[0]["start_date"]) == as_of
        assert date.fromisoformat(points[-1]["end_date"]) == horizon_end
        running = opening
        for idx, pt in enumerate(points):
            assert Decimal(pt["opening_balance"]) == running
            inflows = Decimal(pt["inflows"])
            outflows = Decimal(pt["outflows"])
            net = Decimal(pt["net_change"])
            closing = Decimal(pt["closing_balance"])
            assert inflows >= Decimal("0.00")
            assert outflows >= Decimal("0.00")
            assert net == inflows - outflows
            assert closing == running + net
            if idx > 0:
                prev_end = date.fromisoformat(points[idx - 1]["end_date"])
                assert date.fromisoformat(pt["start_date"]) == prev_end + timedelta(days=1)
            running = closing
        assert running == ending


# --- 1. Empty company, horizon validation, and timeline continuity -------------------


def test_empty_company_forecast_and_horizon_validation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = date(2026, 3, 10)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)
    company = signed_in_company(client, email="tom@example.no")
    cid = int(company["id"])

    data = _get_forecast(client, cid)
    assert data["company_id"] == cid
    assert data["as_of"] == "2026-03-10"
    assert data["horizon_days"] == 90
    assert data["horizon_end"] == "2026-06-08"
    assert Decimal(data["opening_balance"]) == Decimal("0.00")
    assert Decimal(data["ending_balance"]) == Decimal("0.00")
    assert Decimal(data["lowest_balance"]) == Decimal("0.00")
    assert data["lowest_balance_date"] == "2026-03-10"
    assert data["goes_negative"] is False
    assert Decimal(data["total_inflows"]) == Decimal("0.00")
    assert Decimal(data["total_outflows"]) == Decimal("0.00")
    assert Decimal(data["net_change"]) == Decimal("0.00")
    assert Decimal(data["overdue_receivables_total"]) == Decimal("0.00")
    assert Decimal(data["overdue_payables_total"]) == Decimal("0.00")
    assert data["events"] == []
    assert data["overdue_items"] == []
    assert data["warnings"] == []
    _assert_timeline_invariants(data)

    # Valid horizon values 30, 60, 90, 180 all succeed.
    for days in (30, 60, 90, 180):
        res = _get_forecast(client, cid, params={"dager": days})
        assert res["horizon_days"] == days
        assert res["horizon_end"] == (as_of + timedelta(days=days)).isoformat()
        _assert_timeline_invariants(res)

    # Out-of-bounds horizon values are rejected with 422.
    assert client.get(f"/api/v1/companies/{cid}/likviditet", params={"dager": 6}).status_code == 422
    assert (
        client.get(f"/api/v1/companies/{cid}/likviditet", params={"dager": 366}).status_code == 422
    )


# --- 2. Opening cash balance across 1920, 1900, custom 19xx, and bank accounts -------


def test_opening_cash_balance_sums_cash_and_bank_accounts_up_to_as_of(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = date(2026, 4, 15)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)
    session = register(client, email="bank@example.no")
    company = make_company(
        client, session["memberships"][0]["organization_id"], first_financial_year=2026
    )
    cid = int(company["id"])

    # Create a custom 1925 savings account (asset 19xx) and mark 2390 driftskreditt as bank.
    add_1925 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1925", "description": "Sparekonto bedrift"},
        params={"aar": 2026},
    )
    assert add_1925.status_code == 201, add_1925.text

    add_2390 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "2390", "description": "Driftskreditt bank"},
        params={"aar": 2026},
    )
    assert add_2390.status_code == 201, add_2390.text
    acc_2390_id = next(row["id"] for row in add_2390.json()["accounts"] if row["number"] == "2390")

    mark_2390 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{acc_2390_id}",
        json={"is_bank_account": True},
        params={"aar": 2026},
    )
    assert mark_2390.status_code == 200, mark_2390.text

    # 1920: +20 000.00 on 2026-03-01 (equity deposit, no VAT).
    r_bank = record(
        client,
        cid,
        type_code="egenkapitalinnskudd",
        gross_amount="20000.00",
        description="Innskudd bank",
        occurred_on="2026-03-01",
        payment_method="bank",
    )
    assert r_bank.status_code == 201, r_bank.text

    # 1900: +1 500.50 cash deposit on 2026-03-05.
    r_cash = record(
        client,
        cid,
        type_code="egenkapitalinnskudd",
        gross_amount="1500.50",
        description="Kontantkasse",
        occurred_on="2026-03-05",
        payment_method="kontant",
    )
    assert r_cash.status_code == 201, r_cash.text

    # Move 5 000.00 from 1920 to 1925 (net neutral across 1920+1925) and draw 3 000.00 on 2390
    # to pay a cost (so 2390 has credit balance -3 000.00).
    _post_manual(
        client,
        cid,
        occurred_on=date(2026, 3, 20),
        description="Overføring sparekonto",
        lines=[
            {"account_number": "1925", "debit": "5000.00"},
            {"account_number": "1920", "credit": "5000.00"},
        ],
    )
    _post_manual(
        client,
        cid,
        occurred_on=date(2026, 4, 1),
        description="Trekk på driftskreditt",
        lines=[
            {"account_number": "6800", "debit": "3000.00"},
            {"account_number": "2390", "credit": "3000.00"},
        ],
    )
    # Post a future-dated entry (2026-04-20 > as_of): MUST NOT be counted in opening_balance!
    _post_manual(
        client,
        cid,
        occurred_on=date(2026, 4, 20),
        description="Fremtidig innskudd",
        lines=[
            {"account_number": "1920", "debit": "9999.00"},
            {"account_number": "2050", "credit": "9999.00"},
        ],
    )

    data = _get_forecast(client, cid, params={"inkluder_mva": False})
    # Expected: 1920 (15 000.00) + 1900 (1 500.50) + 1925 (5 000.00) + 2390 (-3 000.00) = 18 500.50
    assert Decimal(data["opening_balance"]) == Decimal("18500.50")
    by_acc = {row["account_number"]: Decimal(row["balance"]) for row in data["cash_accounts"]}
    assert by_acc["1900"] == Decimal("1500.50")
    assert by_acc["1920"] == Decimal("15000.00")
    assert by_acc["1925"] == Decimal("5000.00")
    assert by_acc["2390"] == Decimal("-3000.00")


# --- 3. Open customer invoices (1500), partial payments, overdue, and FX -------------


def test_open_customer_invoices_partial_paid_overdue_and_fx(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = likviditet_service.today_in_norway()
    session = register(client, email="kunde@example.no")
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=(today - timedelta(days=20)).year,
    )
    cid = int(company["id"])

    # 3a. Open future NOK invoice (18 750.00), partially paid 8 750.00 -> 10 000.00 left.
    due_future = today + timedelta(days=14)
    d1 = create_draft(
        client,
        cid,
        buyer_name="Aktiv Kunde AS",
        delivery_date=today.isoformat(),
        due_date=due_future.isoformat(),
    )
    inv1 = issue(client, cid, d1["id"]).json()
    pay1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/innbetalinger",
        json={"paid_on": today.isoformat(), "amount": "8750.00", "payment_method": "bank"},
    )
    assert pay1.status_code == 201, pay1.text

    # 3b. Fully paid NOK invoice -> must NOT appear in forecast events.
    d2 = create_draft(
        client,
        cid,
        buyer_name="Betalt Kunde AS",
        delivery_date=today.isoformat(),
        due_date=(today + timedelta(days=10)).isoformat(),
        lines=[
            {
                "description": "Engangsoppdrag",
                "quantity": "1",
                "unit_price": "2000.00",
                "tax_code": "3",
            }
        ],
    )
    inv2 = issue(client, cid, d2["id"]).json()
    pay2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv2['id']}/innbetalinger",
        json={"paid_on": today.isoformat(), "amount": "2500.00", "payment_method": "bank"},
    )
    assert pay2.status_code == 201, pay2.text

    # 3c. Overdue NOK invoice (due 5 days ago): must land in overdue_items, NOT events.
    overdue_due = today - timedelta(days=5)
    d3 = create_draft(
        client,
        cid,
        buyer_name="Forfalt Kunde AS",
        delivery_date=(today - timedelta(days=20)).isoformat(),
        due_date=overdue_due.isoformat(),
        lines=[
            {
                "description": "Konsulenttimer",
                "quantity": "10",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    inv3 = issue(client, cid, d3["id"]).json()

    # 3d. Foreign-currency EUR invoice: EUR 1 000.00 + 25% = EUR 1 250.00 @ 11.5000 = NOK 14 375.00.
    # Partially paid EUR 250.00 (= NOK 2 875.00) -> remaining locked NOK receivable = 11 500.00.
    async def fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        assert currency_code == "EUR"
        return norgesbank.Rate("EUR", on, Decimal("11.5000"))

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)
    fx_due = today + timedelta(days=21)
    d_fx = create_draft(
        client,
        cid,
        buyer_name="Berlin GmbH",
        buyer_orgnr=None,
        buyer_country="DE",
        currency_code="EUR",
        delivery_date=today.isoformat(),
        due_date=fx_due.isoformat(),
        lines=[
            {
                "description": "Export consulting",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    inv_fx = issue(client, cid, d_fx["id"]).json()
    assert Decimal(inv_fx["gross_total_nok"]) == Decimal("14375.00")
    pay_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_fx['id']}/innbetalinger",
        json={
            "paid_on": today.isoformat(),
            "amount": "2875.00",
            "paid_nok": "2875.00",
            "settled_foreign_amount": "250.00",
            "payment_method": "bank",
        },
    )
    assert pay_fx.status_code == 201, pay_fx.text

    # Query forecast excluding MVA so only customer invoices & cash balance are asserted here.
    data = _get_forecast(client, cid, params={"dager": 60, "inkluder_mva": False})

    # Opening balance = 8 750.00 + 2 500.00 + 2 875.00 = 14 125.00
    assert Decimal(data["opening_balance"]) == Decimal("14125.00")

    cust_events = [ev for ev in data["events"] if ev["category"] == "kundefordring"]
    assert len(cust_events) == 2

    by_id = {ev["source_id"]: ev for ev in cust_events}
    assert set(by_id) == {inv1["id"], inv_fx["id"]}

    ev1 = by_id[inv1["id"]]
    assert ev1["event_date"] == due_future.isoformat()
    assert Decimal(ev1["amount"]) == Decimal("10000.00")
    assert ev1["is_projected"] is False
    assert ev1["is_overdue"] is False
    assert ev1["source_route"] == "/faktura/"
    assert ev1["currency_note"] is None

    ev_fx = by_id[inv_fx["id"]]
    assert ev_fx["event_date"] == fx_due.isoformat()
    assert Decimal(ev_fx["amount"]) == Decimal("11500.00")
    assert ev_fx["currency_note"] is not None
    assert "EUR" in ev_fx["currency_note"]
    assert "1 000,00" in ev_fx["currency_note"]
    assert "11,5" in ev_fx["currency_note"]

    # Overdue invoice (12 500.00) is separate and triggers the >= 10 000 kr warning.
    assert len(data["overdue_items"]) == 1
    ov = data["overdue_items"][0]
    assert ov["source_id"] == inv3["id"]
    assert ov["is_overdue"] is True
    assert Decimal(ov["amount"]) == Decimal("12500.00")
    assert Decimal(data["overdue_receivables_total"]) == Decimal("12500.00")
    assert any("forfalte kundefordringer" in w for w in data["warnings"])

    assert Decimal(data["total_inflows"]) == Decimal("21500.00")
    assert Decimal(data["ending_balance"]) == Decimal("35625.00")
    _assert_timeline_invariants(data)


# --- 4. Open supplier invoices, credit notes, partial payment, reversal, overdue -----


def test_open_supplier_invoices_credit_notes_partial_reversal_and_overdue(
    client: TestClient,
) -> None:
    today = likviditet_service.today_in_norway()
    session = register(client, email="lev@example.no")
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=(today - timedelta(days=20)).year,
    )
    cid = int(company["id"])
    supplier = _create_party(
        client, cid, party_type="leverandor", name="Kontorland AS", orgnr=SUPPLIER_ORGNR
    )

    # Seed opening cash 50 000.00
    r_seed = record(
        client,
        cid,
        type_code="egenkapitalinnskudd",
        gross_amount="50000.00",
        description="Startkapital",
        occurred_on=today.isoformat(),
    )
    assert r_seed.status_code == 201, r_seed.text

    # 4a. Unpaid supplier invoice due in 15 days: 10 000.00, paid 4 000.00 -> -6 000.00 left.
    due_inv = today + timedelta(days=15)
    inv_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LF-1001",
            "invoice_date": today.isoformat(),
            "due_date": due_inv.isoformat(),
            "type_code": "kontorrekvisita",
            "gross_amount": "10000.00",
            "tax_code": "0",
        },
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv_id = int(inv_resp.json()["id"])

    part_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "4000.00", "payment_method": "bank"},
    )
    assert part_pay.status_code == 201, part_pay.text

    # 4b. Open supplier credit note due in 20 days -> positive inflow +1 500.00!
    due_cn = today + timedelta(days=20)
    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LK-2001",
            "invoice_date": today.isoformat(),
            "due_date": due_cn.isoformat(),
            "is_credit_note": True,
            "type_code": "kontorrekvisita",
            "gross_amount": "1500.00",
            "tax_code": "0",
        },
    )
    assert cn_resp.status_code == 201, cn_resp.text
    cn_id = int(cn_resp.json()["id"])

    # 4c. Reversed supplier invoice -> must NOT appear!
    rev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LF-REV",
            "invoice_date": today.isoformat(),
            "due_date": (today + timedelta(days=10)).isoformat(),
            "type_code": "kontorrekvisita",
            "gross_amount": "7777.00",
            "tax_code": "0",
        },
    )
    assert rev_resp.status_code == 201, rev_resp.text
    rev_id = int(rev_resp.json()["id"])
    do_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{rev_id}/reversering",
    )
    assert do_rev.status_code == 201, do_rev.text

    # 4d. Overdue supplier invoice (due 4 days ago): 3 200.00 -> overdue_payables_total.
    ov_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LF-OLD",
            "invoice_date": (today - timedelta(days=18)).isoformat(),
            "due_date": (today - timedelta(days=4)).isoformat(),
            "type_code": "kontorrekvisita",
            "gross_amount": "3200.00",
            "tax_code": "0",
        },
    )
    assert ov_resp.status_code == 201, ov_resp.text
    ov_id = int(ov_resp.json()["id"])

    data = _get_forecast(client, cid, params={"dager": 60, "inkluder_mva": False})
    assert Decimal(data["opening_balance"]) == Decimal("46000.00")

    sup_events = [ev for ev in data["events"] if ev["category"] == "leverandorgjeld"]
    assert {ev["source_id"] for ev in sup_events} == {inv_id, cn_id}
    by_id = {ev["source_id"]: ev for ev in sup_events}
    assert Decimal(by_id[inv_id]["amount"]) == Decimal("-6000.00")
    assert by_id[inv_id]["event_date"] == due_inv.isoformat()
    assert Decimal(by_id[cn_id]["amount"]) == Decimal("1500.00")
    assert by_id[cn_id]["event_date"] == due_cn.isoformat()

    assert len(data["overdue_items"]) == 1
    assert data["overdue_items"][0]["source_id"] == ov_id
    assert Decimal(data["overdue_items"][0]["amount"]) == Decimal("-3200.00")
    assert Decimal(data["overdue_payables_total"]) == Decimal("3200.00")
    assert Decimal(data["overdue_receivables_total"]) == Decimal("0.00")
    assert any("forfalte utbetalinger" in w for w in data["warnings"])
    assert Decimal(data["ending_balance"]) == Decimal("41500.00")

    # 4e. Overdue supplier credit note (positive LEVERANDORGJELD event) must NOT
    # be misclassified as overdue customer receivables ("forfalte kundefordringer").
    ov_cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LK-OLD",
            "invoice_date": (today - timedelta(days=10)).isoformat(),
            "due_date": (today - timedelta(days=3)).isoformat(),
            "is_credit_note": True,
            "type_code": "kontorrekvisita",
            "gross_amount": "1800.00",
            "tax_code": "0",
        },
    )
    assert ov_cn_resp.status_code == 201, ov_cn_resp.text
    ov_cn_id = int(ov_cn_resp.json()["id"])

    after_cn = _get_forecast(client, cid, params={"dager": 60, "inkluder_mva": False})
    assert Decimal(after_cn["overdue_receivables_total"]) == Decimal("0.00")
    assert Decimal(after_cn["overdue_payables_total"]) == Decimal("3200.00")
    assert not any("kundefordringer" in w for w in after_cn["warnings"])
    assert any(
        ev["source_id"] == ov_cn_id
        and ev["category"] == "leverandorgjeld"
        and Decimal(ev["amount"]) == Decimal("1800.00")
        for ev in after_cn["overdue_items"]
    )


# --- 5. Recurring invoice templates (fast_faktura) -----------------------------------


def test_recurring_invoice_templates_projected_and_toggleable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = date(2026, 3, 1)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)
    company = signed_in_company(client, email="fast@example.no")
    cid = int(company["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
            json={"email": "faktura@fast.no", "recurring_default_channel": "auto"},
        ).status_code
        == 200
    )
    customer = _create_party(client, cid, party_type="kunde", name="Abonnent AS", orgnr="915933149")

    # Monthly template: next_issue_date=2026-03-05, end_date=2026-04-30, 14 days terms.
    # Issue dates: 2026-03-05 -> due 2026-03-19; 2026-04-05 -> due 2026-04-19 (stops before May).
    # Amount: 4 000.00 + 25% VAT = 5 000.00 NOK.
    tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Driftspakke",
            "interval": "maanedlig",
            "next_issue_date": "2026-03-05",
            "end_date": "2026-04-30",
            "payment_terms_days": 14,
            "lines": [
                {
                    "description": "Månedlig drift",
                    "quantity": "1",
                    "unit_code": "MON",
                    "unit_price": "4000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert tpl.status_code == 201, tpl.text

    # Quarterly template: next_issue_date=2026-04-01, default 14 days -> due 2026-04-15.
    # Amount: 10 000.00 + 0% (code 5) = 10 000.00 NOK.
    tpl_q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Kvartalsavgift",
            "interval": "kvartalsvis",
            "next_issue_date": "2026-04-01",
            "lines": [
                {
                    "description": "Lisens",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "10000.00",
                    "tax_code": "5",
                }
            ],
        },
    )
    assert tpl_q.status_code == 201, tpl_q.text

    data = _get_forecast(client, cid, params={"dager": 90, "inkluder_mva": False})
    rec = [ev for ev in data["events"] if ev["category"] == "fast_faktura"]
    assert len(rec) == 3
    assert [(ev["event_date"], Decimal(ev["amount"]), ev["is_projected"]) for ev in rec] == [
        ("2026-03-19", Decimal("5000.00"), True),
        ("2026-04-15", Decimal("10000.00"), True),
        ("2026-04-19", Decimal("5000.00"), True),
    ]
    assert Decimal(data["total_inflows"]) == Decimal("20000.00")

    # Turning off inkluder_faste excludes all recurring projections.
    without_rec = _get_forecast(
        client, cid, params={"dager": 90, "inkluder_faste": False, "inkluder_mva": False}
    )
    assert without_rec["include_recurring"] is False
    assert without_rec["events"] == []
    assert Decimal(without_rec["total_inflows"]) == Decimal("0.00")


# --- 6. MVA settlements: open periods, refunds, 2740 without double-counting ---------


def test_mva_unsettled_open_periods_refund_and_2740_no_double_counting(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = date(2026, 3, 20)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)
    session = register(client, email="mva@example.no")
    company = make_company(
        client, session["memberships"][0]["organization_id"], first_financial_year=2026
    )
    cid = int(company["id"])

    # Termin 1 (jan-feb 2026): sale 12 500.00 incl. 25% VAT -> 2 500.00 output VAT on 2700.
    # Statutory deadline for termin 1 2026 is Friday 2026-04-10.
    r_sale = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        description="Salg februar",
        occurred_on="2026-02-15",
    )
    assert r_sale.status_code == 201, r_sale.text

    # Termin 2 (mar-apr 2026): purchase 5 000.00 incl. 25% VAT -> 1 000.00 input VAT on 2710.
    # Net VAT for termin 2 is -1 000.00 (refund -> positive cash inflow +1 000.00 on 2026-06-10).
    r_buy = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="5000.00",
        description="Innkjøp mars",
        occurred_on="2026-03-10",
    )
    assert r_buy.status_code == 201, r_buy.text

    data = _get_forecast(client, cid, params={"dager": 90})
    mva_events = [ev for ev in data["events"] if ev["category"] == "mva"]
    assert len(mva_events) == 2
    assert [(ev["event_date"], Decimal(ev["amount"]), ev["is_projected"]) for ev in mva_events] == [
        ("2026-04-10", Decimal("-2500.00"), True),
        ("2026-06-10", Decimal("1000.00"), True),
    ]
    assert "MVA til gode" in mva_events[1]["description"]

    # Settle termin 1 onto 2740 via the real MVA settlement voucher: 2700 clears to 0 and 2740
    # holds 2 500.00. Forecast emits ONE event (from 2740, is_projected=False), zero double-count!
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _settle_term_1() -> None:
        sessions = override()
        session = await sessions.__anext__()
        comp_row = await session.get(Company, cid)
        assert comp_row is not None
        await mva_service.post_settlement(
            session,
            company=comp_row,
            termin=Termin(year=2026, period_type=PeriodType.TO_MAANEDER, index=1),
            created_by_user_id=None,
        )
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(_settle_term_1)

    settled_data = _get_forecast(client, cid, params={"dager": 90})
    settled_mva = [ev for ev in settled_data["events"] if ev["category"] == "mva"]
    assert len(settled_mva) == 2
    assert [
        (ev["event_date"], Decimal(ev["amount"]), ev["is_projected"], ev["reference"])
        for ev in settled_mva
    ] == [
        ("2026-04-10", Decimal("-2500.00"), False, "Konto 2740"),
        ("2026-06-10", Decimal("1000.00"), True, "2. termin 2026 (mars-april)"),
    ]

    # Pay 2740 from bank 1920 -> 2740 balance returns to 0 and disappears from forecast.
    r_pay_mva = record(
        client,
        cid,
        type_code="mva_oppgjor",
        gross_amount="2500.00",
        description="Betalt MVA 1. termin 2026",
        occurred_on="2026-03-18",
    )
    assert r_pay_mva.status_code == 201, r_pay_mva.text
    paid_data = _get_forecast(client, cid, params={"dager": 90})
    paid_mva = [ev for ev in paid_data["events"] if ev["category"] == "mva"]
    assert len(paid_mva) == 1
    assert paid_mva[0]["event_date"] == "2026-06-10"
    assert Decimal(paid_mva[0]["amount"]) == Decimal("1000.00")

    # Toggle inkluder_mva=false suppresses all MVA events.
    no_mva = _get_forecast(client, cid, params={"dager": 90, "inkluder_mva": False})
    assert no_mva["include_mva"] is False
    assert [ev for ev in no_mva["events"] if ev["category"] == "mva"] == []

    # Non-VAT-registered company never emits MVA events.
    session = register(client, "umva@example.no")
    org_id = session["memberships"][0]["organization_id"]
    non_vat = make_company(client, org_id, orgnr=ORG_B, name="Uten MVA AS", vat_registered=False)
    non_vat_data = _get_forecast(client, int(non_vat["id"]), params={"dager": 90})
    assert [ev for ev in non_vat_data["events"] if ev["category"] == "mva"] == []


# --- 7. Payroll obligations: 2026 forskuddstrekk, bimonthly AGA, no double-count -----


def test_payroll_projection_2026_deadlines_and_no_double_counting(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    as_of = date(2026, 2, 10)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)

    session = register(client, "lonn@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr=ORG_A, name="Lønn Prognose AS", first_financial_year=2026
    )
    cid = int(company["id"])

    # Configure zone 1 (14.1%), OTP 2.0%, payday day 31 (clamps to 28 in Feb 2026!).
    s_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 31,
        },
    )
    assert s_resp.status_code == 200, s_resp.text

    emp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Utvikler", "fnr": TENOR_FNR_1, "employee_number": "101"},
    )
    assert emp_resp.status_code == 201, emp_resp.text
    emp_id = int(emp_resp.json()["id"])

    tc_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    assert tc_resp.status_code == 200, tc_resp.text

    af_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": "2026-01-01",
            "monthly_salary": "50000.00",
            "occupation_code": "2512101",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
        },
    )
    assert af_resp.status_code == 201, af_resp.text

    # Horizon 95 days from 2026-02-10 -> 2026-05-16 (covers Feb/Mar/Apr paydays + Mar & May AGA).
    # Expected per month: gross=50 000, forskuddstrekk=15 000, net=35 000,
    # AGA basis = 50 000 + 1 000 (2% OTP) = 51 000 -> AGA = 7 191.00.
    data = _get_forecast(client, cid, params={"dager": 95, "inkluder_mva": False})
    pay_events = [
        (ev["event_date"], ev["category"], Decimal(ev["amount"]), ev["is_projected"])
        for ev in data["events"]
    ]

    # Feb payday clamps day 31 -> 2026-02-28 (Sat), shifted to prior bank day 2026-02-27 (Fri);
    # forskuddstrekk next business day -> Monday 2026-03-02.
    # Jan-feb AGA: 15.03.2026 is Sun -> Monday 2026-03-16 (only Feb projected: 7 191.00).
    # Mar payday 2026-03-31 -> forskuddstrekk 2026-04-01.
    # Apr payday clamps day 31 -> 2026-04-30 (Thursday) -> May 1 is Arbeidernes dag (Friday),
    # May 2-3 weekend -> forskuddstrekk shifts to Monday 2026-05-04!
    # Mar-apr bimonthly AGA: Friday 2026-05-15 (Mar + Apr = 2 * 7 191.00 = 14 382.00).
    assert pay_events == [
        ("2026-02-27", "lonn", Decimal("-35000.00"), True),
        ("2026-03-02", "forskuddstrekk", Decimal("-15000.00"), True),
        ("2026-03-16", "aga", Decimal("-7191.00"), True),
        ("2026-03-31", "lonn", Decimal("-35000.00"), True),
        ("2026-04-01", "forskuddstrekk", Decimal("-15000.00"), True),
        ("2026-04-30", "lonn", Decimal("-35000.00"), True),
        ("2026-05-04", "forskuddstrekk", Decimal("-15000.00"), True),
        ("2026-05-15", "aga", Decimal("-14382.00"), True),
    ]

    # Now actually post February payroll on 2026-02-10 (<= as_of) so 2930/2600/2770 are booked!
    draft_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 2, "payday": "2026-02-10"},
    )
    assert draft_run.status_code == 201, draft_run.text
    run_id = int(draft_run.json()["id"])
    posted_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor",
    )
    assert posted_run.status_code == 200, posted_run.text

    # After posting Feb run: Feb MUST NOT be double-counted! Booked 2930/2600/2770 appear once
    # with is_projected=False, while Mar and Apr remain projected.
    after_post = _get_forecast(client, cid, params={"dager": 95, "inkluder_mva": False})
    after_events = [
        (ev["event_date"], ev["category"], Decimal(ev["amount"]), ev["is_projected"])
        for ev in after_post["events"]
    ]
    assert after_events == [
        ("2026-02-10", "lonn", Decimal("-35000.00"), False),
        ("2026-02-11", "forskuddstrekk", Decimal("-15000.00"), False),
        ("2026-03-16", "aga", Decimal("-7191.00"), False),
        ("2026-03-31", "lonn", Decimal("-35000.00"), True),
        ("2026-04-01", "forskuddstrekk", Decimal("-15000.00"), True),
        ("2026-04-30", "lonn", Decimal("-35000.00"), True),
        ("2026-05-04", "forskuddstrekk", Decimal("-15000.00"), True),
        ("2026-05-15", "aga", Decimal("-14382.00"), True),
    ]

    # Pay out 2930 net salary on 2026-02-10 -> 2930 balance drops to 0 and disappears.
    _post_manual(
        client,
        cid,
        occurred_on=date(2026, 2, 10),
        description="Utbetalt lønn februar",
        lines=[
            {"account_number": "2930", "debit": "35000.00"},
            {"account_number": "1920", "credit": "35000.00"},
        ],
    )
    after_pay = _get_forecast(client, cid, params={"dager": 95, "inkluder_mva": False})
    assert not any(
        ev["category"] == "lonn" and ev["is_projected"] is False for ev in after_pay["events"]
    )

    # Verify Easter holiday jump on 2026-04-01 payday -> next Norwegian business day is 2026-04-07!
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: date(2026, 3, 25))
    set_apr1 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 1,
        },
    )
    assert set_apr1.status_code == 200, set_apr1.text
    easter_data = _get_forecast(client, cid, params={"dager": 20, "inkluder_mva": False})
    ft_apr = [
        ev
        for ev in easter_data["events"]
        if ev["category"] == "forskuddstrekk" and ev["is_projected"] is True
    ]
    assert len(ft_apr) == 1
    assert ft_apr[0]["event_date"] == "2026-04-07"

    # Toggle inkluder_lonn=false excludes all payroll events (posted and projected).
    no_pay = _get_forecast(
        client, cid, params={"dager": 95, "inkluder_lonn": False, "inkluder_mva": False}
    )
    assert no_pay["include_payroll"] is False
    assert [
        ev for ev in no_pay["events"] if ev["category"] in ("lonn", "forskuddstrekk", "aga")
    ] == []


# --- 8. Negative-balance detection, warnings, and Norwegian Excel CSV export ---------


def test_negative_balance_detection_warnings_and_csv_export(client: TestClient) -> None:
    today = likviditet_service.today_in_norway()
    session = register(client, email="neg@example.no")
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=(today - timedelta(days=14)).year,
    )
    cid = int(company["id"])

    # Opening bank balance: 10 000.00
    r_seed = record(
        client,
        cid,
        type_code="egenkapitalinnskudd",
        gross_amount="10000.00",
        description="Startsaldo",
        occurred_on=today.isoformat(),
    )
    assert r_seed.status_code == 201, r_seed.text

    # Supplier bill 25 000.00 due in 10 days -> balance dips to -15 000.00!
    # Party name deliberately starts with '=' to test CSV formula-injection neutralization.
    supplier = _create_party(client, cid, party_type="leverandor", name="=SUM(1+1) Leverandør")
    dip_date = today + timedelta(days=10)
    sup_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LF-NEG-1",
            "invoice_date": today.isoformat(),
            "due_date": dip_date.isoformat(),
            "type_code": "kontorrekvisita",
            "gross_amount": "25000.00",
            "tax_code": "0",
        },
    )
    assert sup_resp.status_code == 201, sup_resp.text

    # Customer invoice 40 000.00 due in 25 days -> ending balance recovers to +25 000.00.
    recover_date = today + timedelta(days=25)
    d_rec = create_draft(
        client,
        cid,
        buyer_name="Stor Kunde AS",
        delivery_date=today.isoformat(),
        due_date=recover_date.isoformat(),
        lines=[
            {
                "description": "Prosjekt",
                "quantity": "1",
                "unit_price": "40000.00",
                "tax_code": "5",
            }
        ],
    )
    assert issue(client, cid, d_rec["id"]).status_code == 201

    # Overdue customer invoice (due 3 days ago): 5 000.00 (still warned since goes_negative=True).
    d_ov = create_draft(
        client,
        cid,
        buyer_name="Sen Betaler AS",
        delivery_date=(today - timedelta(days=14)).isoformat(),
        due_date=(today - timedelta(days=3)).isoformat(),
        lines=[
            {
                "description": "Support",
                "quantity": "1",
                "unit_price": "5000.00",
                "tax_code": "5",
            }
        ],
    )
    assert issue(client, cid, d_ov["id"]).status_code == 201

    data = _get_forecast(client, cid, params={"dager": 60, "inkluder_mva": False})
    assert Decimal(data["opening_balance"]) == Decimal("10000.00")
    assert data["goes_negative"] is True
    assert Decimal(data["lowest_balance"]) == Decimal("-15000.00")
    assert data["lowest_balance_date"] == dip_date.isoformat()
    assert Decimal(data["ending_balance"]) == Decimal("25000.00")
    assert any("går under 0 kr" in w and "-15 000,00" in w for w in data["warnings"])
    assert any("forfalte kundefordringer" in w for w in data["warnings"])
    _assert_timeline_invariants(data)

    # Download Norwegian Excel CSV export.
    csv_resp = client.get(
        f"/api/v1/companies/{cid}/likviditet/csv",
        params={"dager": 60, "inkluder_mva": False},
    )
    assert csv_resp.status_code == 200, csv_resp.text
    assert csv_resp.headers["content-type"].startswith("text/csv")
    expected_name = f"likviditetsprognose-{company['orgnr']}-{today.isoformat()}.csv"
    assert expected_name in csv_resp.headers["content-disposition"]

    raw = csv_resp.content
    assert raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw
    text = raw.decode("utf-8-sig")
    assert text.startswith("Likviditetsprognose\r\n")
    assert "Laveste forventede saldo;-15000,00" in text
    assert "Forventet sluttsaldo;25000,00" in text
    assert "Forfalte poster (ikke medregnet i åpningssaldo eller tidslinje)" in text
    # Formula-injection guard neutralized leading '=' on counterparty column.
    assert ";'=SUM(1+1) Leverandør;" in text
    assert ";=SUM(1+1) Leverandør;" not in text


# --- 9. Permissions (revisor, viewer, agent key) & sibling company isolation ---------


def test_permissions_and_sibling_company_isolation(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    today = likviditet_service.today_in_norway()

    # One organization owning TWO sibling companies A and B.
    session = register(client, "eier@example.no")
    org_id = session["memberships"][0]["organization_id"]
    comp_a = make_company(client, org_id, orgnr=ORG_A, name="Selskap A AS")
    comp_b = make_company(client, org_id, orgnr=ORG_B, name="Selskap B AS")
    cid_a = int(comp_a["id"])
    cid_b = int(comp_b["id"])

    # Populate Company B across EVERY forecast data source (bank, customer, supplier,
    # recurring template, MVA, and payroll).
    assert (
        record(
            client,
            cid_b,
            type_code="salg_hoy_sats",
            gross_amount="25000.00",
            description="B-salg",
            occurred_on=today.isoformat(),
        ).status_code
        == 201
    )
    d_b = create_draft(
        client,
        cid_b,
        buyer_name="Hemmelig B-Kunde AS",
        delivery_date=today.isoformat(),
        due_date=(today + timedelta(days=12)).isoformat(),
    )
    assert issue(client, cid_b, d_b["id"]).status_code == 201

    sup_b = _create_party(client, cid_b, party_type="leverandor", name="Hemmelig B-Leverandør AS")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid_b}/leverandorfakturaer",
            json={
                "party_id": sup_b["id"],
                "invoice_number": "B-900",
                "invoice_date": today.isoformat(),
                "due_date": (today + timedelta(days=8)).isoformat(),
                "type_code": "kontorrekvisita",
                "gross_amount": "5000.00",
                "tax_code": "0",
            },
        ).status_code
        == 201
    )
    cust_b = _create_party(client, cid_b, party_type="kunde", name="B-Abonnent AS")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid_b}/faste-fakturaer/oppsett",
            json={"email": "faktura@b.no", "recurring_default_channel": "auto"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid_b}/faste-fakturaer",
            json={
                "party_id": cust_b["id"],
                "title": "B-Fast",
                "interval": "maanedlig",
                "next_issue_date": (today + timedelta(days=5)).isoformat(),
                "lines": [
                    {
                        "description": "Fast",
                        "quantity": "1",
                        "unit_code": "MON",
                        "unit_price": "3000.00",
                        "tax_code": "3",
                    }
                ],
            },
        ).status_code
        == 201
    )
    emp_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/lonn/ansatte",
        json={"full_name": "B-Ansatt", "fnr": TENOR_FNR_1},
    )
    assert emp_b.status_code == 201, emp_b.text
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid_b}/lonn/ansatte/{emp_b.json()['id']}/arbeidsforhold",
            json={
                "start_date": f"{today.year}-01-01",
                "monthly_salary": "40000.00",
                "occupation_code": "2512101",
            },
        ).status_code
        == 201
    )

    # Company B has rich forecast data; sibling Company A must see ZERO of it.
    b_forecast = _get_forecast(client, cid_b, params={"dager": 90})
    assert Decimal(b_forecast["opening_balance"]) == Decimal("25000.00")
    assert len(b_forecast["events"]) >= 4

    a_forecast = _get_forecast(client, cid_a, params={"dager": 90})
    assert a_forecast["company_id"] == cid_a
    assert Decimal(a_forecast["opening_balance"]) == Decimal("0.00")
    assert a_forecast["events"] == []
    assert a_forecast["overdue_items"] == []
    a_csv = client.get(f"/api/v1/companies/{cid_a}/likviditet/csv").text
    assert "Hemmelig" not in a_csv
    assert "B-Fast" not in a_csv

    # Read-scoped agent key for Company B reads B JSON/CSV, and gets 404 on Company A.
    key_b = agent_header(client, cid_b, scopes=("read",))
    assert client.get(f"/api/v1/companies/{cid_b}/likviditet", headers=key_b).status_code == 200
    assert client.get(f"/api/v1/companies/{cid_b}/likviditet/csv", headers=key_b).status_code == 200
    assert client.get(f"/api/v1/companies/{cid_a}/likviditet", headers=key_b).status_code == 404
    assert client.get(f"/api/v1/companies/{cid_a}/likviditet/csv", headers=key_b).status_code == 404

    # Revisor and viewer roles can read both JSON and CSV endpoints.
    for role, email in (("revisor", "revisor@example.no"), ("viewer", "viewer@example.no")):
        owner_login = write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "eier@example.no", "password": PASSWORD},
        )
        assert owner_login.status_code == 200, owner_login.text
        join_company(client, cid_b, email=email, role=role)
        assert client.get(f"/api/v1/companies/{cid_b}/likviditet").status_code == 200
        assert client.get(f"/api/v1/companies/{cid_b}/likviditet/csv").status_code == 200


# --- 10. English i18n localization of forecast warnings (zero audit leaks) -----------


def test_build_warnings_localizes_every_branch_in_english_and_norwegian() -> None:
    """Every cash-forecast warning branch renders clean English without Norwegian leaks."""
    cases = [
        # Negative opening + overdue receivables/payables + GL diff + 1 pending (with total)
        {
            "opening_balance": Decimal("-2500.00"),
            "gl_opening_balance": Decimal("50000.00"),
            "lowest_balance": Decimal("-12500.50"),
            "lowest_balance_date": date(2026, 4, 25),
            "goes_negative": True,
            "overdue_receivables_total": Decimal("15000.00"),
            "overdue_payables_total": Decimal("3200.00"),
            "live_booked_total": Decimal("35000.00"),
            "gl_vs_live_bank_diff": Decimal("-15000.00"),
            "pending_psd2_payments_count": 1,
            "pending_psd2_payments_total": Decimal("4200.00"),
            "missing_live_balance_warning": True,
        },
        # Positive opening dipping negative + multiple pending PSD2 payments without NOK total
        {
            "opening_balance": Decimal("10000.00"),
            "gl_opening_balance": Decimal("10000.00"),
            "lowest_balance": Decimal("-15000.00"),
            "lowest_balance_date": date(2026, 5, 2),
            "goes_negative": True,
            "overdue_receivables_total": Decimal("0.00"),
            "overdue_payables_total": Decimal("0.00"),
            "pending_psd2_payments_count": 2,
            "pending_psd2_payments_total": Decimal("0.00"),
            "missing_live_balance_warning": False,
        },
    ]

    nb_all: list[str] = []
    for kwargs in cases:
        nb_all.extend(likviditet_service._build_warnings(**kwargs))  # type: ignore[arg-type]
    assert len(nb_all) == 8
    assert any("1 ventende PSD2-betaling på til sammen 4 200,00 kr" in w for w in nb_all)
    assert any("2 ventende PSD2-betalinger som venter" in w for w in nb_all)

    token = _current_lang.set("en")
    try:
        en_all: list[str] = []
        for kwargs in cases:
            en_all.extend(likviditet_service._build_warnings(**kwargs))  # type: ignore[arg-type]
    finally:
        _current_lang.reset(token)

    assert len(en_all) == 8
    for warning in en_all:
        assert not looks_like_untranslated_norwegian(warning), (
            f"English liquidity warning still looks Norwegian: {warning!r}"
        )
    assert any(
        "No real-time NOK balance from bank connection (PSD2) is available yet." in w
        for w in en_all
    )
    assert any(
        "Current bank balance is already negative (-NOK 2,500.00)" in w
        and "-NOK 12,500.50 (25 Apr 2026)" in w
        for w in en_all
    )
    assert any(
        "Projected bank balance drops below NOK 0, reaching -NOK 15,000.00 on 2 May 2026." in w
        for w in en_all
    )
    assert any("NOK 15,000.00 in overdue customer receivables" in w for w in en_all)
    assert any("NOK 3,200.00 in overdue outgoing payments" in w for w in en_all)
    assert any(
        "Booked bank balance (NOK 35,000.00) differs from general ledger bank balance "
        "(NOK 50,000.00) by -NOK 15,000.00." in w
        for w in en_all
    )
    assert any("1 pending PSD2 payment totalling NOK 4,200.00" in w for w in en_all)
    assert any("2 pending PSD2 payments awaiting approval or processing" in w for w in en_all)


def test_likviditet_english_request_emits_localized_warnings_and_zero_i18n_audit_errors(
    client: TestClient,
) -> None:
    """GET /likviditet under English language returns English warnings with zero audit errors."""
    today = likviditet_service.today_in_norway()
    session = register(client, email="en-likviditet@example.no")
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=(today - timedelta(days=20)).year,
    )
    cid = int(company["id"])

    # Opening cash 10 000, upcoming bill 25 000 (dips to -15 000), overdue receivable & payable.
    assert (
        record(
            client,
            cid,
            type_code="egenkapitalinnskudd",
            gross_amount="10000.00",
            description="Startkapital",
            occurred_on=today.isoformat(),
        ).status_code
        == 201
    )
    supplier = _create_party(client, cid, party_type="leverandor", name="Nordic Supply AS")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            json={
                "party_id": supplier["id"],
                "invoice_number": "EN-SUP-1",
                "invoice_date": today.isoformat(),
                "due_date": (today + timedelta(days=10)).isoformat(),
                "type_code": "kontorrekvisita",
                "gross_amount": "25000.00",
                "tax_code": "0",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            json={
                "party_id": supplier["id"],
                "invoice_number": "EN-SUP-OLD",
                "invoice_date": (today - timedelta(days=20)).isoformat(),
                "due_date": (today - timedelta(days=5)).isoformat(),
                "type_code": "kontorrekvisita",
                "gross_amount": "4500.00",
                "tax_code": "0",
            },
        ).status_code
        == 201
    )
    d_ov = create_draft(
        client,
        cid,
        buyer_name="Late Client AS",
        delivery_date=(today - timedelta(days=20)).isoformat(),
        due_date=(today - timedelta(days=4)).isoformat(),
        lines=[
            {
                "description": "Consulting",
                "quantity": "1",
                "unit_price": "12000.00",
                "tax_code": "5",
            }
        ],
    )
    assert issue(client, cid, d_ov["id"]).status_code == 201

    recorder.RECORDER.take()

    # 1. Explicit Accept-Language / X-Myntos-Language headers return English warnings & zero leaks.
    for headers in ({"Accept-Language": "en"}, {"X-Myntos-Language": "en"}):
        en_data = _get_forecast(
            client,
            cid,
            params={"dager": 60, "inkluder_mva": False},
            headers=headers,
        )
        assert len(en_data["warnings"]) == 3
        for warning in en_data["warnings"]:
            assert not looks_like_untranslated_norwegian(warning), warning
        assert any("drops below NOK 0" in w for w in en_data["warnings"])
        assert any("overdue customer receivables" in w for w in en_data["warnings"])
        assert any("overdue outgoing payments" in w for w in en_data["warnings"])

    # 2. Persistent user preferred_language="en" (without explicit header) also localizes warnings.
    pref = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "en"},
    )
    assert pref.status_code == 200, pref.text
    pref_data = _get_forecast(client, cid, params={"dager": 60, "inkluder_mva": False})
    assert len(pref_data["warnings"]) == 3
    for warning in pref_data["warnings"]:
        assert not looks_like_untranslated_norwegian(warning), warning

    # 3. Explicit Norwegian header overrides preferred_language="en" and keeps Bokmål.
    nb_data = _get_forecast(
        client,
        cid,
        params={"dager": 60, "inkluder_mva": False},
        headers={"X-Myntos-Language": "nb"},
    )
    assert any("går under 0 kr" in w for w in nb_data["warnings"])
    assert any("forfalte kundefordringer" in w for w in nb_data["warnings"])
    assert any("forfalte utbetalinger" in w for w in nb_data["warnings"])

    # Zero i18n audit ERROR logs recorded across all English requests.
    i18n_errors = [occ for occ in recorder.RECORDER.take() if occ.logger == "myntos.core.i18n"]
    assert i18n_errors == []
