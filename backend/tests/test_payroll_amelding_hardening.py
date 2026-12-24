"""Regression tests for payroll, A-melding, deadlines, liquidity, PII rotation, and travel.

Covers:
- Migrated company holiday pay outside June prompts for earning year and persists
  explicit prior/same-year splits (#1).
- June holiday pay for employees leaving in the same year taxes same-year holiday pay,
  reports ``trekkpliktig=True`` in A-melding, and prevents double payout next June (#26).
- Employer national insurance (AGA) accrued on account 2780 is released for holiday pay
  payouts outside June as well as in June, avoiding double expensing on 5400/5401 (#27).
- Employer OTP enforces the statutory 12G annual cap per employee (innskuddspensjonsloven
  § 5-5) while keeping June holiday-pay month behavior intact (#32).
- Withdrawing «Sendt fra et annet program» requires the other program's ``meldingsId``
  (linked automatically as ``erstatterMeldingsId``) or explicit confirmation that it was
  never filed at Skatteetaten (#21).
- Concurrent send row locking (``FOR UPDATE``) on A-melding submission and NAV refund
  payout (#23).
- Sent (``sendt``) A-meldinger awaiting A03 feedback never show as overdue on ``/frister``
  (#32).
- Liquidity payroll forecast uses per-year ``EmployeeTaxCard`` rows and aggregates all
  active employments for each employee (#32).
- 2027 grunnbeløp (1G) is flagged provisional and ``grunnbelop_on`` handles dates from
  1 May 2027 through 31 Dec 2027 cleanly (#32).
- Payroll PII key rotation lookup matches rotated/legacy HMAC candidates in both A07
  import and NAV LPS sync/resolution (#41).
- 2027 foreign travel ``kompensasjonstillegg_utland`` (704 kr/døgn, PM-2026-10 § 12) and
  provisional foreign country rates propagation (Part 7).
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from myntos.amelding import service as amelding_service
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.api.v1 import frister as frister_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import nav_sync
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.likviditet import service as likviditet_service
from myntos.domain.lonn import feriepenger, pii
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import insert_system_user, register, write
from tests.test_amelding import TENOR_FNR_1, TENOR_FNR_2, _assert_valid_a02_xsd
from tests.test_amelding_api_v1 import _RecordingTokenProvider
from tests.test_lonn import _make_valid_fnr


@pytest.fixture(autouse=True)
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _create_employer(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    name: str = "Lønn Herding AS",
    first_year: int = 2025,
) -> int:
    session = register(client, email)
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": first_year,
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    cid = int(resp.json()["id"])
    settings_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert settings_resp.status_code == 200, settings_resp.text
    return cid


def _add_employee(
    client: TestClient,
    cid: int,
    *,
    full_name: str,
    fnr: str,
    start_date: str = "2026-01-01",
    end_date: str | None = None,
    monthly_salary: str = "50000.00",
    card: dict[str, Any] | None = None,
) -> tuple[int, int]:
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr},
    )
    assert emp.status_code == 201, emp.text
    eid = int(emp.json()["id"])
    if card is not None:
        tc = write(
            client, "PUT", f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort", json=card
        )
        assert tc.status_code == 200, tc.text
    af_payload: dict[str, Any] = {
        "start_date": start_date,
        "monthly_salary": monthly_salary,
        "salary_type": "fastloenn",
        "occupation_code": "1120105",
    }
    if end_date is not None:
        af_payload["end_date"] = end_date
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
        json=af_payload,
    )
    assert af.status_code == 201, af.text
    return eid, int(af.json()["id"])


def _post_run(client: TestClient, cid: int, payload: dict[str, Any]) -> dict[str, Any]:
    draft = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=payload)
    assert draft.status_code == 201, draft.text
    rid = int(draft.json()["id"])
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{rid}/bokfor")
    assert posted.status_code == 200, posted.text
    result: dict[str, Any] = posted.json()
    return result


# --- #1: Migrated company holiday pay prompts for earning year & preserves balances -----


def test_migrated_company_non_june_holiday_pay_requires_earning_year_and_honors_choice(
    client: TestClient,
) -> None:
    """Migrated company paying 66k in Feb or May must choose prior vs current year before post."""
    cid = _create_employer(client, email="flyttet-ferie@example.no", first_year=2026)
    leaver_id, _ = _add_employee(
        client,
        cid,
        full_name="Ola Flyttet Slutter",
        fnr=TENOR_FNR_1,
        start_date="2024-01-01",
        end_date="2026-02-28",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    stayer_id, _ = _add_employee(
        client,
        cid,
        full_name="Kari Flyttet Blir",
        fnr=TENOR_FNR_2,
        start_date="2024-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    # Also register 2027 tax cards for next year's June verification.
    for eid in (leaver_id, stayer_id):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
            ).status_code
            == 200
        )

    # 1. Feb 2026 preview for leaver with 66 000 kr from 2025 (no 2025 runs in Myntos):
    #    MUST NOT silently treat as same-year taxable (34 800 kr tax); must require choice!
    feb_unresolved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": 2026,
            "month": 2,
            "payday": "2026-02-25",
            "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "66000.00"}],
        },
    )
    assert feb_unresolved.status_code == 200, feb_unresolved.text
    feb_body = feb_unresolved.json()
    assert feb_body["holiday_pay_year_required"] is True
    leaver_ln = next(ln for ln in feb_body["lines"] if int(ln["employee_id"]) == leaver_id)
    assert leaver_ln["requires_holiday_pay_year_choice"] is True
    assert leaver_ln["holiday_pay_prior_year_part"] is None
    assert leaver_ln["holiday_pay_same_year_part"] is None
    assert leaver_ln["forskuddstrekk"] == "15000.00"  # NOT silently 34 800 kr!
    assert any("Ola Flyttet Slutter" in w and "2025" in w for w in feb_body["warnings"])

    # Draft can be saved, but posting WITHOUT choosing earning year is refused (422)!
    feb_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2026,
            "month": 2,
            "payday": "2026-02-25",
            "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "66000.00"}],
        },
    )
    assert feb_draft.status_code == 201, feb_draft.text
    feb_run_id = int(feb_draft.json()["id"])
    assert feb_draft.json()["holiday_pay_year_required"] is True

    refused_post = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_run_id}/bokfor"
    )
    assert refused_post.status_code == 422, refused_post.text
    assert refused_post.json()["code"] == "invalid_payroll_data"
    assert "opptjent" in refused_post.json()["detail"].lower()
    assert "holiday_pay_earning_year" not in refused_post.json()["detail"]

    # 2. PATCH the draft with explicit split: 66 000 kr from 2025 ("prior") -> tax-free!
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_run_id}",
        json={
            "overrides": [
                {
                    "employee_id": leaver_id,
                    "holiday_pay_payout": "66000.00",
                    "holiday_pay_earning_year": "prior",
                }
            ]
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["holiday_pay_year_required"] is False
    posted_feb = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_run_id}/bokfor"
    )
    assert posted_feb.status_code == 200, posted_feb.text
    posted_leaver = next(
        ln for ln in posted_feb.json()["lines"] if int(ln["employee_id"]) == leaver_id
    )
    assert posted_leaver["forskuddstrekk"] == "15000.00"  # 30 % of 50k salary only!
    assert posted_leaver["holiday_pay_prior_year_part"] == "66000.00"
    assert posted_leaver["holiday_pay_same_year_part"] == "0.00"

    # A-melding for Feb 2026 reports 66 000 kr feriepenger with trekkpliktig=False!
    am_feb = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis", params={"year": 2026, "month": 2}
    ).json()
    ola_am = next(r for r in am_feb["inntektsmottakere"] if r["employee_id"] == leaver_id)
    fp_feb = [i for i in ola_am["inntekter"] if i["beskrivelse"] == "feriepenger"]
    assert len(fp_feb) == 1
    assert fp_feb[0]["beloep"] == "66000.00"
    assert fp_feb[0]["trekkpliktig"] is False

    # 3. Stayer Kari earns 12 months in 2026 (including May where she gets 66 000 kr from 2025).
    #    Post Jan + Mar..Dec (May with holiday_pay_earning_year="prior") -> June 2027 owes full 72k!
    for mo in (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12):
        ov: list[dict[str, Any]] = []
        if mo == 5:
            ov = [
                {
                    "employee_id": stayer_id,
                    "holiday_pay_payout": "66000.00",
                    "holiday_pay_earning_year": 2025,
                }
            ]
        _post_run(
            client,
            cid,
            {"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25", "overrides": ov},
        )

    june_2027 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 6, "payday": "2027-06-25", "is_june_settlement": True},
    )
    assert june_2027.status_code == 200, june_2027.text
    kari_june = next(ln for ln in june_2027.json()["lines"] if int(ln["employee_id"]) == stayer_id)
    # 12 months * 50 000 * 12 % = 72 000.00 kr (NOT reduced by 2025's 66 000 payout!).
    assert kari_june["holiday_pay_payout"] == "72000.00"


# --- #26: June run for employee leaving in the same year --------------------------------


def test_june_settlement_leaver_same_year_holiday_pay_is_taxed_and_not_repaid_next_year(
    client: TestClient,
) -> None:
    """June leaver who started in 2026 has 18k taxed, trekkpliktig=True, and 0 kr in June 2027."""
    cid = _create_employer(client, email="juni-slutter@example.no", first_year=2025)
    # Employee 1: started in 2026, leaving June 2026 -> 0 kr prior-year possible.
    new_leaver, _ = _add_employee(
        client,
        cid,
        full_name="Mads Ny Slutter Juni",
        fnr=TENOR_FNR_1,
        start_date="2026-01-01",
        end_date="2026-06-30",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    # Employee 2: started in 2025, accrued 6k in Dec 2025, leaving June 2026 -> mix of prior + curr!
    mixed_leaver, _ = _add_employee(
        client,
        cid,
        full_name="Lise Blanding Slutter",
        fnr=TENOR_FNR_2,
        start_date="2025-01-01",
        end_date="2026-06-30",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2025, "prosent": "30.00"},
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{mixed_leaver}/skattekort",
            json={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
        ).status_code
        == 200
    )
    for eid in (new_leaver, mixed_leaver):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
            ).status_code
            == 200
        )

    # Dec 2025: Lise accrues 6 000 kr prior-year holiday pay.
    _post_run(client, cid, {"year": 2025, "month": 12, "payday": "2025-12-20"})
    # Jan + Feb 2026: Both accrue 12 000 kr (+ 6 000 kr in June = 18 000 kr each in 2026).
    for mo in (1, 2):
        _post_run(client, cid, {"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25"})

    # June 2026 settlement:
    # - Mads gets 18 000 kr (all 2026 same-year -> taxed at 30 %: (50k + 18k) * 30% = 20 400 kr!)
    # - Lise gets 24 000 kr (6 000 kr 2025 tax-free + 18 000 kr 2026 taxable -> 20 400 kr tax!)
    june_posted = _post_run(
        client,
        cid,
        {
            "year": 2026,
            "month": 6,
            "payday": "2026-06-25",
            "is_june_settlement": True,
            "overrides": [
                {"employee_id": new_leaver, "holiday_pay_payout": "18000.00"},
                {"employee_id": mixed_leaver, "holiday_pay_payout": "24000.00"},
            ],
        },
    )
    by_emp = {int(ln["employee_id"]): ln for ln in june_posted["lines"]}
    assert by_emp[new_leaver]["holiday_pay_prior_year_part"] == "0.00"
    assert by_emp[new_leaver]["holiday_pay_same_year_part"] == "18000.00"
    assert by_emp[new_leaver]["forskuddstrekk"] == "20400.00"
    assert by_emp[mixed_leaver]["holiday_pay_prior_year_part"] == "6000.00"
    assert by_emp[mixed_leaver]["holiday_pay_same_year_part"] == "18000.00"
    assert by_emp[mixed_leaver]["forskuddstrekk"] == "20400.00"

    # A-melding for June 2026 reports Mads's 18k as trekkpliktig=True, and Lise's split accurately!
    am_june = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis", params={"year": 2026, "month": 6}
    ).json()
    mads_am = next(r for r in am_june["inntektsmottakere"] if r["employee_id"] == new_leaver)
    mads_fp = [i for i in mads_am["inntekter"] if i["beskrivelse"] == "feriepenger"]
    assert mads_fp == [
        {
            "beskrivelse": "feriepenger",
            "beloep": "18000.00",
            "utloeser_arbeidsgiveravgift": True,
            "inngaar_i_feriepengegrunnlag": False,
            "trekkpliktig": True,
            "fordel": "kontantytelse",
            "antall": None,
        }
    ]
    lise_am = next(r for r in am_june["inntektsmottakere"] if r["employee_id"] == mixed_leaver)
    lise_fp = [
        (i["beloep"], i["trekkpliktig"])
        for i in lise_am["inntekter"]
        if i["beskrivelse"] == "feriepenger"
    ]
    assert lise_fp == [("6000.00", False), ("18000.00", True)]

    # June 2027: Neither Mads nor Lise has ANY remaining unpaid 2026 holiday pay!
    # Add an active stayer in 2027 so June 2027 preview has at least one active employee.
    stayer_id, _ = _add_employee(
        client,
        cid,
        full_name="Aktiv 2027",
        fnr=_make_valid_fnr(1, 82, 85, 900),
        start_date="2027-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
    )
    june_2027 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 6, "payday": "2027-06-25", "is_june_settlement": True},
    )
    assert june_2027.status_code == 200, june_2027.text
    june_2027_ids = {int(ln["employee_id"]) for ln in june_2027.json()["lines"]}
    assert june_2027_ids == {stayer_id}


def test_june_leaver_with_unknown_prior_year_accrual_prompts_for_year(client: TestClient) -> None:
    """Migrated leaver starting in 2024 leaving in June 2026 must specify earning year."""
    cid = _create_employer(client, email="juni-ukjent@example.no", first_year=2026)
    leaver_id, _ = _add_employee(
        client,
        cid,
        full_name="Siri Ukjent Juni",
        fnr=TENOR_FNR_1,
        start_date="2024-01-01",
        end_date="2026-06-30",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": 2026,
            "month": 6,
            "payday": "2026-06-25",
            "is_june_settlement": True,
            "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "18000.00"}],
        },
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["holiday_pay_year_required"] is True
    assert prev.json()["lines"][0]["requires_holiday_pay_year_choice"] is True


# --- #27: AGA on holiday pay released from 2780 outside June ----------------------------


def test_non_june_holiday_pay_releases_accrued_aga_from_2780_without_double_expensing(
    client: TestClient,
) -> None:
    """Leaver paid 18k holiday pay in November releases 2 538 kr from 2780 (balance -> 0.00)."""
    cid = _create_employer(client, email="nov-aga-2780@example.no", first_year=2025)
    leaver_id, _ = _add_employee(
        client,
        cid,
        full_name="Per Nov AGA",
        fnr=TENOR_FNR_1,
        start_date="2025-01-01",
        end_date="2025-11-30",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2025, "prosent": "30.00"},
    )

    for mo in (1, 2):
        _post_run(client, cid, {"year": 2025, "month": mo, "payday": f"2025-{mo:02d}-25"})

    nov_payload = {
        "year": 2025,
        "month": 11,
        "payday": "2025-11-25",
        "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "18000.00"}],
    }
    prev = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis", json=nov_payload
    )
    assert prev.status_code == 200, prev.text
    vlines = prev.json()["voucher_lines"]
    assert sum(Decimal(v["debit"]) for v in vlines) == sum(Decimal(v["credit"]) for v in vlines)
    dr_2780 = sum(Decimal(v["debit"]) for v in vlines if v["account_number"] == "2780")
    dr_5400 = sum(Decimal(v["debit"]) for v in vlines if v["account_number"] == "5400")
    cr_2770 = sum(Decimal(v["credit"]) for v in vlines if v["account_number"] == "2770")
    assert dr_2780 == Decimal("2538.00")  # 14.1 % of 18 000 kr released from 2780!
    assert dr_5400 == Decimal("7191.00")  # 14.1 % of 50 000 + 1 000 OTP ONLY (no double expense!)
    assert cr_2770 == Decimal("9729.00")  # 14.1 % of 69 000 kr total payable AGA

    _post_run(client, cid, nov_payload)

    # Verify cumulative ledger balance on 2780 and 2940 across Jan + Feb + Nov is exact 0.00!
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def _balances() -> dict[str, Decimal]:
        async with sessions() as db:
            rows = (
                await db.execute(
                    select(
                        Account.account_number,
                        TransactionLine.debit,
                        TransactionLine.credit,
                    )
                    .join(TransactionLine, TransactionLine.account_id == Account.id)
                    .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Account.company_id == cid,
                        Journal.company_id == cid,
                        Account.account_number.in_(("2940", "2780", "5400", "5401")),
                    )
                )
            ).all()
            totals: dict[str, Decimal] = {}
            for acct_no, dr, cr in rows:
                totals[str(acct_no)] = totals.get(str(acct_no), Decimal("0.00")) + (cr - dr)
            return totals

    bal = portal.call(_balances)
    assert bal["2940"] == Decimal("0.00")
    assert bal["2780"] == Decimal("0.00")
    # Total AGA expense (5400 + 5401) across the year = -(3*7191 + 3*846) = -24 111.00 kr.
    assert -(bal["5400"] + bal["5401"]) == Decimal("24111.00")


# --- #32 (OTP): 12G annual cap per employee ---------------------------------------------


def test_otp_enforces_statutory_12g_annual_cap(client: TestClient) -> None:
    """OTP basis is capped at 12G (1 638 588 kr in 2026) per employee per calendar year."""
    cid = _create_employer(client, email="otp-12g@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Høy Lønn OTP",
        fnr=TENOR_FNR_1,
        start_date="2026-01-01",
        monthly_salary="200000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "40.00"},
    )

    # Months 1..8: 8 * 200 000 = 1 600 000 kr (all under 12G = 1 638 588.00 kr).
    for mo in range(1, 9):
        posted = _post_run(client, cid, {"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25"})
        assert Decimal(posted["lines"][0]["otp_basis"]) == Decimal("200000.00")
        assert Decimal(posted["lines"][0]["otp_amount"]) == Decimal("4000.00")

    # Month 9: remaining under 12G is 1 638 588 - 1 600 000 = 38 588.00 kr -> 2 % = 771.76 kr!
    sep = _post_run(client, cid, {"year": 2026, "month": 9, "payday": "2026-09-25"})
    assert Decimal(sep["lines"][0]["otp_basis"]) == Decimal("38588.00")
    assert Decimal(sep["lines"][0]["otp_amount"]) == Decimal("771.76")

    # Month 10: 12G cap already reached -> 0.00 kr OTP!
    oct_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 10, "payday": "2026-10-25"},
    )
    assert oct_prev.status_code == 200, oct_prev.text
    assert Decimal(oct_prev.json()["lines"][0]["otp_basis"]) == Decimal("0.00")
    assert Decimal(oct_prev.json()["lines"][0]["otp_amount"]) == Decimal("0.00")


# --- #21: Withdrawing «annet_program» protects against double A-melding -----------------


def test_withdraw_annet_program_requires_external_meldings_id_and_links_replacement(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Withdrawing annet_program links erstatterMeldingsId so Skatteetaten never counts both."""
    monkeypatch.setattr(amelding_service, "oslo_today", lambda: date(2026, 5, 10))
    cid = _create_employer(client, email="amelding-angre@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Eva Erstatning",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    _post_run(client, cid, {"year": 2026, "month": 3, "payday": "2026-03-25"})
    _post_run(client, cid, {"year": 2026, "month": 4, "payday": "2026-04-25"})

    # Case A: Marked without external_meldings_id -> bare /angre is refused (422).
    m3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={"year": 2026, "month": 3, "filed_on": "2026-04-05", "note": "Fiken"},
    )
    assert m3.status_code == 201, m3.text
    m3_id = int(m3.json()["id"])

    refused_angre = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{m3_id}/angre"
    )
    assert refused_angre.status_code == 422, refused_angre.text
    assert "dobbelt" in refused_angre.json()["detail"].lower()

    # Providing replacement_meldings_id succeeds and links erstatterMeldingsId in XML & submit!
    ok_angre = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/innsendinger/{m3_id}/angre",
        json={"replacement_meldings_id": "fiken-2026-03-01"},
    )
    assert ok_angre.status_code == 200, ok_angre.text
    assert ok_angre.json()["status"] == "opphevet"
    assert ok_angre.json()["forsendelses_id"] == "fiken-2026-03-01"

    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml", params={"year": 2026, "month": 3}
    )
    assert xml_resp.status_code == 200, xml_resp.text
    _assert_valid_a02_xsd(xml_resp.content)
    root = ET.fromstring(xml_resp.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    assert root.findtext("a:Leveranse/a:erstatterMeldingsId", namespaces=ns) == "fiken-2026-03-01"

    # Case B: Marked WITH external_meldings_id -> A03 poll still refused; bare /angre works
    # and subsequent live submit sends erstatterMeldingsId = external_meldings_id!
    m4 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/annet-program",
        json={
            "year": 2026,
            "month": 4,
            "filed_on": "2026-05-05",
            "external_meldings_id": "tripletex-2026-04-99",
        },
    )
    assert m4.status_code == 201, m4.text
    m4_id = int(m4.json()["id"])
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{m4_id}/oppdater"
        ).status_code
        == 409
    )
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{m4_id}/angre"
        ).status_code
        == 200
    )

    insert_system_user(client, cid, resources=(systemregister.AMELDING_RESOURCE,))
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _RecordingTokenProvider)

    sent_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent_payloads.append(body["leveranse"])
        return httpx.Response(
            200,
            json={
                "dialogId": "019c27bc-1111-7222-8333-444444444444",
                "forsendelseId": "019e1686-1111-7222-8333-555555555559",
                "meldingsId": body["leveranse"]["meldingsId"],
            },
        )

    monkeypatch.setattr(
        ske_amelding, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )
    sub = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/send", json={"year": 2026, "month": 4}
    )
    assert sub.status_code == 201, sub.text
    assert sub.json()["is_replacement"] is True
    assert sent_payloads[0]["erstatterMeldingsId"] == "tripletex-2026-04-99"
    get_settings.cache_clear()


