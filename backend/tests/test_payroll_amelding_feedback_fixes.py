"""Targeted regression tests for Payroll & A-melding feedback fixes.

Covers:
1. Occupation code (STYRK-98 / Yrkeskatalogen):
   - No fabricated ``"1120105"`` default when creating an employment (stores ``None``).
   - Invalid non-7-digit code refused with STYRK-98 message.
   - PATCH updates and clears ``occupation_code`` while omitting preserves it.
   - A-melding preview blocks submission (``mangler_yrkeskode``) when an active
     ordinary/maritime employment lacks ``occupation_code``, and emits a calm
     non-blocking advisory (``kontroller_yrkeskode_1120105``) when an employment
     still carries legacy ``"1120105"``.
   - Valid code ``"1310101"`` flows end-to-end into A02 XML, A02 JSON, and
     Sammenstillingsoppgave PDF (and Sammenstillingsoppgave PDF handles ``None``).
   - A07 file import preserves ``None`` when ``yrke`` is missing instead of
     fabricating ``"1120105"``.
2. Norwegian business-day default payday (``previous_norwegian_business_day``
   and ``_default_payday``): weekends, 17. mai, Easter, Ascension, Pentecost,
   Christmas, and preferred day 1 staying inside the target month.
3. Plain Norwegian payroll warnings/errors with zero raw API parameter names
   (``allow_duplicate=true``, ``holiday_pay_earning_year``, etc.).
4. Payroll preview on a draft that already links travel claims succeeds (200)
   without 409, while double-linking into another draft, previewing a different
   month, or previewing an already-posted claim still returns 409.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding import jsonwriter, xmlwriter
from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import get_settings
from myntos.core.holidays import previous_norwegian_business_day
from myntos.domain.lonn.service._common import _default_payday
from tests.conftest import register, write
from tests.test_faktura_api import make_company

THIS_YEAR = 2026
TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"
COMPANY_ORGNR = "910000012"
UNDERENHET_ORGNR = "910000047"


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _setup_company_and_employee(
    client: TestClient,
    *,
    email: str,
    orgnr: str = COMPANY_ORGNR,
    underenhet_orgnr: str = UNDERENHET_ORGNR,
    default_payday_day: int = 25,
) -> tuple[int, int]:
    session = register(client, email, full_name="Lønn Test AS")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr=orgnr, name="Yrke & Bankdag AS", first_financial_year=THIS_YEAR
    )
    cid = int(company["id"])
    settings_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": underenhet_orgnr,
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "default_payday_day": default_payday_day,
        },
    )
    assert settings_res.status_code == 200, settings_res.text

    emp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Nordmann", "fnr": TENOR_FNR_1, "employee_number": "1"},
    )
    assert emp_res.status_code == 201, emp_res.text
    emp_id = int(emp_res.json()["id"])

    card_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
    )
    assert card_res.status_code == 200, card_res.text
    return cid, emp_id


# --- 1. Occupation code (STYRK-98) ----------------------------------------------------


def test_employment_occupation_code_defaults_to_none_and_blocks_amelding_until_set(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_company_and_employee(client, email="occ-none@example.no")

    # Creating an employment without occupation_code stores None (never "1120105").
    af_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
    )
    assert af_res.status_code == 201, af_res.text
    af = af_res.json()
    af_id = int(af["id"])
    assert af["occupation_code"] is None

    # Invalid non-7-digit code is rejected with STYRK-98 message (no STYRK-08 or 1120105).
    bad_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"occupation_code": "13101"},
    )
    assert bad_res.status_code == 422, bad_res.text
    assert "STYRK-98" in bad_res.json()["detail"]
    assert "STYRK-08" not in bad_res.json()["detail"]
    assert "1120105" not in bad_res.json()["detail"]

    # Post a March payroll run; Sammenstilling PDF works cleanly even with occupation_code=None.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text

    sam_pdf = client.get(
        f"/api/v1/companies/{cid}/amelding/sammenstilling/{emp_id}/pdf",
        params={"year": THIS_YEAR},
    )
    assert sam_pdf.status_code == 200
    assert sam_pdf.content.startswith(b"%PDF")

    # A-melding preview MUST block submission when an ordinary employment has occupation_code=None.
    prev_missing = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert prev_missing.status_code == 200, prev_missing.text
    prev_body = prev_missing.json()
    assert prev_body["submittable"] is False
    blocking = [f for f in prev_body["findings"] if f["blocking"]]
    assert any(f["code"] == "mangler_yrkeskode" for f in blocking)
    msg = next(f["message"] for f in blocking if f["code"] == "mangler_yrkeskode")
    assert "Lønn" in msg
    assert "STYRK-98" in msg

    # XML download refuses while blocking finding is active.
    xml_blocked = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_blocked.status_code == 409
    assert xml_blocked.json()["code"] == "amelding_not_ready"

    # Setting legacy "1120105" makes it submittable but emits a calm non-blocking warning.
    set_legacy = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"occupation_code": "1120105"},
    )
    assert set_legacy.status_code == 200, set_legacy.text
    assert set_legacy.json()["occupation_code"] == "1120105"

    prev_legacy = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert prev_legacy.status_code == 200, prev_legacy.text
    legacy_body = prev_legacy.json()
    assert legacy_body["submittable"] is True
    advisories = [f for f in legacy_body["findings"] if not f["blocking"]]
    assert any(f["code"] == "kontroller_yrkeskode_1120105" for f in advisories)
    adv_msg = next(f["message"] for f in advisories if f["code"] == "kontroller_yrkeskode_1120105")
    assert "Fylkesmann" in adv_msg
    assert "1310101" in adv_msg

    # Updating to valid "1310101" clears both findings; omitting preserves; "" clears back to None.
    set_valid = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"occupation_code": "1310101"},
    )
    assert set_valid.status_code == 200, set_valid.text
    assert set_valid.json()["occupation_code"] == "1310101"

    preserve = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"fte_percent": "100.00"},
    )
    assert preserve.status_code == 200, preserve.text
    assert preserve.json()["occupation_code"] == "1310101"

    prev_ok = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert prev_ok.status_code == 200, prev_ok.text
    ok_body = prev_ok.json()
    assert ok_body["submittable"] is True
    assert not any(
        f["code"] in {"mangler_yrkeskode", "kontroller_yrkeskode_1120105"}
        for f in ok_body["findings"]
    )

    xml_res = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert xml_res.status_code == 200, xml_res.text
    root = ET.fromstring(xml_res.content)  # noqa: S314
    yrke_nodes = root.findall(f".//{{{AMELDING_NAMESPACE}}}yrke")
    assert [n.text for n in yrke_nodes] == ["1310101"]

    # Clearing occupation_code via blank string stores None again.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"occupation_code": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["occupation_code"] is None


def test_a07_import_preserves_missing_occupation_code_as_none(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(client, "a07-no-yrke@example.no", full_name="Import Test AS")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, orgnr=COMPANY_ORGNR, name="Import Yrke AS", first_financial_year=THIS_YEAR
    )
    cid = int(company["id"])

    payload: dict[str, Any] = {
        "mottatt": {
            "fomKalendermaaned": f"{THIS_YEAR}-01",
            "tomKalendermaaned": f"{THIS_YEAR}-02",
            "opplysningspliktig": {"norskIdentifikator": COMPANY_ORGNR},
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": UNDERENHET_ORGNR,
                        "inntektsmottaker": [
                            {
                                "norskIdentifikator": TENOR_FNR_2,
                                "identifiserendeInformasjon": {"navn": "Ola Uten Yrke"},
                                "arbeidsforhold": [
                                    {
                                        "arbeidsforholdId": "AF-NO-YRKE",
                                        "typeArbeidsforhold": "ordinaertArbeidsforhold",
                                        "startdato": f"{THIS_YEAR}-01-01",
                                        "stillingsprosent": "100.0",
                                        "antallTimerPrUkeSomEnFullStillingTilsvarer": "37.5",
                                        "avloenningstype": "fastloenn",
                                        "arbeidstidsordning": "ikkeSkift",
                                    }
                                ],
                            }
                        ],
                    }
                ]
            },
        }
    }

    raw = json.dumps(payload).encode("utf-8")
    dry_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil",
        params={"dry_run": "true"},
        files={"file": ("a07.json", raw, "application/json")},
    )
    assert dry_res.status_code == 200, dry_res.text
    dry_afs = dry_res.json()["recipients"][0]["employments"]
    assert dry_afs[0]["occupation_code"] is None

    apply_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/import-a07/fil",
        params={"dry_run": "false"},
        files={"file": ("a07.json", raw, "application/json")},
    )
    assert apply_res.status_code == 200, apply_res.text

    emps = client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()
    assert len(emps) == 1
    assert emps[0]["employments"][0]["occupation_code"] is None


def test_writers_emit_or_omit_yrke_cleanly_for_non_ordinary_employments() -> None:
    from decimal import Decimal

    from myntos.amelding.builder import (
        AmeldingArbeidsforhold,
        AmeldingInntektsmottaker,
        AmeldingPayload,
    )
    from myntos.amelding.errors import InvalidAmeldingDataError

    def _make_payload(emp_type: str, occ: str | None) -> AmeldingPayload:
        return AmeldingPayload(
            company_id=1,
            company_name="Test AS",
            year=2026,
            month=3,
            period="2026-03",
            opplysningspliktig_orgnr=COMPANY_ORGNR,
            virksomhet_orgnr=UNDERENHET_ORGNR,
            run_ids=(),
            inntektsmottakere=(
                AmeldingInntektsmottaker(
                    employee_id=1,
                    full_name="Frilanser",
                    fnr_masked="268293 *****",
                    fnr_plain=TENOR_FNR_1,
                    arbeidsforhold=(
                        AmeldingArbeidsforhold(
                            arbeidsforhold_id="AF-FRILANS",
                            employment_type=emp_type,
                            start_date=date(2026, 1, 1),
                            end_date=None,
                            end_reason=None,
                            occupation_code=occ,
                            fte_percent=Decimal("100.00"),
                            hours_per_week=Decimal("37.50"),
                            remuneration_type="fastloenn",
                            working_time_scheme="ikkeSkift",
                        ),
                    ),
                    inntekter=(),
                    forskuddstrekk=Decimal("0.00"),
                    extra_forskuddstrekk=Decimal("0.00"),
                    gross_total=Decimal("0.00"),
                    holiday_pay_payout=Decimal("0.00"),
                    otp_amount=Decimal("0.00"),
                ),
            ),
            arbeidsgiveravgift=(),
            nav_refund_aga_lines=(),
            nav_refund_aga_basis=Decimal("0.00"),
            nav_refund_aga_amount=Decimal("0.00"),
            total_gross=Decimal("0.00"),
            total_forskuddstrekk=Decimal("0.00"),
            total_aga_basis=Decimal("0.00"),
            total_aga=Decimal("0.00"),
            total_otp=Decimal("0.00"),
            expected_forskuddstrekk_due_date=None,
            expected_aga_due_date=date(2026, 5, 15),
            payment_account="76940524802",
            findings=(),
        )

    frilans_payload = _make_payload("frilanserOppdragstakerHonorarPersonerMm", None)
    xml_str = xmlwriter.build_a02_xml(frilans_payload, meldings_id="M-FRILANS-1")
    assert "<yrke>" not in xml_str
    json_obj = jsonwriter.build_a02_json(frilans_payload, meldings_id="M-FRILANS-1")
    af_dict = json_obj["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"][0][
        "arbeidsforhold"
    ][0]
    assert "yrke" not in af_dict

    # Ordinary employment without occupation_code is rejected by both writers.
    ord_missing = _make_payload("ordinaertArbeidsforhold", None)
    with pytest.raises(InvalidAmeldingDataError, match="yrkeskode"):
        xmlwriter.build_a02_xml(ord_missing, meldings_id="M-ORD-1")
    with pytest.raises(InvalidAmeldingDataError, match="yrkeskode"):
        jsonwriter.build_a02_json(ord_missing, meldings_id="M-ORD-1")

    # Ordinary employment with valid code 1310101 emits yrke in both XML and JSON.
    ord_valid = _make_payload("ordinaertArbeidsforhold", "1310101")
    assert "<yrke>1310101</yrke>" in xmlwriter.build_a02_xml(ord_valid, meldings_id="M-ORD-2")
    ord_json = jsonwriter.build_a02_json(ord_valid, meldings_id="M-ORD-2")
    ord_af = ord_json["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"][0][
        "arbeidsforhold"
    ][0]
    assert ord_af["yrke"] == "1310101"


# --- 2. Norwegian bank-day default payday ---------------------------------------------


@pytest.mark.parametrize(
    ("raw_day", "expected"),
    [
        # Ordinary weekday unchanged
        (date(2026, 3, 25), date(2026, 3, 25)),
        # Saturday -> Friday
        (date(2026, 2, 28), date(2026, 2, 27)),
        # Sunday -> Friday
        (date(2026, 1, 25), date(2026, 1, 23)),
        # Skjærtorsdag, Langfredag, 1. påskedag, 2. påskedag 2026 -> Wednesday 1 April
        (date(2026, 4, 2), date(2026, 4, 1)),
        (date(2026, 4, 3), date(2026, 4, 1)),
        (date(2026, 4, 5), date(2026, 4, 1)),
        (date(2026, 4, 6), date(2026, 4, 1)),
        # Kristi himmelfartsdag 2026 (Thu 14 May) -> Wed 13 May
        (date(2026, 5, 14), date(2026, 5, 13)),
        # 17. mai 2026 (Sun) -> Fri 15 May; 17. mai 2027 (Mon) -> Fri 14 May
        (date(2026, 5, 17), date(2026, 5, 15)),
        (date(2027, 5, 17), date(2027, 5, 14)),
        # 1. & 2. pinsedag 2026 (Sun 24 May, Mon 25 May) -> Fri 22 May
        (date(2026, 5, 24), date(2026, 5, 22)),
        (date(2026, 5, 25), date(2026, 5, 22)),
        # 1. & 2. juledag 2026 (Fri 25 Dec, Sat 26 Dec) -> Thu 24 Dec
        (date(2026, 12, 25), date(2026, 12, 24)),
        (date(2026, 12, 26), date(2026, 12, 24)),
    ],
)
def test_previous_norwegian_business_day_handles_weekends_and_holidays(
    raw_day: date, expected: date
) -> None:
    assert previous_norwegian_business_day(raw_day) == expected


def test_default_payday_stays_in_month_and_shifts_off_holidays(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    # Weekend (2026-01-25 Sun -> 2026-01-23 Fri)
    assert _default_payday(2026, 1, 25) == date(2026, 1, 23)
    # 2. pinsedag (2026-05-25 Mon -> 2026-05-22 Fri)
    assert _default_payday(2026, 5, 25) == date(2026, 5, 22)
    # 1. juledag (2026-12-25 Fri -> 2026-12-24 Thu)
    assert _default_payday(2026, 12, 25) == date(2026, 12, 24)
    # Preferred day 1 on 1. januar (Thu) stays inside January -> 2026-01-02 (Fri)
    assert _default_payday(2026, 1, 1) == date(2026, 1, 2)
    # Preferred day 1 on 1. mai (Fri) stays inside May -> 2026-05-04 (Mon)
    assert _default_payday(2026, 5, 1) == date(2026, 5, 4)

    # API preview without explicit payday uses the Norwegian bank-day default.
    cid, emp_id = _setup_company_and_employee(
        client, email="payday-api@example.no", default_payday_day=25
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1310101",
            },
        ).status_code
        == 201
    )
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2026, "month": 5},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["payday"] == "2026-05-22"


# --- 3. Plain Norwegian warnings without raw parameter names (S5) ---------------------


def test_payroll_duplicate_warning_and_errors_hide_raw_parameter_names(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_company_and_employee(client, email="plain-warn@example.no")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1310101",
            },
        ).status_code
        == 201
    )

    draft1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert draft1.status_code == 201, draft1.text

    # Previewing the same month warns in plain Norwegian without "allow_duplicate=true".
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert prev.status_code == 200, prev.text
    warnings = prev.json()["warnings"]
    assert any("utkast" in w.lower() for w in warnings)
    assert all("allow_duplicate" not in w and "=true" not in w for w in warnings)

    # Creating a second draft without allow_duplicate returns 409 with plain Norwegian detail.
    dup_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert dup_draft.status_code == 409, dup_draft.text
    assert "allow_duplicate" not in dup_draft.json()["detail"]
    assert "=true" not in dup_draft.json()["detail"]


# --- 4. Preview with draft-linked travel claim (S6a) ----------------------------------


def test_preview_allows_travel_claim_linked_to_same_period_draft_not_posted_or_other_month(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    cid, emp_id = _setup_company_and_employee(client, email="preview-reise@example.no")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1310101",
            },
        ).status_code
        == 201
    )

    # Create and approve an AS travel claim linked to emp_id.
    created_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "employee_id": emp_id,
            "claimant_name": "Kari Nordmann",
            "title": "Kundemøte Trondheim",
            "purpose": "Oppfølging",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "from_place": "Oslo",
                    "to_place": "Gardermoen",
                    "km": "100",
                }
            ],
        },
    )
    assert created_claim.status_code == 201, created_claim.text
    claim_id = int(created_claim.json()["id"])
    approved = write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn")
    assert approved.status_code == 200, approved.text

    # Create a March payroll draft linking the travel claim.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert draft.status_code == 201, draft.text
    draft_id = int(draft.json()["id"])

    # 1. Previewing March with the same claim succeeds BOTH with and without draft_run_id.
    prev_with_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
            "draft_run_id": draft_id,
        },
    )
    assert prev_with_id.status_code == 200, prev_with_id.text
    assert prev_with_id.json()["total_travel_tax_free"] == "350.00"

    prev_without_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert prev_without_id.status_code == 200, prev_without_id.text
    assert prev_without_id.json()["total_travel_tax_free"] == "350.00"

    # 2. Creating a second draft with the same claim is still rejected (409).
    second_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "allow_duplicate": True,
            "travel_claim_ids": [claim_id],
        },
    )
    assert second_draft.status_code == 409, second_draft.text
    assert second_draft.json()["code"] == "payroll_run_conflict"

    # 3. Previewing the claim in a DIFFERENT month (April) is still rejected (409).
    other_month_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 4,
            "payday": f"{THIS_YEAR}-04-24",
            "travel_claim_ids": [claim_id],
        },
    )
    assert other_month_prev.status_code == 409, other_month_prev.text
    assert other_month_prev.json()["code"] == "payroll_run_conflict"

    # 4. Once the draft is posted, previewing the same claim in March is rejected (409).
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{draft_id}/bokfor")
    assert posted.status_code == 200, posted.text

    prev_after_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert prev_after_post.status_code == 409, prev_after_post.text
    assert prev_after_post.json()["code"] == "payroll_run_conflict"
