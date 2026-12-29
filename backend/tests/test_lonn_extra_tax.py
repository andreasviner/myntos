"""Tests for voluntary extra tax withholding (Frivillig ekstra skattetrekk).

Covers skattebetalingsloven § 5-5 andre ledd end-to-end:
- Pure calculation rules in ``skattetrekk.apply_voluntary_extra_withholding``:
  standing fixed amount, standing minimum percentage (higher and lower than the
  statutory skattekort, verifying the one-way statutory floor), combined amount
  and percentage, zero taxable base, whole-kroner clamping so net pay never drops
  below 0 without reducing below statutory ``base_tax``, and invalid inputs.
- Employee standing settings CRUD, clearing, validation (422), and preservation
  across both manual skattekort updates and Skatteetaten electronic skattekort
  fetches.
- Half-tax (``halv_skatt``) skipping standing extra tax by default while honoring
  explicit per-run overrides, and tax-free June holiday pay skipping standing
  extra tax when ``taxable_base == 0``.
- Per-run overrides on preview, create draft, and PATCH draft (one-off extra,
  explicit disable via ``0`` or ``null``, preserving override across draft edits,
  and clearing back to standing settings).
- Net-pay clamping with preview warning, posted GL (account 2600 / 2930),
  A-melding preview and A02 XML combined negative ``forskuddstrekk``, payslip PDF
  (NB + EN with and without extra withholding, zero ``fnr``), Ansattportal
  endpoints, and role / cross-company boundaries.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.amelding.xmlwriter import AMELDING_NAMESPACE
from myntos.core.config import get_settings
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn import skattetrekk
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from tests.conftest import (
    PASSWORD,
    insert_system_user,
    join_company,
    login_with_password,
    register,
    write,
)
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


class _StubTokenProvider:
    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del scopes, consumer_org, systemuser_org, external_ref
        return "stub-mp-token"


def _login(client: TestClient, email: str) -> None:
    resp = login_with_password(client, email, PASSWORD)
    assert resp.status_code == 200, resp.text


def _seed_employee(
    client: TestClient,
    cid: int,
    *,
    full_name: str = "Kari Ekstraskatt",
    fnr: str = TENOR_FNR_1,
    monthly_salary: str = "50000.00",
    skattekort_prosent: str = "30.00",
    extra_tax_amount: str | None = None,
    extra_tax_min_percent: str | None = None,
    employee_number: str = "101",
) -> int:
    payload: dict[str, Any] = {
        "full_name": full_name,
        "fnr": fnr,
        "employee_number": employee_number,
    }
    if extra_tax_amount is not None:
        payload["extra_tax_amount"] = extra_tax_amount
    if extra_tax_min_percent is not None:
        payload["extra_tax_min_percent"] = extra_tax_min_percent

    emp_resp = write(client, "POST", f"/api/v1/companies/{cid}/lonn/ansatte", json=payload)
    assert emp_resp.status_code == 201, emp_resp.text
    emp_id = int(emp_resp.json()["id"])

    sk_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={
            "skattekort_type": "prosentkort",
            "year": THIS_YEAR,
            "prosent": skattekort_prosent,
        },
    )
    assert sk_resp.status_code == 200, sk_resp.text

    af_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": monthly_salary,
            "occupation_code": "1120105",
        },
    )
    assert af_resp.status_code == 201, af_resp.text
    return emp_id


# --- Pure unit tests: skattetrekk.apply_voluntary_extra_withholding ------------------


def test_voluntary_extra_withholding_one_way_combined_and_clamping() -> None:
    # Fixed extra NOK on top of statutory base tax.
    fixed = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_amount=Decimal("2000.00"),
    )
    assert fixed.total_tax == Decimal("17000.00")
    assert fixed.base_tax == Decimal("15000.00")
    assert fixed.extra_tax == Decimal("2000.00")
    assert fixed.clamped is False

    # Minimum percentage HIGHER than statutory card raises withholding to 40 % (20 000 kr).
    higher_pct = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_min_percent=Decimal("40.00"),
    )
    assert higher_pct.total_tax == Decimal("20000.00")
    assert higher_pct.extra_tax == Decimal("5000.00")
    assert higher_pct.clamped is False

    # Minimum percentage LOWER than statutory card (20 % vs 30 %): statutory floor wins!
    lower_pct = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_min_percent=Decimal("20.00"),
    )
    assert lower_pct.total_tax == Decimal("15000.00")
    assert lower_pct.extra_tax == Decimal("0.00")
    assert lower_pct.clamped is False

    # Both combined when min% > statutory: max(15000, 20000) + 1500 = 21500 (extra 6500).
    both_high = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_amount=Decimal("1500.00"),
        extra_tax_min_percent=Decimal("40.00"),
    )
    assert both_high.total_tax == Decimal("21500.00")
    assert both_high.extra_tax == Decimal("6500.00")

    # Both combined when min% < statutory: max(15000, 10000) + 1500 = 16500 (extra 1500).
    both_low = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_amount=Decimal("1500.00"),
        extra_tax_min_percent=Decimal("20.00"),
    )
    assert both_low.total_tax == Decimal("16500.00")
    assert both_low.extra_tax == Decimal("1500.00")

    # Zero taxable base ignores min_percent.
    zero_base = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("0.00"),
        taxable_base=Decimal("0.00"),
        extra_tax_min_percent=Decimal("40.00"),
    )
    assert zero_base.total_tax == Decimal("0.00")
    assert zero_base.extra_tax == Decimal("0.00")

    # Clamping: cash before tax is 20 000.75, base tax is 15 000, desired extra is 10 000.
    # Clamped down to whole kroner 20 000.00 so net pay (0.75) stays >= 0.
    clamped = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("20000.75"),
        extra_tax_amount=Decimal("10000.00"),
        max_payable_before_tax=Decimal("20000.75"),
    )
    assert clamped.total_tax == Decimal("20000.00")
    assert clamped.extra_tax == Decimal("5000.00")
    assert clamped.clamped is True
    assert Decimal("20000.75") - clamped.total_tax >= Decimal("0.00")

    # Statutory floor holds even if cash before tax is already below base_tax (e.g. high benefits).
    below_floor = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("18000.00"),
        taxable_base=Decimal("40000.00"),
        extra_tax_amount=Decimal("2000.00"),
        max_payable_before_tax=Decimal("15000.00"),
    )
    assert below_floor.total_tax == Decimal("18000.00")
    assert below_floor.extra_tax == Decimal("0.00")
    assert below_floor.clamped is True

    # Invalid inputs raise InvalidPayrollDataError.
    with pytest.raises(InvalidPayrollDataError):
        skattetrekk.apply_voluntary_extra_withholding(
            base_tax=Decimal("15000.00"),
            taxable_base=Decimal("50000.00"),
            extra_tax_amount=Decimal("-1.00"),
        )
    with pytest.raises(InvalidPayrollDataError):
        skattetrekk.apply_voluntary_extra_withholding(
            base_tax=Decimal("15000.00"),
            taxable_base=Decimal("50000.00"),
            extra_tax_min_percent=Decimal("-5.00"),
        )
    with pytest.raises(InvalidPayrollDataError):
        skattetrekk.apply_voluntary_extra_withholding(
            base_tax=Decimal("15000.00"),
            taxable_base=Decimal("50000.00"),
            extra_tax_min_percent=Decimal("100.01"),
        )


# --- Standing settings, validation, and skattekort refresh preservation ---------------


def test_standing_extra_tax_crud_validation_and_skattekort_refresh_preservation(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del payroll_pii_key
    session = register(client, "ekstraskatt-crud@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Ekstraskatt AS")
    cid = int(company["id"])

    # Invalid standing values rejected with 422.
    for bad_payload in (
        {"full_name": "Neg Beløp", "fnr": TENOR_FNR_1, "extra_tax_amount": "-50.00"},
        {"full_name": "Null Prosent", "fnr": TENOR_FNR_1, "extra_tax_min_percent": "0"},
        {"full_name": "Neg Prosent", "fnr": TENOR_FNR_1, "extra_tax_min_percent": "-10"},
        {"full_name": "Over 100", "fnr": TENOR_FNR_1, "extra_tax_min_percent": "100.5"},
    ):
        resp = write(client, "POST", f"/api/v1/companies/{cid}/lonn/ansatte", json=bad_payload)
        assert resp.status_code == 422, f"{bad_payload}: {resp.text}"
        assert resp.json()["code"] == "invalid_payroll_data"

    # Create employee with standing fixed amount and minimum percentage.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Ola Frivillig",
            "fnr": TENOR_FNR_1,
            "extra_tax_amount": "1 500,00",
            "extra_tax_min_percent": "40,0",
        },
    )
    assert created.status_code == 201, created.text
    emp_body = created.json()
    emp_id = int(emp_body["id"])
    assert emp_body["extra_tax_amount"] == "1500.00"
    assert emp_body["extra_tax_min_percent"] == "40.00"

    # Manual skattekort update does NOT touch standing extra tax fields.
    manual_sk = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
    )
    assert manual_sk.status_code == 200, manual_sk.text
    assert manual_sk.json()["extra_tax_amount"] == "1500.00"
    assert manual_sk.json()["extra_tax_min_percent"] == "40.00"

    # Skatteetaten electronic skattekort fetch updates official fields AND preserves
    # standing extra_tax_amount / extra_tax_min_percent!
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))
    monkeypatch.setenv(
        "SKATTEETATEN_SKATTEKORT_API_BASE_URL", "https://skattekort.test/api/forskudd"
    )
    get_settings.cache_clear()
    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _cfg=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _StubTokenProvider)

    def skattekort_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/forskudd/bestillSkattekort":
            return httpx.Response(200, json={"bestillingsreferanse": "BR99001"})
        if (
            request.method == "GET"
            and request.url.path == "/api/forskudd/skattekortTilArbeidsgiver/svar/BR99001"
        ):
            return httpx.Response(
                200,
                json={
                    "arbeidsgiver": [
                        {
                            "arbeidsgiveridentifikator": {"organisasjonsnummer": "910000012"},
                            "arbeidstaker": [
                                {
                                    "arbeidstakeridentifikator": TENOR_FNR_1,
                                    "resultatForSkattekort": "skattekortopplysningerOK",
                                    "inntektsaar": THIS_YEAR,
                                    "skattekort": {
                                        "utstedtDato": f"{THIS_YEAR}-01-05",
                                        "skattekortidentifikator": 88001,
                                        "forskuddstrekk": [
                                            {
                                                "trekkode": "loennFraHovedarbeidsgiver",
                                                "trekktabell": {
                                                    "tabellnummer": "8000",
                                                    "prosentsats": 34,
                                                    "antallMaanederForTrekk": 10.5,
                                                },
                                            }
                                        ],
                                    },
                                }
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(skattekort_handler)),
    )

    fetched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert fetched.status_code == 200, fetched.text
    fetched_emp = fetched.json()["employees"][0]
    assert fetched_emp["skattekort_type"] == "tabellkort"
    assert fetched_emp["skattekort_tabell"] == "8000"
    assert fetched_emp["skattekort_source"] == "skatteetaten"
    assert fetched_emp["extra_tax_amount"] == "1500.00"
    assert fetched_emp["extra_tax_min_percent"] == "40.00"

    # PATCH employee: 0 normalizes extra_tax_amount to None; clear_extra_tax_min_percent clears %.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"extra_tax_amount": "0", "clear_extra_tax_min_percent": True},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["extra_tax_amount"] is None
    assert patched.json()["extra_tax_min_percent"] is None

    # Invalid PATCH values rejected with 422.
    bad_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"extra_tax_min_percent": "0"},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "invalid_payroll_data"


# --- Standing rules, halv_skatt, June tax-free, overrides, draft PATCH & clamping -----


def test_preview_overrides_halv_skatt_june_draft_patch_and_clamping(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(client, "ekstraskatt-run@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000101", name="Trekktest AS")
    cid = int(company["id"])

    # Emp 1: 50 000 kr, 30 % skattekort (15 000 kr base), standing min 40 % + 1 000 kr.
    # Normal month: max(15 000, 20 000) + 1 000 = 21 000 kr (extra = 6 000 kr).
    e1_id = _seed_employee(
        client,
        cid,
        full_name="Kari Kombinert",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        skattekort_prosent="30.00",
        extra_tax_amount="1000.00",
        extra_tax_min_percent="40.00",
        employee_number="1",
    )
    # Emp 2: 50 000 kr, 30 % skattekort (15 000 kr base), standing min 20 % (LOWER than card!).
    # Statutory skattekort must win -> 15 000 kr total, 0 kr extra.
    e2_id = _seed_employee(
        client,
        cid,
        full_name="Per Lavprosent",
        fnr=TENOR_FNR_2,
        monthly_salary="50000.00",
        skattekort_prosent="30.00",
        extra_tax_min_percent="20.00",
        employee_number="2",
    )

    # 1. Normal March preview: both standing rules behave as expected.
    march = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert march.status_code == 200, march.text
    lines_by_emp = {int(ln["employee_id"]): ln for ln in march.json()["lines"]}
    assert lines_by_emp[e1_id]["forskuddstrekk"] == "21000.00"
    assert lines_by_emp[e1_id]["extra_forskuddstrekk"] == "6000.00"
    assert lines_by_emp[e1_id]["net_pay"] == "29000.00"
    assert lines_by_emp[e2_id]["forskuddstrekk"] == "15000.00"
    assert lines_by_emp[e2_id]["extra_forskuddstrekk"] == "0.00"

    # 2. December half-tax (halv_skatt=True): standing extra tax is skipped by default
    # (30 % halved = 7 500 kr), NOT silently defeating half-tax!
    dec_default = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": THIS_YEAR, "month": 12, "payday": f"{THIS_YEAR}-12-15", "halv_skatt": True},
    )
    assert dec_default.status_code == 200, dec_default.text
    dec_lines = {int(ln["employee_id"]): ln for ln in dec_default.json()["lines"]}
    assert dec_lines[e1_id]["forskuddstrekk"] == "7500.00"
    assert dec_lines[e1_id]["extra_forskuddstrekk"] == "0.00"

    # Explicit per-run override on a halv_skatt run IS honored!
    dec_override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 12,
            "payday": f"{THIS_YEAR}-12-15",
            "halv_skatt": True,
            "overrides": [
                {"employee_id": e1_id, "extra_tax_amount": "2500.00"},
                {"employee_id": e2_id, "extra_tax_min_percent": "25.00"},
            ],
        },
    )
    assert dec_override.status_code == 200, dec_override.text
    dec_ov_lines = {int(ln["employee_id"]): ln for ln in dec_override.json()["lines"]}
    assert dec_ov_lines[e1_id]["forskuddstrekk"] == "10000.00"
    assert dec_ov_lines[e1_id]["extra_forskuddstrekk"] == "2500.00"
    # 25 % of 50 000 = 12 500 > 7 500 half-tax -> +5 000 extra!
    assert dec_ov_lines[e2_id]["forskuddstrekk"] == "12500.00"
    assert dec_ov_lines[e2_id]["extra_forskuddstrekk"] == "5000.00"

    # 3. June tax-free feriepenger run (taxable_base == 0): standing extra tax is 0.
    june_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 6,
            "payday": f"{THIS_YEAR}-06-25",
            "is_june_settlement": True,
            "overrides": [
                {
                    "employee_id": e1_id,
                    "base_salary": "50000.00",
                    "vacation_deduction": "50000.00",
                    "holiday_pay_payout": "60000.00",
                }
            ],
        },
    )
    assert june_prev.status_code == 200, june_prev.text
    june_e1 = next(ln for ln in june_prev.json()["lines"] if int(ln["employee_id"]) == e1_id)
    assert june_e1["forskuddstrekk"] == "0.00"
    assert june_e1["extra_forskuddstrekk"] == "0.00"

    # 4. Per-run override: disable standing extra tax for Emp 1 via 0 / null, and set
    # one-off extra tax for Emp 2 (without changing either employee's standing settings).
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 4,
            "payday": f"{THIS_YEAR}-04-25",
            "overrides": [
                {
                    "employee_id": e1_id,
                    "extra_tax_amount": "0",
                    "extra_tax_min_percent": None,
                },
                {
                    "employee_id": e2_id,
                    "extra_tax_amount": "3000.00",
                },
            ],
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft = draft_resp.json()
    run_id = int(draft["id"])
    draft_lines = {int(ln["employee_id"]): ln for ln in draft["lines"]}
    # Emp 1 explicitly disabled -> statutory 15 000 kr floor, 0 kr extra, persisted 0.00 overrides.
    assert draft_lines[e1_id]["forskuddstrekk"] == "15000.00"
    assert draft_lines[e1_id]["extra_forskuddstrekk"] == "0.00"
    assert draft_lines[e1_id]["extra_tax_override_amount"] == "0.00"
    assert draft_lines[e1_id]["extra_tax_override_min_percent"] == "0.00"
    # Emp 2 one-off +3 000 kr -> 18 000 kr total, 3 000 kr extra.
    assert draft_lines[e2_id]["forskuddstrekk"] == "18000.00"
    assert draft_lines[e2_id]["extra_forskuddstrekk"] == "3000.00"
    assert draft_lines[e2_id]["extra_tax_override_amount"] == "3000.00"
    assert draft_lines[e2_id]["extra_tax_override_min_percent"] is None

    # Confirm employee standing fields were NOT mutated by per-run overrides.
    emp_list = {int(e["id"]): e for e in client.get(f"/api/v1/companies/{cid}/lonn/ansatte").json()}
    assert emp_list[e1_id]["extra_tax_amount"] == "1000.00"
    assert emp_list[e1_id]["extra_tax_min_percent"] == "40.00"
    assert emp_list[e2_id]["extra_tax_amount"] is None
    assert emp_list[e2_id]["extra_tax_min_percent"] == "20.00"

    # 5. PATCH draft payday only: persisted overrides stay intact!
    patch_keep = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"payday": f"{THIS_YEAR}-04-24"},
    )
    assert patch_keep.status_code == 200, patch_keep.text
    keep_lines = {int(ln["employee_id"]): ln for ln in patch_keep.json()["lines"]}
    assert keep_lines[e1_id]["extra_forskuddstrekk"] == "0.00"
    assert keep_lines[e2_id]["extra_forskuddstrekk"] == "3000.00"

    # 6. PATCH draft clearing Emp 1's overrides restores standing 40 % + 1 000 (extra 6 000)!
    patch_clear = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={
            "overrides": [
                {
                    "employee_id": e1_id,
                    "clear_extra_tax_amount_override": True,
                    "clear_extra_tax_min_percent_override": True,
                }
            ]
        },
    )
    assert patch_clear.status_code == 200, patch_clear.text
    clear_lines = {int(ln["employee_id"]): ln for ln in patch_clear.json()["lines"]}
    assert clear_lines[e1_id]["extra_tax_override_amount"] is None
    assert clear_lines[e1_id]["extra_tax_override_min_percent"] is None
    assert clear_lines[e1_id]["forskuddstrekk"] == "21000.00"
    assert clear_lines[e1_id]["extra_forskuddstrekk"] == "6000.00"
    # Emp 2's override is still preserved.
    assert clear_lines[e2_id]["extra_forskuddstrekk"] == "3000.00"

    # 7. Net-pay clamping on preview: requesting 40 000 kr extra on 50 000 kr salary (15 000 base)
    # clamps total withholding to 50 000 kr (extra 35 000 kr), net_pay == 0.00, with warning.
    clamp_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 5,
            "payday": f"{THIS_YEAR}-05-25",
            "overrides": [
                {
                    "employee_id": e2_id,
                    "extra_tax_amount": "40000.00",
                }
            ],
        },
    )
    assert clamp_prev.status_code == 200, clamp_prev.text
    clamp_body = clamp_prev.json()
    clamp_e2 = next(ln for ln in clamp_body["lines"] if int(ln["employee_id"]) == e2_id)
    assert clamp_e2["forskuddstrekk"] == "50000.00"
    assert clamp_e2["extra_forskuddstrekk"] == "35000.00"
    assert clamp_e2["net_pay"] == "0.00"
    assert any("begrenset" in w and "Per Lavprosent" in w for w in clamp_body["warnings"])

    # 8. Invalid negative or >100 per-run override returns 422.
    for bad_ov in (
        {"employee_id": e2_id, "extra_tax_amount": "-100.00"},
        {"employee_id": e2_id, "extra_tax_min_percent": "-1.00"},
        {"employee_id": e2_id, "extra_tax_min_percent": "101.00"},
    ):
        bad_prev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={
                "year": THIS_YEAR,
                "month": 5,
                "payday": f"{THIS_YEAR}-05-25",
                "overrides": [bad_ov],
            },
        )
        assert bad_prev.status_code == 422, f"{bad_ov}: {bad_prev.text}"
        assert bad_prev.json()["code"] == "invalid_payroll_data"


# --- Posted GL (2600), A-melding XML, Payslip PDF (NB+EN), Ansattportal & RBAC --------


def test_posted_gl_amelding_payslip_pdf_ansattportal_and_boundaries(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    owner_email = "ekstraskatt-full@example.no"
    viewer_email = "ansatt-ekstra@example.no"
    neighbor_email = "nabo-ekstra@example.no"

    session = register(client, owner_email, full_name="Eier Lønn")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000403", name="Komplett Trekk AS")
    cid = int(company["id"])

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000446",
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )

    # Employee A: 50 000 kr, 30 % skattekort (15 000 base) + 2 500 kr standing extra = 17 500 kr.
    emp_a_id = _seed_employee(
        client,
        cid,
        full_name="Kari Ekstratrekk",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        skattekort_prosent="30.00",
        extra_tax_amount="2500.00",
        employee_number="1",
    )
    # Employee B: 50 000 kr, 30 % skattekort (15 000 base), no extra tax -> 15 000 kr.
    emp_b_id = _seed_employee(
        client,
        cid,
        full_name="Per Standardtrekk",
        fnr=TENOR_FNR_2,
        monthly_salary="50000.00",
        skattekort_prosent="30.00",
        employee_number="2",
    )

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
    posted_body = posted.json()
    assert posted_body["status"] == "bokfort"
    # Combined forskuddstrekk: 17 500 + 15 000 = 32 500; combined net pay: 32 500 + 35 000 = 67 500.
    assert posted_body["total_forskuddstrekk"] == "32500.00"
    assert posted_body["total_net"] == "67500.00"

    # 1. Verify posted GL voucher: 2600 credit == 32 500.00, 2930 credit == 67 500.00, balanced.
    tx_pk = int(posted_body["transaction_pk"])
    voucher = client.get(f"/api/v1/companies/{cid}/bilag/{tx_pk}")
    assert voucher.status_code == 200, voucher.text
    v_lines = voucher.json()["lines"]
    by_acct = {ln["account_number"]: ln for ln in v_lines}
    assert Decimal(by_acct["2600"]["credit"]) == Decimal("32500.00")
    assert Decimal(by_acct["2930"]["credit"]) == Decimal("67500.00")
    assert sum(Decimal(ln["debit"]) for ln in v_lines) == sum(
        Decimal(ln["credit"]) for ln in v_lines
    )

    # 2. Verify A-melding preview & A02 XML contain combined negative forskuddstrekk.
    am_prev = client.get(
        f"/api/v1/companies/{cid}/amelding/forhandsvis",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert am_prev.status_code == 200, am_prev.text
    am_by_name = {r["full_name"]: r for r in am_prev.json()["inntektsmottakere"]}
    assert am_by_name["Kari Ekstratrekk"]["forskuddstrekk"] == "-17500.00"
    assert am_by_name["Per Standardtrekk"]["forskuddstrekk"] == "-15000.00"

    am_xml = client.get(
        f"/api/v1/companies/{cid}/amelding/xml",
        params={"year": THIS_YEAR, "month": 3},
    )
    assert am_xml.status_code == 200, am_xml.text
    root = ET.fromstring(am_xml.content)  # noqa: S314
    ns = {"a": AMELDING_NAMESPACE}
    # Employee A splits into ordinaert (-15000) + frivillig (-2500); Employee B has -15000.
    tax_entries = sorted(
        (
            el.findtext("a:beskrivelse", default="", namespaces=ns),
            el.findtext("a:beloep", default="", namespaces=ns),
        )
        for el in root.findall(".//a:inntektsmottaker/a:forskuddstrekk", namespaces=ns)
    )
    assert tax_entries == [("", "-15000"), ("frivillig", "-2500"), ("ordinaert", "-15000")]
    assert (
        root.findtext(
            "a:Leveranse/a:oppgave/a:betalingsinformasjon/"
            "a:sumForskuddstrekkPerLoennsutbetalingsdato/a:beloep",
            namespaces=ns,
        )
        == "32500"
    )

    # 3. Verify Payslip PDFs (NB + EN): extra-tax sub-note appears ONLY when extra > 0.
    line_a = next(ln for ln in posted_body["lines"] if int(ln["employee_id"]) == emp_a_id)
    line_b = next(ln for ln in posted_body["lines"] if int(ln["employee_id"]) == emp_b_id)
    assert line_a["extra_forskuddstrekk"] == "2500.00"
    assert line_b["extra_forskuddstrekk"] == "0.00"

    pdf_a_nb = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line_a['id']}/pdf"
    )
    assert pdf_a_nb.status_code == 200
    text_a_nb = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_a_nb.content)).pages
    )
    assert "17 500,00" in text_a_nb
    assert "inkl. frivillig ekstra trekk" in text_a_nb
    assert "2 500,00" in text_a_nb
    assert TENOR_FNR_1 not in text_a_nb

    pdf_a_en = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line_a['id']}/pdf",
        headers={"Accept-Language": "en"},
    )
    assert pdf_a_en.status_code == 200
    text_a_en = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_a_en.content)).pages
    )
    assert "incl. voluntary extra withholding" in text_a_en
    assert TENOR_FNR_1 not in text_a_en

    pdf_b_nb = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line_b['id']}/pdf"
    )
    assert pdf_b_nb.status_code == 200
    text_b_nb = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_b_nb.content)).pages
    )
    assert "15 000,00" in text_b_nb
    assert "inkl. frivillig ekstra trekk" not in text_b_nb
    assert TENOR_FNR_2 not in text_b_nb

    # 4. Ansattportal & role boundaries: link a viewer user to Employee A.
    join_company(client, cid, email=viewer_email, role="viewer", full_name="Kari Ekstratrekk")
    viewer_user_id = int(client.get("/api/v1/auth/me").json()["user"]["id"])

    # Viewer cannot mutate employee extra tax or create/preview payroll runs (403).
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_a_id}",
            json={"extra_tax_amount": "5000.00"},
        ).status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={"year": THIS_YEAR, "month": 4, "payday": f"{THIS_YEAR}-04-25"},
        ).status_code
        == 403
    )

    # Owner links viewer to Employee A.
    write(client, "POST", "/api/v1/auth/logout")
    _login(client, owner_email)
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_a_id}/bruker",
            json={"user_id": viewer_user_id},
        ).status_code
        == 200
    )

    # Viewer checks own Ansattportal profile, payslips, and overview.
    write(client, "POST", "/api/v1/auth/logout")
    _login(client, viewer_email)
    prof = client.get(f"/api/v1/companies/{cid}/min-lonn/profil")
    assert prof.status_code == 200, prof.text
    assert prof.json()["extra_tax_amount"] == "2500.00"
    assert prof.json()["extra_tax_min_percent"] is None

    slips = client.get(f"/api/v1/companies/{cid}/min-lonn/lonnsslipper")
    assert slips.status_code == 200, slips.text
    assert slips.json()["payslips"][0]["forskuddstrekk"] == "17500.00"
    assert slips.json()["payslips"][0]["extra_forskuddstrekk"] == "2500.00"

    overview = client.get(f"/api/v1/companies/{cid}/ansatt/oversikt")
    assert overview.status_code == 200, overview.text
    assert overview.json()["latest_payslip"]["extra_forskuddstrekk"] == "2500.00"

    # 5. Cross-company isolation: another company's owner cannot edit Employee A.
    write(client, "POST", "/api/v1/auth/logout")
    other_session = register(client, neighbor_email, full_name="Nabo Eier")
    other_org = other_session["memberships"][0]["organization_id"]
    other_comp = create_company(client, other_org, orgnr="910000306", name="Nabo Trekk AS")
    other_cid = int(other_comp["id"])

    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{other_cid}/lonn/ansatte/{emp_a_id}",
            json={"extra_tax_amount": "9999.00"},
        ).status_code
        == 404
    )
    assert write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_a_id}",
        json={"extra_tax_amount": "9999.00"},
    ).status_code in {403, 404}


# --- Target total withholding override & opt-in payroll settings toggle ---------------


def test_target_total_tax_unit_enforces_statutory_floor_and_clamping() -> None:
    # Target higher than skattekort computes exact extra_tax and supersedes standing inputs.
    higher = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        extra_tax_amount=Decimal("1000.00"),
        extra_tax_min_percent=Decimal("50.00"),
        target_total_tax=Decimal("20000.00"),
        employee_name="Kari Nordmann",
    )
    assert higher.total_tax == Decimal("20000.00")
    assert higher.base_tax == Decimal("15000.00")
    assert higher.extra_tax == Decimal("5000.00")
    assert higher.clamped is False

    # Target equal to skattekort produces zero extra tax.
    exact = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("50000.00"),
        target_total_tax=Decimal("15000.00"),
    )
    assert exact.total_tax == Decimal("15000.00")
    assert exact.extra_tax == Decimal("0.00")
    assert exact.clamped is False

    # Target below skattekort is forbidden under skattebetalingsloven § 5-5.
    with pytest.raises(InvalidPayrollDataError, match="skattebetalingsloven § 5-5"):
        skattetrekk.apply_voluntary_extra_withholding(
            base_tax=Decimal("15000.00"),
            taxable_base=Decimal("50000.00"),
            target_total_tax=Decimal("14999.00"),
            employee_name="Kari Nordmann",
        )

    # Negative target is rejected.
    with pytest.raises(InvalidPayrollDataError):
        skattetrekk.apply_voluntary_extra_withholding(
            base_tax=Decimal("0.00"),
            taxable_base=Decimal("0.00"),
            target_total_tax=Decimal("-100.00"),
        )

    # Clamping still protects against negative net pay.
    clamped = skattetrekk.apply_voluntary_extra_withholding(
        base_tax=Decimal("15000.00"),
        taxable_base=Decimal("20000.00"),
        target_total_tax=Decimal("25000.00"),
        max_payable_before_tax=Decimal("20000.00"),
    )
    assert clamped.total_tax == Decimal("20000.00")
    assert clamped.extra_tax == Decimal("5000.00")
    assert clamped.clamped is True


def test_manual_tax_withholding_settings_toggle_and_target_override_flow(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(client, "target-skatt@example.no", full_name="Eier Skatt")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000500", name="Måltrekk AS")
    cid = int(company["id"])

    # Default setting is False (opt-in column hidden).
    default_settings = client.get(f"/api/v1/companies/{cid}/lonn/innstillinger")
    assert default_settings.status_code == 200, default_settings.text
    assert default_settings.json()["show_manual_tax_withholding"] is False

    base_settings = {
        "underenhet_orgnr": "910000543",
        "aga_zone": "1",
        "aga_beregningsregel": "generelleNaeringer",
        "default_feriepenger_rate": "0.1200",
        "otp_rate": "0.0200",
        "default_payday_day": 25,
    }
    # Toggle ON.
    enabled = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={**base_settings, "show_manual_tax_withholding": True},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["show_manual_tax_withholding"] is True

    # Omitting show_manual_tax_withholding in PUT preserves the existing value.
    preserved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={**base_settings, "default_payday_day": 20},
    )
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["show_manual_tax_withholding"] is True
    assert preserved.json()["default_payday_day"] == 20

    # Employee with 50 000 kr, 30 % skattekort (15 000 kr statutory) + 1 000 kr standing extra.
    emp_id = _seed_employee(
        client,
        cid,
        full_name="Ola Måltrekk",
        fnr=TENOR_FNR_1,
        monthly_salary="50000.00",
        skattekort_prosent="30.00",
        extra_tax_amount="1000.00",
        employee_number="1",
    )

    # Preview with target_forskuddstrekk = 20 000 supersedes standing 1 000 extra -> 20 000 total.
    prev_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-20",
            "overrides": [{"employee_id": emp_id, "target_forskuddstrekk": "20 000"}],
        },
    )
    assert prev_ok.status_code == 200, prev_ok.text
    prev_line = prev_ok.json()["lines"][0]
    assert prev_line["forskuddstrekk"] == "20000.00"
    assert prev_line["extra_forskuddstrekk"] == "5000.00"
    assert prev_line["target_forskuddstrekk_override"] == "20000.00"
    assert prev_line["net_pay"] == "30000.00"

    # Below skattekort minimum (10 000 < 15 000) is refused with localized NB and EN 422 errors.
    prev_low_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-20",
            "overrides": [{"employee_id": emp_id, "target_forskuddstrekk": "10000"}],
        },
    )
    assert prev_low_nb.status_code == 422
    assert "skattebetalingsloven § 5-5" in prev_low_nb.json()["detail"]

    prev_low_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        headers={"Accept-Language": "en"},
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-20",
            "overrides": [{"employee_id": emp_id, "target_forskuddstrekk": "10000"}],
        },
    )
    assert prev_low_en.status_code == 422
    assert "cannot be lower than the tax card (15000 NOK)" in prev_low_en.json()["detail"]

    # Combining target_forskuddstrekk with positive per-run extra_tax_amount fails cleanly.
    prev_conflict = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        headers={"Accept-Language": "en"},
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-20",
            "overrides": [
                {
                    "employee_id": emp_id,
                    "target_forskuddstrekk": "20000",
                    "extra_tax_amount": "500",
                }
            ],
        },
    )
    assert prev_conflict.status_code == 422
    assert "Cannot combine" in prev_conflict.json()["detail"]

    # Create draft with target_forskuddstrekk = 20 000, preserve on unrelated PATCH, then clear.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-20",
            "overrides": [{"employee_id": emp_id, "target_forskuddstrekk": "20000"}],
        },
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])
    assert draft.json()["lines"][0]["target_forskuddstrekk_override"] == "20000.00"
    assert draft.json()["lines"][0]["forskuddstrekk"] == "20000.00"

    # Unrelated draft edit (payday only) preserves target_forskuddstrekk_override.
    patched_payday = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"payday": f"{THIS_YEAR}-03-25"},
    )
    assert patched_payday.status_code == 200, patched_payday.text
    assert patched_payday.json()["lines"][0]["target_forskuddstrekk_override"] == "20000.00"
    assert patched_payday.json()["lines"][0]["forskuddstrekk"] == "20000.00"

    # Update target to 22 000.
    patched_target = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"overrides": [{"employee_id": emp_id, "target_forskuddstrekk": "22000"}]},
    )
    assert patched_target.status_code == 200, patched_target.text
    assert patched_target.json()["lines"][0]["target_forskuddstrekk_override"] == "22000.00"
    assert patched_target.json()["lines"][0]["forskuddstrekk"] == "22000.00"
    assert patched_target.json()["lines"][0]["extra_forskuddstrekk"] == "7000.00"

    # Clearing target reverts to skattekort (15 000) + standing extra (1 000) = 16 000.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"overrides": [{"employee_id": emp_id, "clear_target_forskuddstrekk_override": True}]},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["lines"][0]["target_forskuddstrekk_override"] is None
    assert cleared.json()["lines"][0]["forskuddstrekk"] == "16000.00"
    assert cleared.json()["lines"][0]["extra_forskuddstrekk"] == "1000.00"

    # Toggle OFF works explicitly.
    disabled = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={**base_settings, "show_manual_tax_withholding": False},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["show_manual_tax_withholding"] is False
