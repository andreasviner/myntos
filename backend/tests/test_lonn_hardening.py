"""Regression tests for payroll (lønn) & A-melding hardening, validation, logging, and i18n."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding import sammenstilling_pdf
from myntos.amelding import service as amelding_service
from myntos.core.config import Settings, get_settings
from myntos.core.error_messages_en import localize_text
from myntos.domain.lonn import payslip_pdf
from myntos.domain.lonn import service as lonn_service
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from myntos.integrations.skatteetaten.amelding import a07_parser, pdf_parser
from tests.conftest import insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1, _StubTokenProvider


@pytest.fixture(autouse=True)
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _seed_company_with_employee(
    client: TestClient,
    *,
    email: str = "lonn-hardening@example.no",
    orgnr: str = "910000012",
) -> tuple[int, int]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=orgnr, name="Hardening Lønn AS")
    cid = int(company["id"])
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Ola Nordmann", "fnr": TENOR_FNR_1},
    )
    assert emp.status_code == 201, emp.text
    emp_id = int(emp.json()["id"])
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
    )
    assert af.status_code == 201, af.text
    return cid, emp_id


def test_lonn_form_typos_return_domain_422_not_pydantic_error(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """User-typed form mistakes across lonn & amelding return domain 422 (WARNING), not ERROR."""
    cid, emp_id = _seed_company_with_employee(client, email="typos@example.no")

    with caplog.at_level(logging.ERROR, logger="myntos.api.errors"):
        caplog.clear()

        # 1. Payroll settings: blank payday day -> domain 422 with localized English guidance.
        r_set = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0,1200",
                "otp_rate": "0,0200",
                "default_payday_day": "",
            },
            headers={"Accept-Language": "en"},
        )
        assert r_set.status_code == 422, r_set.text
        assert r_set.json()["code"] == "invalid_payroll_data"
        assert "day 1 and day 31" in r_set.json()["detail"]

        # 2. Employee create: blank name & short fnr -> domain 422.
        r_emp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={"full_name": "   ", "fnr": "123", "birth_date": ""},
            headers={"Accept-Language": "en"},
        )
        assert r_emp.status_code == 422, r_emp.text
        assert r_emp.json()["code"] == "invalid_payroll_data"

        # 3. Manual skattekort: Norwegian comma decimal succeeds; blank year -> domain 422.
        r_tc_ok = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={
                "skattekort_type": "prosentkort",
                "year": str(THIS_YEAR),
                "prosent": "32,5",
            },
        )
        assert r_tc_ok.status_code == 200, r_tc_ok.text
        assert r_tc_ok.json()["skattekort_prosent"] == "32.50"

        r_tc_bad = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "frikort", "year": "", "frikort_belop": "100 000,00"},
            headers={"Accept-Language": "en"},
        )
        assert r_tc_bad.status_code == 422, r_tc_bad.text
        assert r_tc_bad.json()["code"] == "invalid_payroll_data"

        # 4. Variable lines: Norwegian comma hours/rate succeed; overflow -> domain 422.
        r_prev_ok = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={
                "year": THIS_YEAR,
                "month": 3,
                "variable_lines": [
                    {
                        "employee_id": emp_id,
                        "kind": "timelonn",
                        "hours": "7,5",
                        "rate": "350,50",
                    }
                ],
            },
        )
        assert r_prev_ok.status_code == 200, r_prev_ok.text

        r_prev_huge = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={
                "year": THIS_YEAR,
                "month": 3,
                "variable_lines": [
                    {
                        "employee_id": emp_id,
                        "kind": "bonus",
                        "amount": "999999999999999999999999999",
                    }
                ],
            },
        )
        assert r_prev_huge.status_code == 422, r_prev_huge.text
        assert r_prev_huge.json()["code"] == "invalid_payroll_data"

        # 5. NAV refund: Norwegian date typo -> domain 422.
        r_nav_bad = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/nav-refusjon",
            json={
                "employee_id": emp_id,
                "kind": "sykepenger",
                "period_from": "15.03.2026",
                "period_to": f"{THIS_YEAR}-03-31",
                "refund_amount": "12 500,00",
            },
        )
        assert r_nav_bad.status_code == 422, r_nav_bad.text
        assert r_nav_bad.json()["code"] == "invalid_payroll_data"

        # 6. A-melding filed elsewhere: negative amount -> domain 422 (not RequestValidationError).
        r_ew = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/annet-program",
            json={
                "year": THIS_YEAR,
                "month": 1,
                "filed_on": f"{THIS_YEAR}-02-05",
                "total_forskuddstrekk": "-12 000,00",
            },
        )
        assert r_ew.status_code == 422, r_ew.text
        assert r_ew.json()["code"] == "invalid_amelding_data"

        # Zero ERROR logs from api.errors across all 6 form-mistake scenarios.
        assert not [rec for rec in caplog.records if rec.levelno >= logging.ERROR]


def test_employee_clear_optional_fields_and_arbeidsforhold_id_validation(
    client: TestClient,
) -> None:
    cid, emp_id = _seed_company_with_employee(client, email="clear-fields@example.no")

    # Set optional fields, then explicitly clear them with null.
    r1 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"email": "ola@example.no", "employee_number": "A001", "city": "Oslo"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["email"] == "ola@example.no"

    r2 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"email": None, "employee_number": None, "city": None},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["email"] is None
    assert r2.json()["employee_number"] is None
    assert r2.json()["city"] is None

    # Invalid arbeidsforhold_id (spaces/Norwegian letters) rejected upfront.
    r_bad_af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": "45000",
            "arbeidsforhold_id": "Ansatt 1 (ø)",
        },
    )
    assert r_bad_af.status_code == 422, r_bad_af.text
    assert r_bad_af.json()["code"] == "invalid_payroll_data"

    # Auto-generated arbeidsforhold_id skips existing AF-{emp_id}-2 collision.
    r_af2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-02-01",
            "monthly_salary": "0",
            "arbeidsforhold_id": f"AF-{emp_id}-2",
            "is_primary": False,
        },
    )
    assert r_af2.status_code == 201, r_af2.text
    r_af_auto = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-03-01",
            "monthly_salary": "0",
            "is_primary": False,
        },
    )
    assert r_af_auto.status_code == 201, r_af_auto.text
    assert r_af_auto.json()["arbeidsforhold_id"] == f"AF-{emp_id}-3"


def test_feriepenger_adjustment_persists_new_settings_row_when_none_saved_yet(
    client: TestClient,
) -> None:
    """post_feriepenger_adjustment persists unsaved settings when apply_rate_to_settings=True."""
    # Fresh company WITHOUT calling PUT /lonn/innstillinger first.
    cid, _emp_id = _seed_company_with_employee(
        client, email="ferie-new-settings@example.no", orgnr="910000012"
    )
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-25"},
    )
    assert draft.status_code == 201, draft.text
    run_id = draft.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").status_code
        == 200
    )

    # Post feriepenger adjustment updating rate 0.1200 -> 0.1020 and applying to settings.
    adj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/feriepenger-justering",
        json={
            "year": THIS_YEAR,
            "entry_date": f"{THIS_YEAR}-01-31",
            "target_rate": "0.1020",
            "apply_rate_to_settings": True,
        },
    )
    assert adj.status_code == 201, adj.text
    assert adj.json()["settings_updated"] is True

    # Reload payroll settings and verify default_feriepenger_rate was actually persisted.
    settings = client.get(f"/api/v1/companies/{cid}/lonn/innstillinger")
    assert settings.status_code == 200, settings.text
    assert settings.json()["default_feriepenger_rate"] == "0.1020"


def test_skattekort_empty_ids_rejected_and_remote_502_logs_single_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cid, _ = _seed_company_with_employee(client, email="skattekort-502@example.no")
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))

    monkeypatch.setenv(
        "SKATTEETATEN_SKATTEKORT_API_BASE_URL", "https://skattekort.test/api/forskudd"
    )
    get_settings.cache_clear()
    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _s=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _StubTokenProvider)

    # Empty employee_ids list must NOT fetch all active employees.
    r_empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR, "employee_ids": []},
    )
    assert r_empty.status_code == 422, r_empty.text
    assert r_empty.json()["code"] == "invalid_payroll_data"

    # Single Skatteetaten 503 outage must emit at most ONE ERROR log (not 3 duplicate /drift rows).
    monkeypatch.setattr(
        ske_skattekort,
        "get_settings",
        lambda: Settings(
            skatteetaten_skattekort_api_base_url="https://skattekort.test/api/forskudd"
        ),
    )
    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    503,
                    json={"feilkode": "FOR_503", "beskrivelse": "Midlertidig feil"},
                    headers={"X-Correlation-Id": "corr-503"},
                )
            )
        ),
    )

    with caplog.at_level(logging.WARNING):
        caplog.clear()
        r_err = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/skattekort/hent",
            json={"year": THIS_YEAR},
            headers={"Accept-Language": "en"},
        )
    get_settings.cache_clear()
    assert r_err.status_code == 502, r_err.text
    assert r_err.json()["code"] == "skattekort_remote"
    assert "temporary error (HTTP 503)" in r_err.json()["detail"]

    error_records = [rec for rec in caplog.records if rec.levelno >= logging.ERROR]
    assert len(error_records) == 1
    assert "skattekort_remote" in error_records[0].getMessage()


def test_a07_2026_per_payday_tax_pdf_months_and_en_error_catalog(
    client: TestClient,
) -> None:
    # 1. 2026 A07 per-payday forskuddstrekk in _parse_a07_report & _parse_a07_months.
    payload = {
        "mottatt": {
            "fomKalendermaaned": "2026-01",
            "tomKalendermaaned": "2026-01",
            "oppgave": {
                "oppsummerteVirksomheter": {
                    "inntekt": [{"beloep": 50000, "loennsinntekt": {"beskrivelse": "fastloenn"}}],
                },
                "betalingsinformasjon": {
                    "sumForskuddstrekkPerLoennsutbetalingsdato": [
                        {"loennsutbetalingsdato": "2026-01-25", "beloep": -14500}
                    ],
                    "sumArbeidsgiveravgift": 7050,
                },
            },
            "opplysningspliktig": {
                "innsendinger": [
                    {
                        "meldingsId": "m-1",
                        "kalendermaaned": "2026-01",
                        "status": "GODKJENT",
                        "mottattAvgiftOgTrekkTotalt": {
                            "sumForskuddstrekkPerLoennsutbetalingsdato": [
                                {"loennsutbetalingsdato": "2026-01-25", "beloep": -14500}
                            ],
                            "sumArbeidsgiveravgift": 7050,
                        },
                    }
                ],
            },
        }
    }
    parsed = a07_parser._parse_a07_report(payload, reference="ref-2026")
    assert parsed.sum_forskuddstrekk == Decimal("14500.00")
    assert len(parsed.months) == 1
    assert parsed.months[0].forskuddstrekk == Decimal("14500.00")

    # 2. PDF parser emits dict rows in safe_raw["maaneder"] and omits orgnr keys.
    pdf_report = pdf_parser.parse_amelding_pdf_text(
        "Avstemmingsinformasjon A07\nOpplysningspliktig: 910000012\nPeriode: 2026-01\n"
        "Sum lønn og ytelser: 50 000,00\nSum forskuddstrekk: -14 500,00\n"
        "Sum arbeidsgiveravgift: 7 050,00\n"
    )
    assert "opplysningspliktig_orgnr" not in pdf_report.safe_raw
    assert "virksomhet_orgnr" not in pdf_report.safe_raw
    assert amelding_service.extract_confirmed_months(pdf_report.safe_raw) == ["2026-01"]

    # 3. Sammenstilling & Payslip PDF render cleanly in English (multi-page capable).
    en_sam = sammenstilling_pdf.render_sammenstilling_pdf(
        sammenstilling_pdf.SammenstillingData(
            year=2026,
            generated_on=date(2026, 12, 31),
            company_name="Acme AS",
            company_orgnr="910000012",
            company_address="Storgata 1, 0155 Oslo",
            employee_name="Ola Nordmann",
            employee_number="1",
            total_gross=Decimal("600000.00"),
            total_holiday_pay_payout=Decimal("0.00"),
            total_vacation_deduction=Decimal("0.00"),
            total_forskuddstrekk=Decimal("180000.00"),
            total_feriepenger_basis=Decimal("600000.00"),
            total_feriepenger_accrued=Decimal("72000.00"),
            total_otp=Decimal("12000.00"),
            employments=tuple(
                sammenstilling_pdf.SammenstillingEmploymentRow(
                    arbeidsforhold_id=f"AF-{i}",
                    start_date=date(2026, 1, 1),
                    end_date=None,
                    fte_percent=Decimal("100.0"),
                    occupation_code="1120105",
                )
                for i in range(1, 7)
            ),
            months=(),
        ),
        language="en",
    )
    assert b"ANNUAL INCOME & TAX SUMMARY" in en_sam
    assert b"AF-6" in en_sam

    # 4. Payslip PDF handles 30+ variable lines with clean multi-page pagination.
    many_vars = tuple(
        payslip_pdf.PayslipVariableLine(
            kind="bonus",
            description=f"Bonus item {i}",
            hours=None,
            rate=None,
            amount=Decimal("100.00"),
        )
        for i in range(1, 35)
    )
    en_slip = payslip_pdf.render_payslip_pdf(
        payslip_pdf.PayslipData(
            company_name="Acme AS",
            company_orgnr="910000012",
            company_address=None,
            employee_name="Ola Nordmann",
            employee_number="1",
            employee_bank_account=None,
            fte_percent=Decimal("100.0"),
            period="2026-01",
            payday=date(2026, 1, 25),
            voucher_number="LONN-1",
            is_june_settlement=False,
            halv_skatt=False,
            skattekort_type="prosentkort",
            skattekort_tabell=None,
            skattekort_prosent=Decimal("30.00"),
            base_salary=Decimal("50000.00"),
            bonus=Decimal("0.00"),
            other_taxable=Decimal("0.00"),
            vacation_deduction=Decimal("0.00"),
            holiday_pay_payout=Decimal("0.00"),
            gross_salary=Decimal("53400.00"),
            forskuddstrekk=Decimal("16020.00"),
            net_pay=Decimal("37380.00"),
            feriepenger_basis=Decimal("53400.00"),
            feriepenger_rate=Decimal("0.1200"),
            feriepenger_accrued=Decimal("6408.00"),
            otp_amount=Decimal("1068.00"),
            ytd_gross=Decimal("53400.00"),
            ytd_forskuddstrekk=Decimal("16020.00"),
            ytd_feriepenger_basis=Decimal("53400.00"),
            ytd_feriepenger_accrued=Decimal("6408.00"),
            variable_lines=many_vars,
        ),
        language="en",
    )
    assert b"Page 2 of 2" in en_slip

    # 5. Stored Skatteetaten A-melding error message localizes cleanly in English.
    en_msg = localize_text(
        "Klarte ikke å nå Skatteetatens tjeneste for a-melding.",
        language="en",
    )
    assert en_msg == "Could not reach Skatteetaten's A-melding service."

    # 6. Error catalog exposes all 4 previously omitted LonnError subclasses.
    cat = client.get("/api/v1/meta/errors")
    assert cat.status_code == 200
    codes = {item["code"] for item in cat.json()["errors"]}
    for expected in (
        "employee_benefit_not_found",
        "employee_deduction_not_found",
        "pay_code_not_found",
        "duplicate_pay_code",
    ):
        assert expected in codes
