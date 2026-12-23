"""Regression tests for 23 December 2026 review fixes across payroll, travel, A-melding,
deadlines, employee portal project access, and PII key migration.

Covers review items #2, #3, #4, #8, #10, #11, #12, #13, #14, #22e, Section 7
(June ferietrekk reminder, negative net pay warning, unfiled A-melding deadline
visibility, Ansattportal restricted project check), and Section 8 (pii.py
fallback decryption + reencrypt_employee_pii).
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
from sqlalchemy import select, update

from myntos.amelding import service as amelding_service
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.api.v1 import frister as frister_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import Settings, get_settings
from myntos.domain.lonn import pii, skattetrekk
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employee, PayrollRunLine
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.reise import rates as reise_rates
from myntos.domain.reise.rates import DiettType, RateScheme
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from tests.conftest import PASSWORD, insert_system_user, join_company, register, write
from tests.test_amelding import TENOR_FNR_1, TENOR_FNR_2, _assert_valid_a02_xsd
from tests.test_amelding_api_v1 import _RecordingTokenProvider


@pytest.fixture(autouse=True)
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _login(client: TestClient, email: str) -> None:
    resp = write(client, "POST", "/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text


def _create_employer(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    name: str = "Desember Revisjon AS",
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
    salary_type: str = "fastloenn",
    birth_date: str | None = None,
    card: dict[str, Any] | None = None,
) -> tuple[int, int]:
    emp_payload: dict[str, Any] = {"full_name": full_name, "fnr": fnr}
    if birth_date is not None:
        emp_payload["birth_date"] = birth_date
    emp = write(client, "POST", f"/api/v1/companies/{cid}/lonn/ansatte", json=emp_payload)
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
        "salary_type": salary_type,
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


# --- #2: 2027 State travel rates (PM-2026-11) & provisional 2027 foreign rates ---------


def test_2027_state_travel_rates_pm_2026_11_and_foreign_provisional(client: TestClient) -> None:
    """2027 domestic state rates match PM-2026-11 while foreign 2027 rates stay provisional."""
    t2027 = reise_rates.rates_for_year(2027)
    assert t2027.provisional is False
    assert t2027.foreign_provisional is True
    assert t2027.km_tax_free == Decimal("3.50")
    assert t2027.km_statens == Decimal("5.71")
    assert t2027.km_excess == Decimal("2.21")
    assert t2027.diett[DiettType.OVER_HOTELL].tax_free == Decimal("712.00")
    assert t2027.diett[DiettType.OVER_HOTELL].statens == Decimal("1080.00")
    assert t2027.diett[DiettType.OVER_HOTELL].excess == Decimal("368.00")
    assert t2027.diett[DiettType.DAG_OVER_12].tax_free == Decimal("400.00")
    assert t2027.diett[DiettType.DAG_OVER_12].statens == Decimal("782.00")
    assert t2027.diett[DiettType.DAG_OVER_12].excess == Decimal("382.00")
    assert t2027.diett[DiettType.DAG_6_12].tax_free == Decimal("200.00")
    assert t2027.diett[DiettType.DAG_6_12].statens == Decimal("422.00")
    assert t2027.diett[DiettType.DAG_6_12].excess == Decimal("222.00")

    km_split = reise_rates.calculate_kjoring(
        t2027, km=Decimal("100.00"), scheme=RateScheme.STATENS_SATS
    )
    assert km_split.total == Decimal("571.00")
    assert km_split.tax_free == Decimal("350.00")
    assert km_split.taxable == Decimal("221.00")

    cid = _create_employer(client, email="reise-2027@example.no")
    satser = client.get(f"/api/v1/companies/{cid}/reise/satser", params={"aar": 2027})
    assert satser.status_code == 200, satser.text
    sbody = satser.json()
    assert sbody["provisional"] is False
    assert sbody["foreign_provisional"] is True
    assert sbody["km_statens"] == "5.71"
    assert sbody["km_tax_free"] == "3.50"
    by_code = {d["code"]: d for d in sbody["diett"]}
    assert by_code["over_hotell"]["statens"] == "1080.00"
    assert by_code["dag_over_12"]["statens"] == "782.00"
    assert by_code["dag_6_12"]["statens"] == "422.00"

    utland_2027 = client.get(
        f"/api/v1/companies/{cid}/reise/utenlandsdietter", params={"aar": 2027}
    )
    assert utland_2027.status_code == 200, utland_2027.text
    assert utland_2027.json()["provisional"] is True
    utland_2026 = client.get(
        f"/api/v1/companies/{cid}/reise/utenlandsdietter", params={"aar": 2026}
    )
    assert utland_2026.status_code == 200
    assert utland_2026.json()["provisional"] is False


# --- #3 & #8: Per-year tax cards & 2027 frikort resets used amount ----------------------


def test_per_year_tax_cards_preserve_december_2026_after_registering_2027_card(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registering a 2027 card in Dec 2026 keeps the 2026 card intact for December payroll."""
    cid = _create_employer(client, email="skattekort-aar@example.no")
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Kari Skattekort",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "tabellkort", "year": 2026, "tabellnummer": "8000"},
    )

    # Preview Dec 2026 before adding 2027 card -> normal 2026 tabell 8000 deduction (not 50 %).
    dec_before = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert dec_before.status_code == 200, dec_before.text
    expected_2026_tax = Decimal(dec_before.json()["lines"][0]["forskuddstrekk"])
    assert expected_2026_tax != Decimal("25000.00")
    assert expected_2026_tax > Decimal("10000.00")

    # Register 2027 tax card manually (prosentkort 35 %) -> must NOT overwrite 2026 card!
    r_2027 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "35.00"},
    )
    assert r_2027.status_code == 200, r_2027.text
    emp_body = r_2027.json()
    assert emp_body["skattekort_year"] == 2027
    assert [tc["year"] for tc in emp_body["tax_cards"]] == [2026, 2027]

    # December 2026 STILL deducts the exact 2026 tabell 8000 amount with zero tax-card warnings!
    dec_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert dec_after.status_code == 200, dec_after.text
    assert Decimal(dec_after.json()["lines"][0]["forskuddstrekk"]) == expected_2026_tax
    assert dec_after.json()["lines"][0]["skattekort_type"] == "tabellkort"
    assert not any("skattekort" in w.lower() for w in dec_after.json()["warnings"])

    # January 2027 uses the 2027 prosentkort (35 % of 50 000 = 17 500 kr)!
    jan_2027 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert jan_2027.status_code == 200, jan_2027.text
    assert Decimal(jan_2027.json()["lines"][0]["forskuddstrekk"]) == Decimal("17500.00")
    assert jan_2027.json()["lines"][0]["skattekort_type"] == "prosentkort"

    # Electronic fetch of a 2027 card also preserves the 2026 card untouched.
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))
    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _cfg=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _RecordingTokenProvider)

    async def _fake_fetch(*_args: Any, **_kwargs: Any) -> list[ske_skattekort.FetchedTaxCard]:
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                year=2027,
                skattekort_type=SkattekortType.PROSENTKORT,
                tabellnummer=None,
                prosent=Decimal("28.00"),
                frikort_belop=None,
                identifikator="ske-2027-1",
                resultat="skattekortopplysningerOK",
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _fake_fetch)
    fetched = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/skattekort/hent", json={"year": 2027}
    )
    assert fetched.status_code == 200, fetched.text

    dec_still_2026 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert Decimal(dec_still_2026.json()["lines"][0]["forskuddstrekk"]) == expected_2026_tax
    jan_updated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert Decimal(jan_updated.json()["lines"][0]["forskuddstrekk"]) == Decimal("14000.00")


