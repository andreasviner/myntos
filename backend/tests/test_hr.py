"""Tests for HR & Personnel module (#85): personnel files, Norwegian aml. § 14-6
employment contracts + pure-Python A4 PDF, onboarding/offboarding checklists &
starter templates, expiring certificates, equipment register, permissions, and
cross-company isolation.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.core.config import get_settings
from myntos.domain.hr import contract_pdf
from myntos.domain.hr import models as hr_models  # noqa: F401 (registers hr_* tables in Base)
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def hr_client(client: TestClient) -> TestClient:
    """Return the standard test client (hr router is wired in router.py)."""
    return client


# --- Pure unit test: aml. § 14-6 contract PDF -------------------------------------------


def test_contract_pdf_contains_all_post_july_2024_aml_14_6_clauses() -> None:
    pdf_bytes = contract_pdf.render_contract_pdf(
        contract_pdf.ContractPdfData(
            contract_id=42,
            company_name="Fjord Tech AS",
            company_orgnr="910000403",
            company_address="Storgata 1, 0155 Oslo",
            employee_name="Ingrid Utvikler",
            employee_address="Parkveien 12, 0350 Oslo",
            employee_email="ingrid@fjordtech.no",
            contract_type="fast",
            title="Senior systemutvikler",
            department_name="Produkt",
            manager_name="Ola Leder",
            workplace="Storgata 1, Oslo",
            start_date=date(2026, 8, 1),
            end_date=None,
            weekly_hours=Decimal("37.50"),
            monthly_salary=Decimal("68000.00"),
            hourly_rate=None,
            probation_months=6,
            notice_months=3,
            tariff_agreement="Tekna bedriftsavtale",
            feriepenger_rate=Decimal("0.1200"),
            otp_rate=Decimal("0.0400"),
            otp_provider_name="Storebrand Pensjon",
            otp_provider_orgnr="930553506",
            default_payday_day=25,
            status="utkast",
            signed_at=None,
            generated_on=date(2026, 6, 15),
        )
    )
    assert pdf_bytes.startswith(b"%PDF-1.4")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 1
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)

    # Every mandatory post-July-2024 arbeidsmiljøloven § 14-6 clause must appear:
    for expected in (
        "ARBEIDSAVTALE",
        "14-6",
        "Fjord Tech AS",
        "Ingrid Utvikler",
        "Senior systemutvikler",
        "Storgata 1, Oslo",
        "PRØVETID",
        "68 000,00",
        "37,5 timer per uke",
        "7,5 timer per dag",
        "FERIE, FERIEPENGER",
        "OPPSIGELSESFRIST",
        "KOMPETANSEUTVIKLING",
        "PENSJON (OTP)",
        "Storebrand Pensjon",
        "Tekna bedriftsavtale",
        "UNDERSKRIFTER",
    ):
        assert expected in full_text, f"missing expected clause fragment: {expected!r}"
    # GDPR: fnr must never appear.
    assert TENOR_FNR_1 not in full_text

    # When OTP is 0 % (e.g. solo-owner AS exempt from OTP), clause 10 reflects exemption cleanly.
    exempt_pdf = contract_pdf.render_contract_pdf(
        contract_pdf.ContractPdfData(
            contract_id=43,
            company_name="Enperson AS",
            company_orgnr="910000411",
            company_address=None,
            employee_name="Eier Leder",
            employee_address=None,
            employee_email=None,
            contract_type="fast",
            title="Daglig leder",
            department_name=None,
            manager_name=None,
            workplace="Hjemmekontor",
            start_date=date(2026, 1, 1),
            end_date=None,
            weekly_hours=Decimal("37.50"),
            monthly_salary=Decimal("0.00"),
            hourly_rate=None,
            probation_months=0,
            notice_months=1,
            tariff_agreement=None,
            feriepenger_rate=Decimal("0.1020"),
            otp_rate=Decimal("0.0000"),
            otp_provider_name=None,
            otp_provider_orgnr=None,
            default_payday_day=25,
            status="utkast",
            signed_at=None,
            generated_on=date(2026, 1, 1),
        )
    )
    exempt_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(exempt_pdf)).pages
    )
    assert "ikke omfattet av lov om obligatorisk tjenestepensjon" in exempt_text


def test_contract_pdf_with_no_feriepenger_states_the_premise_not_a_zero_rate() -> None:
    """At 0 % the holiday clause must not promise feriepenger "i henhold til ferieloven".

    The old clause printed that promise with "feriepengesats 0,0 %" beside it.
    """
    pdf_bytes = contract_pdf.render_contract_pdf(
        contract_pdf.ContractPdfData(
            contract_id=44,
            company_name="Eneeier AS",
            company_orgnr="910000055",
            company_address=None,
            employee_name="Eier Eneansatt",
            employee_address=None,
            employee_email=None,
            contract_type="fast",
            title="Daglig leder",
            department_name=None,
            manager_name=None,
            workplace="Hjemmekontor",
            start_date=date(2026, 1, 1),
            end_date=None,
            weekly_hours=Decimal("37.50"),
            monthly_salary=Decimal("40000.00"),
            hourly_rate=None,
            probation_months=0,
            notice_months=1,
            tariff_agreement=None,
            feriepenger_rate=Decimal("0.0000"),
            otp_rate=Decimal("0.0000"),
            otp_provider_name=None,
            otp_provider_orgnr=None,
            default_payday_day=25,
            status="utkast",
            signed_at=None,
            generated_on=date(2026, 1, 1),
        )
    )
    text = " ".join(
        "\n".join(
            page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages
        ).split()
    )
    assert "FERIE, FERIEPENGER" in text
    assert "Det beregnes ikke feriepenger" in text
    assert "ferieloven § 2 første ledd" in text
    assert "rett til ferie og feriepenger i henhold til ferieloven" not in text
    # Scoped to the holiday sentence: the OTP clause prints its own "0,0 % sparesats".
    assert "feriepengesats 0,0 %" not in text


# --- Full HTTP API integration tests ----------------------------------------------------


def test_hr_full_lifecycle_contracts_checklists_certificates_equipment_and_isolation(
    hr_client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(hr_client, "hr@firma.no", full_name="HR Sjef")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(hr_client, org_id, orgnr="910000403", name="HR Firma AS")
    cid = int(company["id"])

    # Configure OTP settings so contract PDF reflects them.
    assert (
        write(
            hr_client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "aga_zone": "1",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0300",
                "otp_provider_name": "KLP Pensjon",
                "default_payday_day": 20,
            },
        ).status_code
        == 200
    )

    emp = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Astrid Ansatt",
            "fnr": TENOR_FNR_1,
            "email": "astrid@firma.no",
            "address_line": "Bygdøy allé 5",
            "postal_code": "0257",
            "city": "Oslo",
        },
    ).json()
    emp_id = int(emp["id"])

    # 1. Personnel profile (personalmappe) upsert & read.
    prof_resp = write(
        hr_client,
        "PUT",
        f"/api/v1/companies/{cid}/hr/profiler/{emp_id}",
        json={
            "job_title": "Prosjektleder",
            "department_name": "Leveranse",
            "manager_name": "HR Sjef",
            "next_of_kin_name": "Erik Pårørende",
            "next_of_kin_phone": "+47 900 11 222",
            "next_of_kin_relation": "Ektefelle",
            "probation_end_date": f"{THIS_YEAR}-07-01",
            "notice_period_months": 3,
            "notes": "Godkjent hjemmekontor 2 dager i uken.",
        },
    )
    assert prof_resp.status_code == 200, prof_resp.text
    assert prof_resp.json()["job_title"] == "Prosjektleder"
    assert prof_resp.json()["next_of_kin_name"] == "Erik Pårørende"
    assert TENOR_FNR_1 not in prof_resp.text

    prof_get = hr_client.get(f"/api/v1/companies/{cid}/hr/profiler/{emp_id}")
    assert prof_get.status_code == 200
    assert prof_get.json()["department_name"] == "Leveranse"

    # 2. Contracts: reject excessive probation on short fixed-term (aml. § 15-6 July 2024!).
    bad_prob = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "midlertidig",
            "title": "Sommervikar",
            "start_date": f"{THIS_YEAR}-06-01",
            "end_date": f"{THIS_YEAR}-11-30",
            "workplace": "Oslo",
            "weekly_hours": "37.50",
            "probation_months": 5,
            "notice_months": 1,
        },
    )
    assert bad_prob.status_code == 422
    assert bad_prob.json()["code"] == "invalid_hr_data"

    # Create valid permanent contract, download PDF, sign it, verify signed cannot be deleted.
    con_resp = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "fast",
            "title": "Prosjektleder",
            "start_date": f"{THIS_YEAR}-01-01",
            "workplace": "Storgata 10, Oslo",
            "weekly_hours": "37.50",
            "monthly_salary": "62000.00",
            "probation_months": 6,
            "notice_months": 3,
            "tariff_agreement": "Ingen",
        },
    )
    assert con_resp.status_code == 201, con_resp.text
    contract_id = int(con_resp.json()["id"])
    assert con_resp.json()["status"] == "utkast"
    assert con_resp.json()["signed_at"] is None

    pdf_resp = hr_client.get(f"/api/v1/companies/{cid}/hr/kontrakter/{contract_id}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    pdf_text = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "Prosjektleder" in pdf_text
    assert "KLP Pensjon" in pdf_text
    assert "62 000,00" in pdf_text
    assert TENOR_FNR_1 not in pdf_text

    # Transition to signert -> stamps signed_at and blocks deletion (409).
    signed = write(
        hr_client,
        "PATCH",
        f"/api/v1/companies/{cid}/hr/kontrakter/{contract_id}",
        json={"status": "signert"},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "signert"
    assert signed.json()["signed_at"] is not None

    del_signed = write(hr_client, "DELETE", f"/api/v1/companies/{cid}/hr/kontrakter/{contract_id}")
    assert del_signed.status_code == 409
    assert del_signed.json()["code"] == "hr_contract_state"

    # Draft contract CAN be deleted (204).
    draft_con = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "ekstrahjelp",
            "title": "Ekstrahjelp",
            "start_date": f"{THIS_YEAR}-05-01",
            "workplace": "Oslo",
            "weekly_hours": "15.00",
            "hourly_rate": "265.00",
            "probation_months": 3,
            "notice_months": 1,
        },
    ).json()
    assert (
        write(
            hr_client, "DELETE", f"/api/v1/companies/{cid}/hr/kontrakter/{draft_con['id']}"
        ).status_code
        == 204
    )

    # 3. Onboarding & offboarding checklists: 1-click Norwegian starter template + toggle.
    tpl_on = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/sjekkliste/mal",
        json={
            "employee_id": emp_id,
            "phase": "onboarding",
            "reference_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert tpl_on.status_code == 201, tpl_on.text
    on_items = tpl_on.json()
    assert len(on_items) == 8

    first_item_id = int(on_items[0]["id"])
    toggled = write(
        hr_client,
        "PATCH",
        f"/api/v1/companies/{cid}/hr/sjekkliste/{first_item_id}",
        json={"completed": True},
    )
    assert toggled.status_code == 200
    assert toggled.json()["completed"] is True
    assert toggled.json()["completed_at"] is not None

    tpl_off = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/sjekkliste/mal",
        json={"employee_id": emp_id, "phase": "offboarding"},
    )
    assert tpl_off.status_code == 201
    assert len(tpl_off.json()) == 7

    # 4. Certificates with expiring_within_days filter.
    today = date.today()
    cert_expired = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/sertifikater",
        json={
            "employee_id": emp_id,
            "name": "Truckførerbevis T1-T4",
            "issuer": "Sertifisert Opplæringsvirksomhet",
            "issued_date": (today - timedelta(days=400)).isoformat(),
            "expires_at": (today - timedelta(days=10)).isoformat(),
            "certificate_number": "TF-99881",
        },
    )
    assert cert_expired.status_code == 201, cert_expired.text

    cert_soon = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/sertifikater",
        json={
            "employee_id": emp_id,
            "name": "HMS-kurs for verneombud",
            "issuer": "Arbeidstilsynet godkjent",
            "issued_date": (today - timedelta(days=345)).isoformat(),
            "expires_at": (today + timedelta(days=20)).isoformat(),
        },
    )
    assert cert_soon.status_code == 201, cert_soon.text

    cert_later = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/sertifikater",
        json={
            "employee_id": emp_id,
            "name": "Førerkort CE",
            "expires_at": (today + timedelta(days=500)).isoformat(),
        },
    )
    assert cert_later.status_code == 201

    expiring = hr_client.get(
        f"/api/v1/companies/{cid}/hr/sertifikater?expiring_within_days=60"
    ).json()
    assert len(expiring) == 2
    assert {c["name"] for c in expiring} == {"Truckførerbevis T1-T4", "HMS-kurs for verneombud"}

    # 5. Equipment register: hand out + filter unreturned + mark returned.
    eq1 = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/utstyr",
        json={
            "employee_id": emp_id,
            "item_name": "MacBook Pro 14",
            "serial_number": "C02XYZ9988",
            "handed_out_on": f"{THIS_YEAR}-01-02",
            "value_nok": "28990.00",
        },
    ).json()
    eq2 = write(
        hr_client,
        "POST",
        f"/api/v1/companies/{cid}/hr/utstyr",
        json={
            "employee_id": emp_id,
            "item_name": "Adgangskort kontor",
            "handed_out_on": f"{THIS_YEAR}-01-02",
        },
    ).json()
    assert len(hr_client.get(f"/api/v1/companies/{cid}/hr/utstyr?unreturned_only=true").json()) == 2

    ret = write(
        hr_client,
        "PATCH",
        f"/api/v1/companies/{cid}/hr/utstyr/{eq2['id']}",
        json={"returned_on": f"{THIS_YEAR}-02-15"},
    )
    assert ret.status_code == 200
    assert ret.json()["returned_on"] == f"{THIS_YEAR}-02-15"
    assert len(hr_client.get(f"/api/v1/companies/{cid}/hr/utstyr?unreturned_only=true").json()) == 1

    # 6. Overview KPIs reflect everything accurately!
    ov = hr_client.get(f"/api/v1/companies/{cid}/hr/oversikt").json()
    assert ov["active_employees"] == 1
    assert ov["profiles_count"] == 1
    assert ov["contracts_count"] == 1
    assert ov["unsigned_contracts_count"] == 0
    assert ov["open_onboarding_tasks"] == 7  # 8 created - 1 completed
    assert ov["open_offboarding_tasks"] == 7
    assert ov["expired_certificates"] == 1
    assert ov["expiring_certificates_60d"] == 1
    assert ov["unreturned_equipment"] == 1

    # 7. Viewer can read HR routes (200) but cannot mutate (403).
    join_company(hr_client, cid, email="leser@firma.no", role="viewer", full_name="Leser")
    assert hr_client.get(f"/api/v1/companies/{cid}/hr/oversikt").status_code == 200
    assert (
        hr_client.get(f"/api/v1/companies/{cid}/hr/kontrakter/{contract_id}/pdf").status_code == 200
    )
    assert (
        write(
            hr_client,
            "POST",
            f"/api/v1/companies/{cid}/hr/utstyr",
            json={
                "employee_id": emp_id,
                "item_name": "Forbudt",
                "handed_out_on": f"{THIS_YEAR}-01-02",
            },
        ).status_code
        == 403
    )

    # 8. Cross-company isolation: Company B gets 404 on every HR resource owned by Company A!
    write(hr_client, "POST", "/api/v1/auth/logout")
    other_sess = register(hr_client, "nabo@hr.no", full_name="Nabo HR")
    other_org = other_sess["memberships"][0]["organization_id"]
    other_comp = create_company(hr_client, other_org, orgnr="910000500", name="Annet HR AS")
    other_cid = int(other_comp["id"])

    assert hr_client.get(f"/api/v1/companies/{other_cid}/hr/profiler/{emp_id}").status_code == 404
    assert (
        hr_client.get(f"/api/v1/companies/{other_cid}/hr/kontrakter/{contract_id}/pdf").status_code
        == 404
    )
    assert (
        write(
            hr_client,
            "PATCH",
            f"/api/v1/companies/{other_cid}/hr/sjekkliste/{first_item_id}",
            json={"completed": False},
        ).status_code
        == 404
    )
    assert (
        write(
            hr_client,
            "DELETE",
            f"/api/v1/companies/{other_cid}/hr/sertifikater/{cert_soon.json()['id']}",
        ).status_code
        == 404
    )
    assert (
        write(
            hr_client,
            "DELETE",
            f"/api/v1/companies/{other_cid}/hr/utstyr/{eq1['id']}",
        ).status_code
        == 404
    )
