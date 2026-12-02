"""Tests for loans, amortization schedules, and AS dividends (laan and utbytte)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.laan.errors import InvalidLoanDataError
from myntos.domain.laan.models import RepaymentType
from myntos.domain.laan.schedule import add_months, build_schedule, next_due_instalment
from myntos.domain.ledger.chart import (
    LAAN_ACCOUNTS,
    LAAN_JOURNAL_ID,
)
from myntos.saft import codes as saft_codes
from tests.conftest import agent_header, register, verify_latest_email, write

AS_ORGNR = "910000004"
ENK_ORGNR = "910000012"


def _setup_company(
    client: TestClient,
    *,
    organisation_form: str = "AS",
    first_financial_year: int = 2026,
    orgnr: str | None = None,
    name: str | None = None,
    email: str | None = None,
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
            "vat_registered": True,
            "organisation_form": form,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _find_voucher(client: TestClient, cid: int, year: int, voucher_id: int) -> dict[str, Any]:
    res = client.get(f"/api/v1/companies/{cid}/bilag?aar={year}&journal={LAAN_JOURNAL_ID}")
    assert res.status_code == 200, res.text
    for v in res.json()["vouchers"]:
        if v["id"] == voucher_id:
            return dict(v)
    raise AssertionError(f"Voucher {voucher_id} not found in {year} {LAAN_JOURNAL_ID}")


def _sample_loan_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "Driftslån DNB",
        "lender_name": "DNB Bank ASA",
        "loan_type": "banklan",
        "principal_amount": "120000.00",
        "annual_interest_rate": "6.0000",
        "term_months": 12,
        "repayment_type": "annuitet",
        "start_date": "2026-01-15",
        "first_payment_date": "2026-02-15",
        "monthly_fee": "50.00",
        "notes": "Avtalenummer 991234",
    }
    base.update(overrides)
    return base


# --- Pure unit tests: exact Decimal amortization math & SAF-T codes --------------


@pytest.mark.parametrize(
    ("principal", "rate", "months", "fee"),
    [
        (Decimal("100000.00"), Decimal("5.7500"), 36, Decimal("50.00")),
        (Decimal("250000.00"), Decimal("6.2500"), 60, Decimal("0.00")),
        (Decimal("1000.00"), Decimal("0.0000"), 3, Decimal("25.00")),
        (Decimal("50000.00"), Decimal("4.5000"), 1, Decimal("0.00")),
        (Decimal("12345.67"), Decimal("7.1250"), 18, Decimal("35.00")),
        (Decimal("1.00"), Decimal("5.0000"), 12, Decimal("0.00")),
    ],
)
def test_annuity_schedule_sums_to_exact_principal(
    principal: Decimal,
    rate: Decimal,
    months: int,
    fee: Decimal,
) -> None:
    plan = build_schedule(
        principal_amount=principal,
        annual_interest_rate=rate,
        term_months=months,
        repayment_type=RepaymentType.ANNUITET,
        first_payment_date=date(2026, 2, 15),
        monthly_fee=fee,
    )
    assert len(plan.rows) == months
    assert plan.total_principal == principal
    assert sum((r.principal for r in plan.rows), Decimal("0.00")) == principal
    assert plan.total_fees == (fee * months).quantize(Decimal("0.01"))
    assert plan.rows[0].opening_balance == principal
    assert plan.rows[-1].closing_balance == Decimal("0.00")
    for idx, row in enumerate(plan.rows):
        assert row.period_no == idx + 1
        assert row.total_payment == row.principal + row.interest + row.fee
        assert row.closing_balance == row.opening_balance - row.principal
        if idx > 0:
            assert row.opening_balance == plan.rows[idx - 1].closing_balance


@pytest.mark.parametrize(
    ("principal", "rate", "months", "fee"),
    [
        (Decimal("100000.00"), Decimal("5.7500"), 36, Decimal("50.00")),
        (Decimal("1000.00"), Decimal("6.0000"), 3, Decimal("0.00")),
        (Decimal("50000.00"), Decimal("0.0000"), 12, Decimal("40.00")),
        (Decimal("1.00"), Decimal("4.0000"), 12, Decimal("0.00")),
    ],
)
def test_serial_schedule_sums_to_exact_principal_with_decreasing_interest(
    principal: Decimal,
    rate: Decimal,
    months: int,
    fee: Decimal,
) -> None:
    plan = build_schedule(
        principal_amount=principal,
        annual_interest_rate=rate,
        term_months=months,
        repayment_type=RepaymentType.SERIE,
        first_payment_date=date(2026, 2, 1),
        monthly_fee=fee,
    )
    assert len(plan.rows) == months
    assert plan.total_principal == principal
    assert sum((r.principal for r in plan.rows), Decimal("0.00")) == principal
    assert plan.rows[-1].closing_balance == Decimal("0.00")
    if rate > 0 and months > 1:
        assert plan.rows[0].interest >= plan.rows[-1].interest


def test_interest_only_schedule_puts_full_principal_at_maturity() -> None:
    plan = build_schedule(
        principal_amount=Decimal("200000.00"),
        annual_interest_rate=Decimal("6.0000"),
        term_months=6,
        repayment_type=RepaymentType.AVDRAGSFRITT,
        first_payment_date=date(2026, 2, 1),
        monthly_fee=Decimal("25.00"),
    )
    assert len(plan.rows) == 6
    for row in plan.rows[:-1]:
        assert row.principal == Decimal("0.00")
        assert row.interest == Decimal("1000.00")
        assert row.fee == Decimal("25.00")
        assert row.closing_balance == Decimal("200000.00")
    last = plan.rows[-1]
    assert last.principal == Decimal("200000.00")
    assert last.interest == Decimal("1000.00")
    assert last.total_payment == Decimal("201025.00")
    assert last.closing_balance == Decimal("0.00")
    assert plan.total_principal == Decimal("200000.00")


def test_add_months_clamps_month_end_correctly() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2026, 1, 31), 3) == date(2026, 4, 30)
    assert add_months(date(2026, 11, 15), 2) == date(2027, 1, 15)


def test_next_due_instalment_adjusts_after_extra_repayment() -> None:
    plan = build_schedule(
        principal_amount=Decimal("100000.00"),
        annual_interest_rate=Decimal("6.0000"),
        term_months=12,
        repayment_type=RepaymentType.SERIE,
        first_payment_date=date(2026, 2, 1),
        monthly_fee=Decimal("50.00"),
    )
    # After 1 scheduled payment plus a huge extra payment leaving only 2000.00 kr:
    nxt = next_due_instalment(plan, posted_termin_count=1, remaining_principal=Decimal("2000.00"))
    assert nxt is not None
    assert nxt.period_no == 2
    assert nxt.opening_balance == Decimal("2000.00")
    assert nxt.principal == Decimal("2000.00")
    assert nxt.interest == Decimal("10.00")
    assert nxt.fee == Decimal("50.00")
    assert nxt.closing_balance == Decimal("0.00")

    # Once remaining principal is zero, there is no next instalment.
    assert (
        next_due_instalment(plan, posted_termin_count=2, remaining_principal=Decimal("0.00"))
        is None
    )


def test_schedule_rejects_invalid_inputs() -> None:
    with pytest.raises(InvalidLoanDataError):
        build_schedule(
            principal_amount=Decimal("0.00"),
            annual_interest_rate=Decimal("5.00"),
            term_months=12,
            repayment_type=RepaymentType.ANNUITET,
            first_payment_date=date(2026, 2, 1),
        )
    with pytest.raises(InvalidLoanDataError):
        build_schedule(
            principal_amount=Decimal("1000.00"),
            annual_interest_rate=Decimal("-1.00"),
            term_months=12,
            repayment_type=RepaymentType.ANNUITET,
            first_payment_date=date(2026, 2, 1),
        )
    with pytest.raises(InvalidLoanDataError):
        build_schedule(
            principal_amount=Decimal("1000.00"),
            annual_interest_rate=Decimal("5.00"),
            term_months=0,
            repayment_type=RepaymentType.ANNUITET,
            first_payment_date=date(2026, 2, 1),
        )


def test_all_laan_on_demand_accounts_have_valid_saft_groupings() -> None:
    assert {a.number for a in LAAN_ACCOUNTS} == {"2240", "2255", "2290", "2380", "2800", "8920"}
    for acct in LAAN_ACCOUNTS:
        assert saft_codes.is_valid_grouping(2026, acct.grouping_category, acct.grouping_code), (
            f"Invalid SAF-T grouping for {acct.number}: "
            f"{acct.grouping_category}/{acct.grouping_code}"
        )


# --- Loan API lifecycle, bookings, reversals, and cashflow isolation -------------


def test_loan_full_lifecycle_drawdown_instalments_reversal_and_cashflow_guard(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # 1. Create a shareholder loan (defaults to on-demand 2255) and delete while unposted.
    sh_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(
            name="Aksjonærlån kort",
            lender_name="Kari Eier",
            loan_type="aksjonaerlan",
            principal_amount="50000.00",
            annual_interest_rate="4.0000",
            term_months=6,
            repayment_type="serie",
            monthly_fee="0.00",
        ),
    )
    assert sh_res.status_code == 201, sh_res.text
    sh_loan = sh_res.json()
    assert sh_loan["liability_account_number"] == "2255"
    assert sh_loan["drawdown_booked"] is False
    assert sh_loan["remaining_principal"] == "50000.00"
    assert sh_loan["status"] == "aktiv"

    del_res = write(client, "DELETE", f"/api/v1/companies/{cid}/laan/{sh_loan['id']}")
    assert del_res.status_code == 204

    # 2. Create bank loan (annuitet) and inspect its amortization plan.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(
            principal_amount="12000.00",
            annual_interest_rate="6.0000",
            term_months=2,
            repayment_type="serie",
            monthly_fee="50.00",
        ),
    )
    assert created.status_code == 201, created.text
    loan = created.json()
    loan_id = loan["id"]
    assert loan["liability_account_number"] == "2220"
    assert loan["journal"] == LAAN_JOURNAL_ID

    plan_res = client.get(f"/api/v1/companies/{cid}/laan/{loan_id}/plan")
    assert plan_res.status_code == 200, plan_res.text
    plan = plan_res.json()
    assert plan["total_principal"] == "12000.00"
    assert len(plan["rows"]) == 2
    assert plan["rows"][0]["principal"] == "6000.00"
    assert plan["rows"][0]["interest"] == "60.00"
    assert plan["rows"][0]["fee"] == "50.00"
    assert plan["rows"][0]["total_payment"] == "6110.00"
    assert plan["rows"][1]["principal"] == "6000.00"
    assert plan["rows"][1]["interest"] == "30.00"
    assert plan["rows"][1]["closing_balance"] == "0.00"

    # 3. Book drawdown -> Dr 1920 / Cr 2220 (VAT-free, LAAN journal).
    dd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/utbetaling",
        json={"event_date": "2026-01-15", "payment_account": "1920"},
    )
    assert dd.status_code == 201, dd.text
    dd_body = dd.json()
    assert dd_body["loan"]["drawdown_booked"] is True
    assert dd_body["event"]["event_type"] == "utbetaling"
    assert dd_body["event"]["total_amount"] == "12000.00"
    dd_voucher_id = dd_body["voucher_id"]

    # Duplicate drawdown refused with 409 loan_state.
    dup = write(client, "POST", f"/api/v1/companies/{cid}/laan/{loan_id}/utbetaling", json={})
    assert dup.status_code == 409
    assert dup.json()["code"] == "loan_state"

    # Cannot delete a loan once it has booked events.
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/laan/{loan_id}").status_code == 409

    # Verify drawdown voucher lines and VAT-free nature in /bilag.
    voucher = _find_voucher(client, cid, 2026, dd_voucher_id)
    assert voucher["journal"] == LAAN_JOURNAL_ID
    lines_by_acc = {line["account_number"]: line for line in voucher["lines"]}
    assert lines_by_acc["1920"]["debit"] == "12000.00"
    assert lines_by_acc["2220"]["credit"] == "12000.00"
    assert all(line["tax_code"] is None for line in voucher["lines"])

    # Cashflow register excludes LAAN vouchers and cashflow reversal refuses LAAN.
    cf = client.get(f"/api/v1/companies/{cid}/cashflow?year=2026").json()
    assert all(item["voucher_id"] != dd_voucher_id for item in cf)
    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{dd_voucher_id}/reversal",
    )
    assert cf_rev.status_code == 409
    assert cf_rev.json()["code"] == "cannot_reverse_here"

    # 4. Book instalment 1 -> Dr 2220 (6000) + Dr 8150 (60) + Dr 7770 (50) / Cr 1920 (6110).
    t1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": "2026-02-15",
            "event_type": "termin",
            "principal_amount": "6000.00",
            "interest_amount": "60.00",
            "fee_amount": "50.00",
            "payment_account": "1920",
        },
    )
    assert t1.status_code == 201, t1.text
    t1_body = t1.json()
    assert t1_body["loan"]["remaining_principal"] == "6000.00"
    assert t1_body["loan"]["principal_repaid"] == "6000.00"
    assert t1_body["loan"]["interest_paid"] == "60.00"
    assert t1_body["loan"]["fees_paid"] == "50.00"
    assert t1_body["loan"]["status"] == "aktiv"

    t1_v = _find_voucher(client, cid, 2026, t1_body["voucher_id"])
    t1_lines = {line["account_number"]: line for line in t1_v["lines"]}
    assert t1_lines["2220"]["debit"] == "6000.00"
    assert t1_lines["8150"]["debit"] == "60.00"
    assert t1_lines["7770"]["debit"] == "50.00"
    assert t1_lines["1920"]["credit"] == "6110.00"
    assert all(line["tax_code"] is None for line in t1_v["lines"])

    # Over-repayment exceeding remaining_principal refused with 409 loan_state.
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": "2026-03-15",
            "event_type": "ekstra_avdrag",
            "principal_amount": "7000.00",
            "interest_amount": "0.00",
            "fee_amount": "0.00",
        },
    )
    assert over.status_code == 409
    assert over.json()["code"] == "loan_state"

    # 5. Final instalment brings remaining_principal to 0.00 and status to nedbetalt.
    t2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": "2026-03-15",
            "event_type": "termin",
            "principal_amount": "6000.00",
            "interest_amount": "30.00",
            "fee_amount": "50.00",
        },
    )
    assert t2.status_code == 201, t2.text
    t2_body = t2.json()
    t2_event_id = t2_body["event"]["id"]
    assert t2_body["loan"]["remaining_principal"] == "0.00"
    assert t2_body["loan"]["status"] == "nedbetalt"
    assert t2_body["loan"]["next_instalment"] is None

    # 6. Reverse instalment 2: short reason refused (422); valid reason restores status.
    short_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{t2_event_id}/reverser",
        json={"explanation": "For kort"},
    )
    assert short_rev.status_code == 422
    assert short_rev.json()["code"] == "invalid_loan_data"

    rev2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{t2_event_id}/reverser",
        json={"explanation": "Feil rentebeløp på termin 2, skal bokføres på nytt."},
    )
    assert rev2.status_code == 200, rev2.text
    rev2_body = rev2.json()
    assert rev2_body["event"]["reversed"] is True
    assert rev2_body["event"]["reversal_voucher_no"] == rev2_body["voucher_no"]
    assert rev2_body["loan"]["remaining_principal"] == "6000.00"
    assert rev2_body["loan"]["status"] == "aktiv"

    # Reversing same event twice refused with 409 loan_state.
    rev_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{t2_event_id}/reverser",
        json={"explanation": "Andre forsøk på reversering av samme hendelse."},
    )
    assert rev_again.status_code == 409
    assert rev_again.json()["code"] == "loan_state"


def test_shareholder_loan_auto_creates_2255_on_drawdown(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(
            name="Aksjonærlån 2026",
            lender_name="Ola Eier",
            loan_type="aksjonaerlan",
            principal_amount="75000.00",
            annual_interest_rate="3.5000",
            term_months=12,
            repayment_type="avdragsfritt",
            monthly_fee="0.00",
        ),
    )
    assert created.status_code == 201, created.text
    loan_id = created.json()["id"]

    dd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/utbetaling",
        json={"event_date": "2026-01-15"},
    )
    assert dd.status_code == 201, dd.text

    kontoplan = client.get(f"/api/v1/companies/{cid}/kontoplan").json()
    acc_2255 = next(a for a in kontoplan["accounts"] if a["number"] == "2255")
    assert acc_2255["grouping_category"] == "langsiktigGjeld"
    assert acc_2255["grouping_code"] == "2250"


# --- AS Dividend lifecycle, ENK refusal, and year-end closing integration --------


def test_as_dividend_provision_partial_full_payout_and_reversals(client: TestClient) -> None:
    company = _setup_company(client, first_financial_year=2025)
    cid = company["id"]

    # 1. Draft dividend can be created and deleted cleanly.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2025,
            "decision_date": "2026-04-10",
            "kind": "tilleggsutbytte",
            "total_amount": "25000.00",
            "notes": "Utkast som slettes",
        },
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["status"] == "utkast"
    del_draft = write(client, "DELETE", f"/api/v1/companies/{cid}/utbytte/{draft.json()['id']}")
    assert del_draft.status_code == 204

    # 2. Create ordinary dividend for 2025.
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2025,
            "decision_date": "2026-05-15",
            "kind": "ordinaert",
            "total_amount": "100000.00",
            "notes": "Generalforsamling 15.05.2026 sak 4",
        },
    )
    assert res.status_code == 201, res.text
    div = res.json()
    div_id = div["id"]
    assert div["status"] == "utkast"
    assert div["paid_amount"] == "0.00"
    assert div["remaining_amount"] == "100000.00"

    # Payout before provision is refused (409 dividend_state).
    early_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetal",
        json={"paid_on": "2026-05-20", "amount": "50000.00"},
    )
    assert early_pay.status_code == 409
    assert early_pay.json()["code"] == "dividend_state"

    # 3. Book provision (defaults to 2025-12-31 for ordinaert): Dr 8920 / Cr 2800.
    prov = write(client, "POST", f"/api/v1/companies/{cid}/utbytte/{div_id}/avsett", json={})
    assert prov.status_code == 201, prov.text
    prov_body = prov.json()
    assert prov_body["dividend"]["status"] == "avsatt"
    assert prov_body["dividend"]["provision_voucher_no"] == prov_body["voucher_no"]

    prov_v = _find_voucher(client, cid, 2025, prov_body["voucher_id"])
    assert prov_v["journal"] == LAAN_JOURNAL_ID
    assert prov_v["transaction_date"] == "2025-12-31"
    prov_lines = {line["account_number"]: line for line in prov_v["lines"]}
    assert prov_lines["8920"]["debit"] == "100000.00"
    assert prov_lines["2800"]["credit"] == "100000.00"

    # Cannot delete a provisioned dividend.
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/utbytte/{div_id}").status_code == 409

    # 4. Partial payout 40 000 -> delvis_utbetalt (Dr 2800 / Cr 1920).
    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetal",
        json={"paid_on": "2026-05-20", "amount": "40000.00", "payment_account": "1920"},
    )
    assert p1.status_code == 201, p1.text
    p1_body = p1.json()
    assert p1_body["dividend"]["status"] == "delvis_utbetalt"
    assert p1_body["dividend"]["paid_amount"] == "40000.00"
    assert p1_body["dividend"]["remaining_amount"] == "60000.00"
    p1_id = p1_body["dividend"]["payouts"][0]["id"]

    p1_v = _find_voucher(client, cid, 2026, p1_body["voucher_id"])
    p1_lines = {line["account_number"]: line for line in p1_v["lines"]}
    assert p1_lines["2800"]["debit"] == "40000.00"
    assert p1_lines["1920"]["credit"] == "40000.00"

    # Over-payout (> 60 000 remaining) refused with 409 dividend_state.
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetal",
        json={"paid_on": "2026-05-25", "amount": "60000.01"},
    )
    assert over.status_code == 409
    assert over.json()["code"] == "dividend_state"

    # 5. Second payout 60 000 -> utbetalt (remaining 0.00).
    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetal",
        json={"paid_on": "2026-06-01", "amount": "60000.00"},
    )
    assert p2.status_code == 201, p2.text
    p2_body = p2.json()
    assert p2_body["dividend"]["status"] == "utbetalt"
    assert p2_body["dividend"]["paid_amount"] == "100000.00"
    assert p2_body["dividend"]["remaining_amount"] == "0.00"
    p2_id = next(p["id"] for p in p2_body["dividend"]["payouts"] if p["id"] != p1_id)

    # 6. Cannot reverse provision while any active payout exists (409 dividend_state).
    rev_prov_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/reverser",
        json={"explanation": "Forsøker å reversere avsetning før utbetalinger."},
    )
    assert rev_prov_blocked.status_code == 409
    assert rev_prov_blocked.json()["code"] == "dividend_state"

    # Reverse both payouts, then reverse provision -> reversert.
    rp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetalinger/{p2_id}/reverser",
        json={"explanation": "Utbetaling 2 ble stoppet i banken før forfall."},
    )
    assert rp2.status_code == 200, rp2.text
    assert rp2.json()["dividend"]["status"] == "delvis_utbetalt"
    assert rp2.json()["dividend"]["remaining_amount"] == "60000.00"

    rp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetalinger/{p1_id}/reverser",
        json={"explanation": "Utbetaling 1 ble stoppet i banken før forfall."},
    )
    assert rp1.status_code == 200, rp1.text
    assert rp1.json()["dividend"]["status"] == "avsatt"
    assert rp1.json()["dividend"]["remaining_amount"] == "100000.00"

    rprov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/reverser",
        json={"explanation": "Generalforsamlingen omgjorde utbyttevedtaket."},
    )
    assert rprov.status_code == 200, rprov.text
    assert rprov.json()["dividend"]["status"] == "reversert"
    assert rprov.json()["dividend"]["provision_reversal_voucher_no"] == rprov.json()["voucher_no"]


def test_enk_cannot_create_as_dividend(client: TestClient) -> None:
    enk = _setup_company(client, organisation_form="ENK")
    cid = enk["id"]

    listing = client.get(f"/api/v1/companies/{cid}/utbytte")
    assert listing.status_code == 200
    assert listing.json()["is_enk"] is True
    assert listing.json()["dividends"] == []

    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2026,
            "decision_date": "2026-05-01",
            "kind": "ordinaert",
            "total_amount": "50000.00",
        },
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid_loan_data"
    assert "2060" in refused.json()["detail"]


def test_as_year_end_closing_handles_8920_dividend_provision_cleanly(client: TestClient) -> None:
    company = _setup_company(client, first_financial_year=2025)
    cid = company["id"]

    # Record 200 000 kr revenue so 2025 has a clear 200 000 profit before tax.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2025-06-15",
            "description": "Konsulentinntekt 2025",
            "explanation": "Inntektsføring for test av årsavslutning med utbytte.",
            "lines": [
                {"account_number": "1920", "debit": "200000.00", "credit": "0.00"},
                {"account_number": "3100", "debit": "0.00", "credit": "200000.00"},
            ],
        },
    )
    assert rev.status_code == 201, rev.text

    # Book 80 000 kr ordinary dividend provision on 2025-12-31 (Dr 8920 / Cr 2800).
    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2025,
            "decision_date": "2026-03-15",
            "kind": "ordinaert",
            "total_amount": "80000.00",
        },
    ).json()
    prov = write(client, "POST", f"/api/v1/companies/{cid}/utbytte/{div['id']}/avsett", json={})
    assert prov.status_code == 201, prov.text

    # Year-end closing preview for 2025: 8920 must NOT inflate costs or block closing;
    # with 44 000 tax (22% of 200 000), profit after tax = 156 000, minus 80 000 dividend
    # leaves 76 000 kr allocated to 8960/2050!
    preview = client.get(f"/api/v1/companies/{cid}/arsavslutning?aar=2025&skattekostnad=44000.00")
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["closable"] is True
    assert plan["result_before_tax"] == "200000.00"
    assert plan["tax"] == "44000.00"
    assert plan["result"] == "76000.00"
    by_acc = {line["account_number"]: line for line in plan["disposition_lines"]}
    assert by_acc["8960"]["debit"] == "76000.00"
    assert by_acc["2050"]["credit"] == "76000.00"


# --- Period locks, permissions (viewer & revisor), approvals, and GDPR -----------


def test_period_lock_blocks_loan_and_dividend_postings_and_reversals(client: TestClient) -> None:
    company = _setup_company(client, first_financial_year=2026)
    cid = company["id"]

    loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(start_date="2026-02-10", first_payment_date="2026-03-10"),
    ).json()
    loan_id = loan["id"]

    # Book drawdown in February before locking.
    dd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/utbetaling",
        json={"event_date": "2026-02-10"},
    )
    assert dd.status_code == 201
    dd_event_id = dd.json()["event"]["id"]

    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2026,
            "decision_date": "2026-02-20",
            "kind": "tilleggsutbytte",
            "total_amount": "10000.00",
        },
    ).json()
    div_id = div["id"]

    # Lock February 2026.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 2},
    )
    assert lock.status_code == 200, lock.text

    # Instalment in locked February is refused with 409 period_locked.
    t_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": "2026-02-25",
            "principal_amount": "1000.00",
            "interest_amount": "100.00",
            "fee_amount": "0.00",
        },
    )
    assert t_locked.status_code == 409
    assert t_locked.json()["code"] == "period_locked"

    # Reversing February drawdown is also refused while February is locked.
    rev_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{dd_event_id}/reverser",
        json={"explanation": "Forsøker reversering i låst februar-periode."},
    )
    assert rev_locked.status_code == 409
    assert rev_locked.json()["code"] == "period_locked"

    # Dividend provision in locked February is refused with 409 period_locked.
    div_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/avsett",
        json={"posting_date": "2026-02-20"},
    )
    assert div_locked.status_code == 409
    assert div_locked.json()["code"] == "period_locked"

    # Dividend provision in open March succeeds, then locking March blocks payout in March.
    div_open = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/avsett",
        json={"posting_date": "2026-03-01"},
    )
    assert div_open.status_code == 201

    lock_mar = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 3},
    )
    assert lock_mar.status_code == 200

    pay_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte/{div_id}/utbetal",
        json={"paid_on": "2026-03-10", "amount": "10000.00"},
    )
    assert pay_locked.status_code == 409
    assert pay_locked.json()["code"] == "period_locked"


@pytest.mark.parametrize("role", ["viewer", "revisor"])
def test_readonly_roles_can_read_but_cannot_write_loans_or_dividends(
    client: TestClient,
    role: str,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(),
    ).json()
    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2026,
            "decision_date": "2026-05-01",
            "kind": "ordinaert",
            "total_amount": "50000.00",
        },
    ).json()

    invited = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": f"{role}@fjord.no", "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]

    ro = TestClient(client.app, base_url=str(client.base_url))
    register(ro, email=f"{role}@fjord.no")
    verify_latest_email(ro, email=f"{role}@fjord.no")
    assert (
        write(ro, "POST", "/api/v1/auth/invitations/accept", json={"token": token}).status_code
        == 200
    )

    # Reads succeed (200).
    assert ro.get(f"/api/v1/companies/{cid}/laan").status_code == 200
    assert ro.get(f"/api/v1/companies/{cid}/laan/{loan['id']}").status_code == 200
    assert ro.get(f"/api/v1/companies/{cid}/laan/{loan['id']}/plan").status_code == 200
    assert ro.get(f"/api/v1/companies/{cid}/utbytte").status_code == 200
    assert ro.get(f"/api/v1/companies/{cid}/utbytte/{div['id']}").status_code == 200

    # Writes and posts are refused (403).
    assert (
        write(ro, "POST", f"/api/v1/companies/{cid}/laan", json=_sample_loan_payload()).status_code
        == 403
    )
    assert write(ro, "DELETE", f"/api/v1/companies/{cid}/laan/{loan['id']}").status_code == 403
    dd_ro = write(ro, "POST", f"/api/v1/companies/{cid}/laan/{loan['id']}/utbetaling", json={})
    assert dd_ro.status_code == 403
    assert (
        write(
            ro,
            "POST",
            f"/api/v1/companies/{cid}/laan/{loan['id']}/termin",
            json={"principal_amount": "1000.00", "interest_amount": "0.00", "fee_amount": "0.00"},
        ).status_code
        == 403
    )
    assert (
        write(
            ro,
            "POST",
            f"/api/v1/companies/{cid}/utbytte",
            json={
                "fiscal_year": 2026,
                "decision_date": "2026-05-01",
                "kind": "ordinaert",
                "total_amount": "10000.00",
            },
        ).status_code
        == 403
    )
    assert write(ro, "DELETE", f"/api/v1/companies/{cid}/utbytte/{div['id']}").status_code == 403
    prov_ro = write(ro, "POST", f"/api/v1/companies/{cid}/utbytte/{div['id']}/avsett", json={})
    assert prov_ro.status_code == 403


def test_agent_key_approval_flow_and_target_descriptions_for_loans_and_dividends(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json=_sample_loan_payload(name="Maskinlån 2026"),
    ).json()
    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utbytte",
        json={
            "fiscal_year": 2026,
            "decision_date": "2026-05-01",
            "kind": "tilleggsutbytte",
            "total_amount": "45000.00",
        },
    ).json()

    header = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))

    # Loan drawdown waits for approval with Bokmål target description.
    held_loan = client.post(
        f"/api/v1/companies/{cid}/laan/{loan['id']}/utbetaling",
        json={"event_date": "2026-01-15"},
        headers=header,
    )
    assert held_loan.status_code == 202, held_loan.text
    loan_approval_id = held_loan.json()["approval_id"]
    loan_detail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{loan_approval_id}").json()
    assert loan_detail["label"] == "bokføre utbetaling av et lån"
    assert any("Maskinlån 2026" in line for line in loan_detail["target"])

    # Approve loan drawdown -> executes with 201.
    ok_loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{loan_approval_id}/godkjenn",
        json={"files": []},
    )
    assert ok_loan.status_code == 200, ok_loan.text
    assert ok_loan.json()["result_status"] == 201

    # Dividend provision waits for approval with Bokmål target description.
    held_div = client.post(
        f"/api/v1/companies/{cid}/utbytte/{div['id']}/avsett",
        json={"posting_date": "2026-05-01"},
        headers=header,
    )
    assert held_div.status_code == 202, held_div.text
    div_approval_id = held_div.json()["approval_id"]
    div_detail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{div_approval_id}").json()
    assert div_detail["label"] == "bokføre avsetning til utbytte (8920/2800)"
    assert any("2026" in line and "tilleggsutbytte" in line for line in div_detail["target"])

    ok_div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{div_approval_id}/godkjenn",
        json={"files": []},
    )
    assert ok_div.status_code == 200, ok_div.text
    assert ok_div.json()["result_status"] == 201