def test_new_frikort_for_2027_resets_frikort_brukt_to_zero(client: TestClient) -> None:
    """Registering a 2027 frikort after using 95 000 kr in 2026 resets 2027 used amount to 0."""
    cid = _create_employer(client, email="frikort-reset@example.no")
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Student Frikort",
        fnr=TENOR_FNR_1,
        monthly_salary="10000.00",
        card={
            "skattekort_type": "frikort",
            "year": 2026,
            "frikort_belop": "100000.00",
            "frikort_brukt": "95000.00",
        },
    )

    # In 2026: 5 000 kr left on frikort -> 10 000 kr salary has 5 000 kr excess -> 2 500 kr tax.
    dec_2026 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert Decimal(dec_2026.json()["lines"][0]["forskuddstrekk"]) == Decimal("2500.00")

    # Register 2027 frikort WITHOUT passing frikort_brukt -> 2027 MUST start at 0.00 kr used!
    r_2027 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "frikort", "year": 2027, "frikort_belop": "100000.00"},
    )
    assert r_2027.status_code == 200, r_2027.text
    assert r_2027.json()["skattekort_frikort_brukt"] == "0.00"
    cards_by_yr = {tc["year"]: tc for tc in r_2027.json()["tax_cards"]}
    assert cards_by_yr[2026]["skattekort_frikort_brukt"] == "95000.00"
    assert cards_by_yr[2027]["skattekort_frikort_brukt"] == "0.00"

    # January 2027 deducts 0.00 kr (NOT 2 500 kr), while Dec 2026 still deducts 2 500 kr!
    jan_2027 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert Decimal(jan_2027.json()["lines"][0]["forskuddstrekk"]) == Decimal("0.00")
    dec_2026_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert Decimal(dec_2026_again.json()["lines"][0]["forskuddstrekk"]) == Decimal("2500.00")