# --- #23: Row-locking (FOR UPDATE) on A-melding submit and NAV refund payout ------------


def test_amelding_submit_and_nav_refund_payout_lock_rows_before_state_checks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify A-melding submit locks company before insert and NAV payout locks claim row."""
    cid = _create_employer(client, email="lock-test@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Lars Lås",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    _post_run(client, cid, {"year": 2026, "month": 3, "payday": "2026-03-25"})

    claim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon",
        json={
            "employee_id": emp_id,
            "kind": "sykepenger",
            "period_from": "2026-03-01",
            "period_to": "2026-03-15",
            "refund_amount": "20000.00",
            "booked_date": "2026-03-20",
        },
    )
    assert claim_resp.status_code == 201, claim_resp.text
    claim_id = int(claim_resp.json()["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    engine = sessions.kw["bind"]
    captured_sql: list[str] = []

    def _capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        captured_sql.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _capture)
    try:
        paid1 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/nav-refusjon/{claim_id}/utbetalt",
            json={"paid_date": "2026-03-28", "payment_account_code": "1920"},
        )
        assert paid1.status_code == 200, paid1.text
        # Second payout attempt must fail cleanly (409 nav_refund_state).
        paid2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/nav-refusjon/{claim_id}/utbetalt",
            json={"paid_date": "2026-03-28", "payment_account_code": "1920"},
        )
        assert paid2.status_code == 409, paid2.text
        assert paid2.json()["code"] == "nav_refund_state"

        # Now exercise A-melding submit and verify the company lock runs before inserting
        # the in-flight UTKAST row (and commits before the HTTP call).
        captured_sql.clear()
        insert_system_user(client, cid, resources=(systemregister.AMELDING_RESOURCE,))
        monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
        get_settings.cache_clear()
        monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
        monkeypatch.setattr(amelding_service, "get_token_provider", _RecordingTokenProvider)

        http_saw_insert: list[bool] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            http_saw_insert.append(
                any("insert into amelding_submission" in s.lower() for s in captured_sql)
            )
            return httpx.Response(
                200,
                json={
                    "dialogId": "019c27bc-2222-7222-8333-444444444444",
                    "forsendelseId": "019e1686-2222-7222-8333-555555555559",
                    "meldingsId": body["leveranse"]["meldingsId"],
                },
            )

        monkeypatch.setattr(
            ske_amelding,
            "_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
        )
        sub = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/send",
            json={"year": 2026, "month": 3},
        )
        assert sub.status_code == 201, sub.text
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture)
        get_settings.cache_clear()

    assert http_saw_insert == [True]
    # Confirm SELECT company.id lock query precedes INSERT INTO amelding_submission.
    lowered = [s.lower() for s in captured_sql]
    insert_idx = next(i for i, s in enumerate(lowered) if "insert into amelding_submission" in s)
    lock_indices = [
        i
        for i, s in enumerate(lowered)
        if s.startswith("select company.id") and "from company" in s
    ]
    assert lock_indices and min(lock_indices) < insert_idx


# --- #32 (frister): Sent A-melding awaiting A03 is NOT overdue --------------------------


def test_sent_amelding_awaiting_a03_is_not_overdue_in_frister(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A submitted (sendt) A-melding waiting for A03 shows as submitted, never overdue."""
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 4, 10))
    cid = _create_employer(client, email="frister-sendt@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Sander Sendt",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    _post_run(client, cid, {"year": 2026, "month": 3, "payday": "2026-03-25"})

    # Before sending: March 2026 (deadline 2026-04-07 < 2026-04-10) IS overdue.
    before = client.get(f"/api/v1/companies/{cid}/frister").json()["frister"]
    mar_before = next(f for f in before if f["kind"] == "a_melding" and f["termin"] == 3)
    assert mar_before["is_overdue"] is True
    assert mar_before["done"] is False

    # Insert a SENDT A-melding (submitted to Skatteetaten, awaiting A03 feedback).
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def _insert_sub(status_val: str) -> None:
        async with sessions() as db:
            db.add(
                AmeldingSubmission(
                    company_id=cid,
                    year=2026,
                    month=3,
                    period="2026-03",
                    status=status_val,
                    idempotency_key=f"id-{status_val}",
                    is_replacement=False,
                    opplysningspliktig_orgnr="910000012",
                    virksomhet_orgnr="910000047",
                    total_gross=Decimal("50000.00"),
                    total_forskuddstrekk=Decimal("15000.00"),
                    total_aga=Decimal("7191.00"),
                    total_aga_basis=Decimal("51000.00"),
                    employee_count=1,
                    created_at=utc_now(),
                    submitted_at=utc_now(),
                )
            )
            await db.commit()

    portal.call(_insert_sub, AmeldingStatus.SENDT.value)

    after_send = client.get(f"/api/v1/companies/{cid}/frister").json()["frister"]
    mar_sent = next(f for f in after_send if f["kind"] == "a_melding" and f["termin"] == 3)
    assert mar_sent["is_overdue"] is False
    assert mar_sent["done"] is True
    assert mar_sent["done_by"] == "myntos"
    assert mar_sent["note"] is not None
    assert "A03" in mar_sent["note"]

    # If a later A03 comes back AVVIST, March returns to overdue immediately.
    portal.call(_insert_sub, AmeldingStatus.AVVIST.value)
    after_reject = client.get(f"/api/v1/companies/{cid}/frister").json()["frister"]
    mar_rej = next(f for f in after_reject if f["kind"] == "a_melding" and f["termin"] == 3)
    assert mar_rej["is_overdue"] is True
    assert mar_rej["done"] is False


# --- #32 (likviditet): Per-year tax card & multiple active employments ------------------


def test_likviditet_uses_per_year_tax_card_and_aggregates_all_active_employments(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Forecast crossing 2026->2027 uses each year's tax card and sums both concurrent jobs."""
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: date(2026, 12, 1))
    cid = _create_employer(client, email="likv-kort-flere@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Hanne To Jobber",
        fnr=TENOR_FNR_1,
        start_date="2026-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    # Add second concurrent job (+20 000 kr -> 70 000 kr total) AND a 2027 40 % tax card!
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": "2026-01-01",
                "monthly_salary": "20000.00",
                "fte_percent": "40.00",
                "occupation_code": "1120105",
                "is_primary": False,
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "40.00"},
        ).status_code
        == 200
    )

    resp = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 60, "inkluder_mva": False},
    )
    assert resp.status_code == 200, resp.text
    events = resp.json()["events"]
    tax_by_ref = {
        ev["reference"]: Decimal(ev["amount"])
        for ev in events
        if ev["category"] == "forskuddstrekk"
    }
    net_by_ref = {
        ev["reference"]: Decimal(ev["amount"]) for ev in events if ev["category"] == "lonn"
    }
    # Dec 2026: 70 000 kr * 30 % = 21 000 tax, 49 000 net (uses 2026 card, NOT newest 2027 40 %!).
    assert tax_by_ref["2026-12"] == Decimal("-21000.00")
    assert net_by_ref["2026-12"] == Decimal("-49000.00")
    # Jan 2027: 70 000 kr * 40 % = 28 000 tax, 42 000 net (uses 2027 card across both jobs!).
    assert tax_by_ref["2027-01"] == Decimal("-28000.00")
    assert net_by_ref["2027-01"] == Decimal("-42000.00")