# --- #4: Notice for 1967-born employees missing +2.3 % feriepenger accrual --------------


def test_1967_born_employee_underaccrued_feriepenger_notice_and_resolution(
    client: TestClient,
) -> None:
    """Under-accrued 59-year-old triggers catch-up notice until Etterberegn feriepenger is run."""
    cid = _create_employer(client, email="ferie1967@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Berit Født 1967",
        fnr=TENOR_FNR_1,
        start_date="2026-01-01",
        birth_date="1967-06-15",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )

    # Post Jan..Nov 2026, then simulate pre-fix 12.0 % accrual on those lines (missing 12 650 kr).
    run_ids: list[int] = []
    for mo in range(1, 12):
        d = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25"},
        )
        assert d.status_code == 201, d.text
        rid = int(d.json()["id"])
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{rid}/bokfor"
            ).status_code
            == 200
        )
        run_ids.append(rid)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def _downgrade_to_old_rule() -> None:
        async with sessions() as db:
            await db.execute(
                update(PayrollRunLine)
                .where(
                    PayrollRunLine.company_id == cid,
                    PayrollRunLine.employee_id == emp_id,
                    PayrollRunLine.payroll_run_id.in_(run_ids),
                )
                .values(
                    feriepenger_rate=Decimal("0.1200"),
                    feriepenger_accrued=Decimal("6000.00"),
                    aga_feriepenger_accrued=Decimal("846.00"),
                )
            )
            await db.commit()

    portal.call(_downgrade_to_old_rule)

    # 1. Payroll preview warns with exact missing 12 650.00 kr and points to Etterberegn!
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert prev.status_code == 200, prev.text
    assert any(
        "Berit Født 1967" in w and "12650.00" in w and "Etterberegn feriepenger for året" in w
        for w in prev.json()["warnings"]
    )

    # 2. Feriepenger adjustment preview ALSO surfaces the catch-up notice and finds 12 650.00 kr.
    fp_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/feriepenger-justering/forhandsvis",
        json={"year": 2026, "entry_date": "2026-12-20"},
    )
    assert fp_prev.status_code == 200, fp_prev.text
    assert Decimal(fp_prev.json()["total_feriepenger_delta"]) == Decimal("12650.00")
    assert any(
        "Berit Født 1967" in w and "Etterberegn feriepenger for året" in w
        for w in fp_prev.json()["warnings"]
    )

    # 3. Settings overview also surfaces the catch-up warning.
    settings_resp = client.get(f"/api/v1/companies/{cid}/lonn/innstillinger")
    assert settings_resp.status_code == 200, settings_resp.text
    assert any(
        "Berit Født 1967" in w and "12650.00" in w
        for w in settings_resp.json()["feriepenger_catchup_warnings"]
    )

    # 4. Run Etterberegn feriepenger for året -> warning vanishes immediately!
    adj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/feriepenger-justering",
        json={"year": 2026, "entry_date": "2026-12-20"},
    )
    assert adj.status_code == 201, adj.text
    prev_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 12, "payday": "2026-12-20"},
    )
    assert not any("Etterberegn feriepenger for året" in w for w in prev_after.json()["warnings"])


# --- #10: Updating employment salary_type persists and flows into A-melding -------------


def test_update_employment_salary_type_persists_and_flows_to_amelding(client: TestClient) -> None:
    """PATCH /lonn/arbeidsforhold/{id} persists salary_type & updates A-melding avloenningstype."""
    cid = _create_employer(client, email="timeloenn-patch@example.no", first_year=2026)
    _emp_id, af_id = _add_employee(
        client,
        cid,
        full_name="Tove Timeansatt",
        fnr=TENOR_FNR_1,
        monthly_salary="0.00",
        salary_type="fastloenn",
    )

    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"salary_type": "timeloenn"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["salary_type"] == "timeloenn"
    assert patched.json()["remuneration_type"] == "timeloenn"

    # A-melding preview and canonical A02 XML report avloenningstype = timeloenn.
    prev = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis", params={"year": 2026, "month": 3}
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["inntektsmottakere"][0]["arbeidsforhold"][0]["remuneration_type"] == (
        "timeloenn"
    )
    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml", params={"year": 2026, "month": 3}
    )
    assert xml_resp.status_code == 200, xml_resp.text
    _assert_valid_a02_xsd(xml_resp.content)
    assert b"<avloenningstype>timeloenn</avloenningstype>" in xml_resp.content


# --- #11: A-melding commits row before HTTP so lost response retries as replacement -----