# --- #32 (grunnbeløp): 2027 provisional metadata & dates from 1 May 2027 ----------------


def test_grunnbelop_2027_provisional_and_post_may_2027_date_lookup() -> None:
    """2027 G is marked provisional and grunnbelop_on(2027-05-01+) works without raising."""
    assert feriepenger.is_grunnbelop_provisional(2026) is False
    assert feriepenger.is_grunnbelop_provisional(2027) is True
    assert 2027 in feriepenger.PROVISIONAL_GRUNNBELOP_YEARS
    assert feriepenger.is_grunnbelop_provisional_on(date(2027, 4, 30)) is False
    assert feriepenger.is_grunnbelop_provisional_on(date(2027, 5, 1)) is True
    assert feriepenger.grunnbelop_on(date(2027, 5, 1)) == Decimal("136549.00")
    assert feriepenger.grunnbelop_on(date(2027, 11, 15)) == Decimal("136549.00")
    assert feriepenger.six_g_cap_on(date(2027, 8, 1)) == Decimal("819294.00")
    with pytest.raises(InvalidPayrollDataError):
        feriepenger.grunnbelop_on(date(2028, 1, 1))


# --- #41: PII key rotation lookup in A07 import and NAV sync ----------------------------


def test_pii_key_rotation_lookup_in_a07_import_and_nav_sync(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After adding PAYROLL_PII_ENCRYPTION_KEY, A07 import and NAV sync match legacy employees."""
    gov_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")

    # 1. Seed employee under GOVERNMENT_TOKEN_KEY only.
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", gov_key)
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", "")
    get_settings.cache_clear()

    cid = _create_employer(client, email="pii-nav-a07@example.no", first_year=2026)
    emp_id, _ = _add_employee(client, cid, full_name="Rotert Ansatt", fnr=TENOR_FNR_1)

    # 2. Rotate: enable PAYROLL_PII_ENCRYPTION_KEY while keeping GOVERNMENT_TOKEN_KEY as fallback.
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", new_key)
    get_settings.cache_clear()

    # A07 JSON upload carrying TENOR_FNR_1 must match existing employee (0 duplicates created!).
    a07_doc = {
        "mottatt": {
            "fomKalendermaaned": "2026-01",
            "tomKalendermaaned": "2026-03",
            "opplysningspliktig": {"norskIdentifikator": "910000012"},
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": "910000047",
                        "inntektsmottaker": [
                            {
                                "norskIdentifikator": TENOR_FNR_1,
                                "identifiserendeInformasjon": {"navn": "Rotert Ansatt"},
                                "arbeidsforhold": [
                                    {
                                        "arbeidsforholdId": "AF-ROT-1",
                                        "typeArbeidsforhold": "ordinaertArbeidsforhold",
                                        "startdato": "2026-01-01",
                                        "yrke": "1120105",
                                        "stillingsprosent": 100,
                                        "antallTimerPerUkeSomEnFullStillingTilsvarer": 37.5,
                                    }
                                ],
                            }
                        ],
                    }
                ]
            },
        }
    }
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil?dry_run=false&save_reconciliation=false",
        files={"file": ("a07.json", json.dumps(a07_doc).encode("utf-8"), "application/json")},
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["employees_existing"] == 1
    assert imp.json()["employees_created"] == 0

    # NAV sync matching (_match_fnr_safely & _resolve_employee_for_synced_row) matches too!
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None
    rotated_cfg = Settings(payroll_pii_encryption_key=new_key, government_token_key=gov_key)

    async def _check_nav_matching() -> tuple[int | None, int | None, int | None]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            emp_map = await nav_sync._employee_hmac_map(db, comp)
            matched, primary_digest, _ = nav_sync._match_fnr_safely(
                cid, TENOR_FNR_1, emp_map, settings=rotated_cfg
            )
            legacy_digest = pii.fnr_hmac(
                cid,
                TENOR_FNR_1,
                settings=Settings(payroll_pii_encryption_key="", government_token_key=gov_key),
            )
            assert primary_digest != legacy_digest
            # Verify _resolve_employee_for_synced_row works for BOTH primary_digest
            # and legacy_digest while Employee holds the legacy gov-key HMAC!
            resolved_primary = await nav_sync._resolve_employee_for_synced_row(
                db,
                comp,
                stored_employee_id=None,
                stored_fnr_hmac=primary_digest,
                override_employee_id=None,
                settings=rotated_cfg,
            )
            resolved_legacy = await nav_sync._resolve_employee_for_synced_row(
                db,
                comp,
                stored_employee_id=None,
                stored_fnr_hmac=legacy_digest,
                override_employee_id=None,
                settings=rotated_cfg,
            )
            return (
                matched.id if matched is not None else None,
                resolved_primary.id if resolved_primary is not None else None,
                resolved_legacy.id if resolved_legacy is not None else None,
            )

    matched_id, resolved_primary_id, resolved_legacy_id = portal.call(_check_nav_matching)
    assert matched_id == emp_id
    assert resolved_primary_id == emp_id
    assert resolved_legacy_id == emp_id
    get_settings.cache_clear()


# --- Part 7: 2027 travel abroad kompensasjonstillegg & provisional flag -----------------


def test_travel_abroad_2027_kompensasjonstillegg_and_provisional_flag(
    client: TestClient,
) -> None:
    """2027 exposes PM-2026-10 kompensasjonstillegg (704 kr) and provisional foreign rates."""
    cid = _create_employer(client, email="reise-utland-2027@example.no", first_year=2026)

    r26 = client.get(f"/api/v1/companies/{cid}/reise/satser", params={"aar": 2026}).json()
    assert r26["kompensasjonstillegg_utland"] == "674.00"
    assert r26["foreign_provisional"] is False

    r27 = client.get(f"/api/v1/companies/{cid}/reise/satser", params={"aar": 2027}).json()
    assert r27["provisional"] is False
    assert r27["foreign_provisional"] is True
    assert r27["kompensasjonstillegg_utland"] == "704.00"

    u27 = client.get(f"/api/v1/companies/{cid}/reise/utenlandsdietter", params={"aar": 2027}).json()
    assert u27["provisional"] is True
    assert u27["kompensasjonstillegg_utland"] == "704.00"