def test_amelding_lost_response_persists_trace_and_retries_as_replacement(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Skatteetaten response is lost, first meldingsId is persisted and retry replaces it."""
    cid = _create_employer(client, email="amelding-timeout@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Ola Melding",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    d = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": 2026, "month": 3, "payday": "2026-03-25"},
    )
    assert d.status_code == 201
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d.json()['id']}/bokfor"
        ).status_code
        == 200
    )

    insert_system_user(client, cid, resources=(systemregister.AMELDING_RESOURCE,))
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _RecordingTokenProvider)

    attempts: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        lev = body["leveranse"]
        attempts.append(
            {
                "meldingsId": lev.get("meldingsId"),
                "erstatterMeldingsId": lev.get("erstatterMeldingsId"),
            }
        )
        if len(attempts) == 1:
            # First attempt: Skatteetaten received the request, but the HTTP response timed out!
            raise httpx.ReadTimeout("simulated lost response")
        return httpx.Response(
            200,
            json={
                "dialogId": "019c27bc-1111-7222-8333-444444444444",
                "forsendelseId": "019e1686-1111-7222-8333-555555555559",
                "meldingsId": lev.get("meldingsId"),
            },
        )

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # Attempt 1 fails with 502 due to lost response, leaving a persisted trace in DB.
    r1 = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/send", json={"year": 2026, "month": 3}
    )
    assert r1.status_code == 502, r1.text
    overview = client.get(f"/api/v1/companies/{cid}/amelding", params={"year": 2026}).json()
    assert len(overview["submissions"]) == 1
    first_sub = overview["submissions"][0]
    assert first_sub["status"] == "feilet"
    assert first_sub["submitted_at"] is not None
    assert first_sub["idempotency_key"] == attempts[0]["meldingsId"]

    # Attempt 2 MUST go in as a replacement referencing Attempt 1's meldingsId!
    r2 = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/send", json={"year": 2026, "month": 3}
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["is_replacement"] is True
    assert len(attempts) == 2
    assert attempts[0]["erstatterMeldingsId"] is None
    assert attempts[1]["erstatterMeldingsId"] == attempts[0]["meldingsId"]
    get_settings.cache_clear()


# --- #12 & #13: Leaver holiday pay not double-paid + same-year holiday pay taxed --------


def test_leaver_november_holiday_pay_is_taxed_reported_taxable_and_not_paid_again_in_june(
    client: TestClient,
) -> None:
    """Sluttoppgjør holiday pay in earning year is taxed, taxable in A-melding, and 0 in June."""
    # Pure unit check on skattetrekk.compute_withholding for same-year taxable_holiday_pay.
    res_tabell = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        taxable_holiday_pay=Decimal("18000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000", prosent=Decimal("34.00")),
        year=2026,
    )
    res_no_hp = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000", prosent=Decimal("34.00")),
        year=2026,
    )
    assert res_tabell.amount == res_no_hp.amount + Decimal("6120.00")  # 34 % of 18 000 kr

    cid = _create_employer(client, email="sluttoppgjor-ferie@example.no", first_year=2025)
    leaver_id, _ = _add_employee(
        client,
        cid,
        full_name="Per Sluttet Nov",
        fnr=TENOR_FNR_1,
        start_date="2025-01-01",
        end_date="2025-11-30",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2025, "prosent": "30.00"},
    )
    stayer_id, _ = _add_employee(
        client,
        cid,
        full_name="Kari Blir",
        fnr=TENOR_FNR_2,
        start_date="2025-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2025, "prosent": "30.00"},
    )
    # Give both employees 2026 tax cards too for June 2026.
    for eid in (leaver_id, stayer_id):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
            ).status_code
            == 200
        )

    # Post Jan and Feb 2025 (each accrues 6 000 kr -> 12 000 kr each).
    for mo in (1, 2):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={"year": 2025, "month": mo, "payday": f"2025-{mo:02d}-25"},
        )
        assert r.status_code == 201
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{r.json()['id']}/bokfor"
            ).status_code
            == 200
        )

    # November 2025: Per leaves and gets 18 000 kr earned in 2025 (Jan+Feb+Nov = 3 * 6 000 kr).
    nov_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2025,
            "month": 11,
            "payday": "2025-11-25",
            "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "18000.00"}],
        },
    )
    assert nov_draft.status_code == 201, nov_draft.text
    nov_post = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{nov_draft.json()['id']}/bokfor"
    )
    assert nov_post.status_code == 200, nov_post.text
    nov_lines = {int(ln["employee_id"]): ln for ln in nov_post.json()["lines"]}
    # #13: Same-year holiday pay (18 000 kr) is taxed at 30 % -> (50k + 18k) * 30 % = 20 400!
    assert nov_lines[leaver_id]["forskuddstrekk"] == "20400.00"
    assert nov_lines[stayer_id]["forskuddstrekk"] == "15000.00"

    # #13: November 2025 A-melding MUST report Per's 18 000 kr feriepenger as trekkpliktig=True!
    am_prev = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis", params={"year": 2025, "month": 11}
    )
    assert am_prev.status_code == 200, am_prev.text
    per_am = next(r for r in am_prev.json()["inntektsmottakere"] if r["employee_id"] == leaver_id)
    fp_items = [inc for inc in per_am["inntekter"] if inc["beskrivelse"] == "feriepenger"]
    assert len(fp_items) == 1
    assert fp_items[0]["beloep"] == "18000.00"
    assert fp_items[0]["trekkpliktig"] is True
    am_xml = client.get(f"/api/v1/companies/{cid}/amelding/xml", params={"year": 2025, "month": 11})
    assert am_xml.status_code == 200, am_xml.text
    _assert_valid_a02_xsd(am_xml.content)

    # #12: June 2026 MUST NOT pay Per's 18 000 kr holiday pay a second time, while Kari gets hers!
    june_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": 2026,
            "month": 6,
            "payday": "2026-06-25",
            "is_june_settlement": True,
        },
    )
    assert june_prev.status_code == 200, june_prev.text
    june_lines = {int(ln["employee_id"]): ln for ln in june_prev.json()["lines"]}
    assert leaver_id not in june_lines  # Already settled in Nov 2025 -> 0 kr owed!
    assert june_lines[stayer_id]["holiday_pay_payout"] == "18000.00"
    # No false "missing holiday pay" warning for Per since Myntos knows it was paid in Nov 2025.
    assert not any("Per Sluttet Nov" in w for w in june_prev.json()["warnings"])
    # Section 7 reminder: Kari gets holiday pay + full salary with 0 vacation_deduction -> warned!
    assert any("Kari Blir" in w and "uten ferietrekk" in w for w in june_prev.json()["warnings"])

    # Even manually forcing holiday_pay_payout=18 000 for Per in a June draft is refused on /bokfor!
    forced_june = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": 2026,
            "month": 6,
            "payday": "2026-06-25",
            "is_june_settlement": True,
            "overrides": [{"employee_id": leaver_id, "holiday_pay_payout": "18000.00"}],
        },
    )
    assert forced_june.status_code == 201, forced_june.text
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{forced_june.json()['id']}/bokfor",
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "payroll_run_conflict"


# --- #14: Mid-month job change & two concurrent employments -----------------------------


def test_mid_month_job_change_and_concurrent_employments_sum_salaries(client: TestClient) -> None:
    """Mid-month raise (50k -> 60k on 16 Nov) pays 55k; two concurrent jobs (50k + 20k) pay 70k."""
    cid = _create_employer(client, email="flere-stillinger@example.no", first_year=2026)

    # Employee 1: 50 000 kr through 15 Nov, then 60 000 kr from 16 Nov (25k + 30k = 55k).
    emp1, _ = _add_employee(
        client,
        cid,
        full_name="Mads Jobbskifte",
        fnr=TENOR_FNR_1,
        start_date="2026-01-01",
        end_date="2026-11-15",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    af1_new = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp1}/arbeidsforhold",
        json={
            "start_date": "2026-11-16",
            "monthly_salary": "60000.00",
            "occupation_code": "1120105",
            "is_primary": True,
        },
    )
    assert af1_new.status_code == 201, af1_new.text

    # Employee 2: two concurrent full-month jobs at 50 000 kr + 20 000 kr = 70 000 kr.
    emp2, _ = _add_employee(
        client,
        cid,
        full_name="Silje To Stillinger",
        fnr=TENOR_FNR_2,
        start_date="2026-01-01",
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    af2_second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp2}/arbeidsforhold",
        json={
            "start_date": "2026-01-01",
            "monthly_salary": "20000.00",
            "fte_percent": "40.00",
            "occupation_code": "1120105",
            "is_primary": False,
        },
    )
    assert af2_second.status_code == 201, af2_second.text

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 11, "payday": "2026-11-25"},
    )
    assert prev.status_code == 200, prev.text
    lines = {int(ln["employee_id"]): ln for ln in prev.json()["lines"]}
    assert Decimal(lines[emp1]["base_salary"]) == Decimal("55000.00")
    assert Decimal(lines[emp2]["base_salary"]) == Decimal("70000.00")
    assert Decimal(prev.json()["total_gross"]) == Decimal("125000.00")


# --- #22e: Tax-free travel paid directly outside payroll reaches A-melding --------------


def test_direct_paid_tax_free_travel_claim_reaches_amelding_xml(client: TestClient) -> None:
    """Tax-free mileage & diett paid via /reise/{id}/utbetal appears in A-melding & A02 XML."""
    cid = _create_employer(client, email="reise-amelding@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Nora Reisende",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )

    # Create, approve, book, and pay out a tax-free travel claim outside payroll in March 2026.
    claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Nora Reisende",
            "employee_id": emp_id,
            "title": "Kundebesøk Bergen",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-03-10",
                    "description": "Oslo - Drammen tur/retur",
                    "from_place": "Oslo",
                    "to_place": "Drammen",
                    "km": "100.00",
                },
                {
                    "item_kind": "diett",
                    "occurred_on": "2026-03-10",
                    "description": "Overnatting hotell",
                    "diett_type": "over_hotell",
                    "quantity": 1,
                },
            ],
        },
    )
    assert claim.status_code == 201, claim.text
    claim_id = int(claim.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
            json={"posting_date": "2026-03-12"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/utbetal",
            json={"paid_on": "2026-03-18", "payment_method": "bank"},
        ).status_code
        == 200
    )

    prev = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis", params={"year": 2026, "month": 3}
    )
    assert prev.status_code == 200, prev.text
    nora = next(r for r in prev.json()["inntektsmottakere"] if r["employee_id"] == emp_id)
    by_desc = {inc["beskrivelse"]: inc for inc in nora["inntekter"]}
    assert by_desc["kilometergodtgjoerelseBil"]["beloep"] == "350.00"
    assert by_desc["kilometergodtgjoerelseBil"]["antall"] == "100.00"
    assert by_desc["kilometergodtgjoerelseBil"]["fordel"] == "utgiftsgodtgjoerelse"
    assert by_desc["kilometergodtgjoerelseBil"]["trekkpliktig"] is False
    assert by_desc["reiseKostMedOvernatting"]["beloep"] == "693.00"
    assert by_desc["reiseKostMedOvernatting"]["trekkpliktig"] is False

    xml_resp = client.get(
        f"/api/v1/companies/{cid}/amelding/xml", params={"year": 2026, "month": 3}
    )
    assert xml_resp.status_code == 200, xml_resp.text
    _assert_valid_a02_xsd(xml_resp.content)
    root = ET.fromstring(xml_resp.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    descs = [el.text for el in root.findall(".//a:loennsinntekt/a:beskrivelse", namespaces=ns)]
    assert "kilometergodtgjoerelseBil" in descs
    assert "reiseKostMedOvernatting" in descs


# --- Section 7: Negative net pay warning, Frister, and Ansattportal project access ------


def test_negative_net_salary_warns_on_preview_and_posting(client: TestClient) -> None:
    """Negative net salary emits a clear Norwegian warning on both preview and posting."""
    cid = _create_employer(client, email="neg-netto@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Henrik Negativ",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    payload = {
        "year": 2026,
        "month": 6,
        "payday": "2026-06-25",
        "is_june_settlement": True,
        "overrides": [
            {
                "employee_id": emp_id,
                "base_salary": "50000.00",
                "vacation_deduction": "54000.00",
                "holiday_pay_payout": "0.00",
            }
        ],
    }

    prev = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis", json=payload
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["lines"][0]["net_pay"] == "-4000.00"
    assert any(
        "Henrik Negativ" in w and "negativ nettolønn" in w and "-4000.00" in w
        for w in prev.json()["warnings"]
    )

    draft = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer", json=payload)
    assert draft.status_code == 201, draft.text
    posted = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{draft.json()['id']}/bokfor"
    )
    assert posted.status_code == 200, posted.text
    assert any("negativ nettolønn" in w for w in posted.json()["warnings"])


def test_unfiled_amelding_remains_visible_in_frister_after_later_month_filed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filing March A-melding must NOT hide an unfiled February A-melding in /frister."""
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 4, 10))
    monkeypatch.setattr(amelding_service, "oslo_today", lambda: date(2026, 4, 10))
    cid = _create_employer(client, email="frister-hull@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Kari Frist",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    for mo in (2, 3):
        d = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25"},
        )
        assert d.status_code == 201
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{d.json()['id']}/bokfor"
            ).status_code
            == 200
        )

    # Mark only March as filed -> February MUST remain overdue on /frister!
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/annet-program",
            json={"year": 2026, "month": 3, "filed_on": "2026-04-05"},
        ).status_code
        == 201
    )
    frister = client.get(f"/api/v1/companies/{cid}/frister").json()["frister"]
    overdue = [
        (f["year"], f["termin"]) for f in frister if f["kind"] == "a_melding" and f["is_overdue"]
    ]
    assert overdue == [(2026, 2)]


def test_ansattportal_claim_rejects_restricted_project_until_employee_is_member(
    client: TestClient,
) -> None:
    """Employee cannot attach a restricted project they lack access to on POST /ansatt/utlegg."""
    owner_email = "eier-prosjekt@example.no"
    cid = _create_employer(client, email=owner_email, first_year=2026)

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "HEMMELIG", "name": "Hemmelig Prosjekt", "default_hourly_rate": "1000.00"},
    )
    assert proj.status_code == 201, proj.text
    proj_id = int(proj.json()["id"])

    # Restrict project members without adding the employee yet.
    restrict = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj_id}/medlemmer",
        json={"restrict_members": True, "user_ids": []},
    )
    assert restrict.status_code == 200, restrict.text

    emp_email = "ansatt-prosjekt@example.no"
    emp_session = join_company(client, cid, email=emp_email, role="ansatt")
    emp_user_id = int(emp_session["user"]["id"])

    claim_payload = {
        "claim_type": "utlegg",
        "title": "Parkering",
        "items": [
            {
                "item_kind": "utlegg",
                "occurred_on": "2026-03-10",
                "description": "Parkering",
                "gross_amount": "150.00",
                "project_id": proj_id,
            }
        ],
    }

    # Employee is NOT on the restricted project -> refused with 404!
    denied = write(client, "POST", f"/api/v1/companies/{cid}/ansatt/utlegg", json=claim_payload)
    assert denied.status_code == 404, denied.text

    # Owner grants employee membership on the restricted project -> employee is now allowed!
    _login(client, owner_email)
    allow = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj_id}/medlemmer",
        json={"restrict_members": True, "user_ids": [emp_user_id]},
    )
    assert allow.status_code == 200, allow.text

    _login(client, emp_email)
    allowed = write(client, "POST", f"/api/v1/companies/{cid}/ansatt/utlegg", json=claim_payload)
    assert allowed.status_code == 201, allowed.text


# --- Section 8: pii.py graceful fallback + reencrypt_employee_pii(db) -------------------


def test_pii_fallback_decrypt_when_payroll_key_added_later_and_reencrypt_helper(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enabling PAYROLL_PII_ENCRYPTION_KEY later keeps legacy rows readable and re-encryptable."""
    gov_key = Fernet.generate_key().decode("ascii")
    new_payroll_key = Fernet.generate_key().decode("ascii")

    # 1. Start with ONLY GOVERNMENT_TOKEN_KEY (PAYROLL_PII_ENCRYPTION_KEY unset).
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", gov_key)
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", "")
    get_settings.cache_clear()

    cid = _create_employer(client, email="pii-rotate@example.no", first_year=2026)
    emp_id, _ = _add_employee(client, cid, full_name="Legacy Ansatt", fnr=TENOR_FNR_1)

    # 2. Operator enables PAYROLL_PII_ENCRYPTION_KEY later while GOVERNMENT_TOKEN_KEY stays set.
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", new_payroll_key)
    get_settings.cache_clear()

    # Duplicate check STILL catches the legacy employee before re-encryption!
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Duplikat", "fnr": TENOR_FNR_1},
    )
    assert dup.status_code == 409, dup.text

    # A-melding XML (which calls open_fnr) decrypts the legacy row cleanly without 503!
    xml_before = client.get(
        f"/api/v1/companies/{cid}/amelding/xml", params={"year": 2026, "month": 3}
    )
    assert xml_before.status_code == 200, xml_before.text
    assert TENOR_FNR_1.encode("ascii") in xml_before.content

    # 3. Run reencrypt_employee_pii(db) dry-run then apply -> migrates row to new_payroll_key.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def _run_reencrypt() -> tuple[
        pii.EmployeePiiReencryptSummary,
        pii.EmployeePiiReencryptSummary,
        pii.EmployeePiiReencryptSummary,
    ]:
        async with sessions() as db:
            dry = await pii.reencrypt_employee_pii(db, apply=False)
            applied = await pii.reencrypt_employee_pii(db, apply=True)
            await db.commit()
            second = await pii.reencrypt_employee_pii(db, apply=True)
            return dry, applied, second

    dry_res, applied_res, second_res = portal.call(_run_reencrypt)
    assert dry_res.reencrypted == 1
    assert applied_res.reencrypted == 1
    assert second_res.reencrypted == 0
    assert second_res.already_current == 1

    # 4. With GOVERNMENT_TOKEN_KEY removed, the re-encrypted row decrypts under new_payroll_key!
    only_new_cfg = Settings(
        payroll_pii_encryption_key=new_payroll_key,
        government_token_key="",
    )

    async def _verify_with_only_new_key() -> tuple[str, str]:
        async with sessions() as db:
            emp = await db.scalar(select(Employee).where(Employee.id == emp_id))
            assert emp is not None
            return pii.open_fnr(emp.fnr_encrypted, settings=only_new_cfg), emp.fnr_hmac

    decrypted, stored_hmac = portal.call(_verify_with_only_new_key)
    assert decrypted == TENOR_FNR_1
    assert stored_hmac == pii.fnr_hmac(cid, TENOR_FNR_1, settings=only_new_cfg)
    get_settings.cache_clear()
