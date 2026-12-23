"""Comprehensive unit and HTTP API tests for Norwegian fixed-salary payroll (lønn).

Covers:
- 2026 AGA zones (1, 1a with 850 000 kr / 24 285 714.29 kr fribeløp cap vs. primary sector,
  2, 3, 4, 4a, 5), next-business-day forskuddstrekk due date (2026 reform), and bimonthly AGA.
- 2025-2027 skattetrekk engine: exact Skatteetaten monthly tables (8000/8010/8100/9010/
  6300 Finnmark/7150 12-month/7100 alias, linear above 200k/mnd, strict unknown-year error),
  prosentkort, frikort (under and 50 % over limit), kildeskatt (no half-tax, taxes June
  holiday pay), missing card 50 % fallback, and Nov/Dec halv skatt.
- Feriepenger accrual (10.2 %, 12.0 %, 12.5 %, 14.3 %, age-60+ +2.3 % capped at 6G = 819 294 kr).
- Employee fnr validation (real, D-nr, Tenor), Fernet encryption, HMAC deduplication, and
  503 fail-closed when no key is configured.
- End-to-end API: settings, employee/employment CRUD, Rule 5 bank_account refusal for agent keys,
  Skatteetaten Skattekort fetch (stubbed httpx + key_send 202 hold), manual tax card fallback,
  preview, draft create/delete, immutable LONN posting (verifying NO 1950 account is ever created),
  June feriepenger settlement, monthly period locks, reversal with written reason, and GDPR-safe
  payslip PDF (no fnr, unencrypted).
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.core.config import get_settings
from myntos.domain.lonn import aga, feriepenger, pii, skattetrekk
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import InvalidPayrollDataError, PayrollPiiNotAvailableError
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.server_errors.recorder import RECORDER
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from tests.conftest import TEST_ORIGIN, agent_header, insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

# Valid Norwegian 11-digit synthetic (Tenor) test numbers.
TENOR_FNR_1 = "26829398612"  # Born 1993-02-26 (month +80 = 82)
TENOR_FNR_2 = "08866995401"  # Born 1969-06-08 (month +80 = 86)


def _make_valid_fnr(dd: int, mm: int, yy: int, ind: int) -> str:
    """Construct a mod-11 valid 11-digit Norwegian fnr/dnr/Tenor number for tests."""
    w1 = (3, 7, 6, 1, 8, 9, 4, 5, 2)
    w2 = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
    for seq in range(ind, 1000):
        base = f"{dd:02d}{mm:02d}{yy:02d}{seq:03d}"
        d = [int(c) for c in base]
        k1 = 11 - (sum(a * b for a, b in zip(d, w1, strict=True)) % 11)
        if k1 == 11:
            k1 = 0
        if k1 == 10:
            continue
        k2 = 11 - (sum(a * b for a, b in zip([*d, k1], w2, strict=True)) % 11)
        if k2 == 11:
            k2 = 0
        if k2 == 10:
            continue
        return f"{base}{k1}{k2}"
    raise AssertionError("could not construct valid fnr")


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


# --- Pure unit tests: 2026 AGA, due dates, skattetrekk, feriepenger, PII ---------------


def test_aga_2026_zones_and_zone_1a_fribelop_split() -> None:
    assert aga.aga_rate("1", year=2026) == Decimal("0.1410")
    assert aga.aga_rate("1a", year=2026) == Decimal("0.1060")
    assert aga.aga_rate("2", year=2026) == Decimal("0.1060")
    assert aga.aga_rate("3", year=2026) == Decimal("0.0640")
    assert aga.aga_rate("4", year=2026) == Decimal("0.0510")
    assert aga.aga_rate("4a", year=2026, beregningsregel="generelleNaeringer") == Decimal("0.0790")
    assert aga.aga_rate("4a", year=2026, beregningsregel="landbruk") == Decimal("0.0510")
    assert aga.aga_rate("5", year=2026) == Decimal("0.0000")

    # Zone 1a cap: 850 000 / 0.035 = 24 285 714.29 kr base for generelleNaeringer.
    split = aga.compute_aga(
        Decimal("200000.00"),
        zone="1a",
        year=2026,
        beregningsregel="generelleNaeringer",
        ytd_zone_1a_basis=Decimal("24200000.00"),
    )
    assert split.low_basis == Decimal("85714.29")
    assert split.high_basis == Decimal("114285.71")
    assert split.amount == (
        Decimal("85714.29") * Decimal("0.1060") + Decimal("114285.71") * Decimal("0.1410")
    ).quantize(Decimal("0.01"))

    # Primary sector (landbruk) in zone 1a stays flat 10.6 % even above 24.3M.
    farm = aga.compute_aga(
        Decimal("200000.00"),
        zone="1a",
        year=2026,
        beregningsregel="landbruk",
        ytd_zone_1a_basis=Decimal("30000000.00"),
    )
    assert farm.amount == Decimal("21200.00")
    assert farm.high_basis == Decimal("0.00")

    # Zone 5 pays 0 kr AGA, and 2027 rates are supported while unknown years fail explicitly.
    north = aga.compute_aga(Decimal("100000.00"), zone="5", year=2026)
    assert north.amount == Decimal("0.00")
    assert aga.aga_rate("1", year=2027) == Decimal("0.1410")
    assert aga.aga_rate("4a", year=2027, beregningsregel="landbruk") == Decimal("0.0510")
    with pytest.raises(InvalidPayrollDataError, match="2028"):
        aga.aga_rate("1", year=2028)
    with pytest.raises(InvalidPayrollDataError, match="2024"):
        aga.aga_rate("1", year=2024)


def test_2026_forskuddstrekk_next_business_day_and_bimonthly_aga_due_dates() -> None:
    # Friday 2026-03-27 -> next Norwegian business day is Monday 2026-03-30.
    assert aga.forskuddstrekk_due_date(date(2026, 3, 27)) == date(2026, 3, 30)
    # Wednesday 2026-04-01 before Maundy Thursday (Apr 2), Good Friday (Apr 3), Easter Mon (Apr 6)
    # -> Tuesday 2026-04-07!
    assert aga.forskuddstrekk_due_date(date(2026, 4, 1)) == date(2026, 4, 7)

    # Bimonthly AGA due dates (15 Mar 2026 is Sunday -> Monday 16 Mar 2026).
    assert aga.bimonthly_aga_due_date(2026, 1) == date(2026, 3, 16)
    assert aga.bimonthly_aga_due_date(2026, 2) == date(2026, 3, 16)
    assert aga.bimonthly_aga_due_date(2026, 3) == date(2026, 5, 15)
    assert aga.bimonthly_aga_due_date(2026, 11) == date(2027, 1, 15)
    assert aga.bimonthly_aga_due_date(2026, 12) == date(2027, 1, 15)


def test_2026_skattetrekk_tables_frikort_kildeskatt_halv_skatt_and_fallback() -> None:
    # Exact Skatteetaten published monthly table values for tabell 8000 at 50 000 kr
    # across 2025, 2026, and 2027 (no silent 2026 fallback!).
    t8000_2025 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000", prosent=Decimal("34.00")),
        year=2025,
    )
    t8000 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000", prosent=Decimal("34.00")),
        year=2026,
    )
    t8000_2027 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000", prosent=Decimal("34.00")),
        year=2027,
    )
    assert t8000_2025.amount == Decimal("14476.00")
    assert t8000.amount == Decimal("14184.00")
    assert t8000_2027.amount == Decimal("13912.00")

    # 100 kr bracket floor: 50 099.99 kr uses the 50 000 kr bracket; below min_grunnlag is 0 kr.
    assert skattetrekk.compute_tabelltrekk(
        Decimal("50099.99"), tabellnummer="8000", year=2026
    ) == Decimal("14184.00")
    assert skattetrekk.compute_tabelltrekk(
        Decimal("8000.00"), tabellnummer="8000", year=2026
    ) == Decimal("0.00")

    # Skatteetaten 2025+ numbering: 8000-8400 are deduction tables (8010 = -10k, 8100 = -100k),
    # 9010-9400 are addition tables (9010 = +10k), 6300 is Finnmark 10.5m, 7150 is 12m.
    t8010 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8010"),
        year=2026,
    )
    t8100 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8100"),
        year=2026,
    )
    t9010 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="9010"),
        year=2026,
    )
    t6300 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="6300"),
        year=2026,
    )
    t7150 = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="7150"),
        year=2026,
    )
    assert t8010.amount == Decimal("13974.00")
    assert t8100.amount == Decimal("12088.00")
    assert t9010.amount == Decimal("14393.00")
    assert t6300.amount == Decimal("11154.00")
    assert t7150.amount == Decimal("12243.00")
    assert t8100.amount < t8010.amount < t8000.amount < t9010.amount
    assert t6300.amount < t8000.amount

    # Legacy 7100 maps to 8000; salaries > 200 000 kr/mnd continue linearly.
    assert skattetrekk.compute_tabelltrekk(
        Decimal("50000.00"), tabellnummer="7100", year=2026
    ) == Decimal("14184.00")
    assert skattetrekk.compute_tabelltrekk(
        Decimal("200000.00"), tabellnummer="8000", year=2026
    ) == Decimal("93237.00")
    assert skattetrekk.compute_tabelltrekk(
        Decimal("250000.00"), tabellnummer="8000", year=2026
    ) == Decimal("120594.00")

    # Unsupported years and invalid table numbers raise explicit errors (no guessing).
    with pytest.raises(InvalidPayrollDataError, match="2028"):
        skattetrekk.compute_tabelltrekk(Decimal("50000.00"), tabellnummer="8000", year=2028)
    with pytest.raises(InvalidPayrollDataError, match="2024"):
        skattetrekk.tax_params(2024)
    for bad_tab in ("9000", "8005", "9999"):
        with pytest.raises(InvalidPayrollDataError):
            skattetrekk.parse_tabellnummer(bad_tab)

    # Distinct statutory parameters per year (2025 vs 2026 vs 2027).
    assert skattetrekk.tax_params(2025).personfradrag == Decimal("108550")
    assert skattetrekk.tax_params(2026).personfradrag == Decimal("114540")
    assert skattetrekk.tax_params(2027).personfradrag == Decimal("121155")

    # Halv skatt in November/December halves withholding on regular pay.
    half = skattetrekk.compute_withholding(
        regular_gross=Decimal("50000.00"),
        card=TaxCardInput(SkattekortType.TABELLKORT, tabellnummer="8000"),
        year=2026,
        halv_skatt=True,
    )
    assert half.amount == (t8000.amount / Decimal("2")).quantize(Decimal("1"))

    # Frikort: 0 kr under limit, 50 % on excess above limit.
    fri_under = skattetrekk.compute_withholding(
        regular_gross=Decimal("20000.00"),
        card=TaxCardInput(
            SkattekortType.FRIKORT,
            frikort_belop=Decimal("100000.00"),
            frikort_brukt=Decimal("50000.00"),
        ),
        year=2026,
    )
    assert fri_under.amount == Decimal("0.00")

    fri_over = skattetrekk.compute_withholding(
        regular_gross=Decimal("30000.00"),
        card=TaxCardInput(
            SkattekortType.FRIKORT,
            frikort_belop=Decimal("100000.00"),
            frikort_brukt=Decimal("90000.00"),
        ),
        year=2026,
    )
    assert fri_over.amount == Decimal("10000.00")  # 50 % of 20 000 kr excess

    # Kildeskatt: flat 25 %, ignores halv_skatt, and taxes June holiday pay payout!
    kilde = skattetrekk.compute_withholding(
        regular_gross=Decimal("20000.00"),
        holiday_pay_payout=Decimal("40000.00"),
        card=TaxCardInput(SkattekortType.KILDESKATT, prosent=Decimal("25.00")),
        year=2026,
        halv_skatt=True,
    )
    assert kilde.amount == Decimal("15000.00")  # 25 % of 60 000 kr

    # Missing card: statutory 50 % fallback.
    missing = skattetrekk.compute_withholding(
        regular_gross=Decimal("40000.00"),
        card=TaxCardInput(SkattekortType.MANGLER),
        year=2026,
    )
    assert missing.amount == Decimal("20000.00")


def test_feriepenger_rates_and_2026_6g_cap_for_age_60_plus() -> None:
    assert feriepenger.grunnbelop(2025) == Decimal("130160.00")
    assert feriepenger.grunnbelop(2026) == Decimal("136549.00")
    assert feriepenger.six_g_cap(2026) == Decimal("819294.00")

    # Date-based G switches on 1 May (folketrygdloven § 8-10): Jan-Apr uses prior year's 1 May G.
    assert feriepenger.grunnbelop_on(date(2025, 4, 30)) == Decimal("124028.00")
    assert feriepenger.grunnbelop_on(date(2025, 5, 1)) == Decimal("130160.00")
    assert feriepenger.grunnbelop_on(date(2026, 3, 10)) == Decimal("130160.00")
    assert feriepenger.grunnbelop_on(date(2026, 4, 30)) == Decimal("130160.00")
    assert feriepenger.grunnbelop_on(date(2026, 5, 1)) == Decimal("136549.00")
    assert feriepenger.grunnbelop_on(date(2027, 2, 15)) == Decimal("136549.00")
    assert feriepenger.six_g_cap_on(date(2026, 3, 10)) == Decimal("780960.00")
    assert feriepenger.six_g_cap_on(date(2026, 5, 1)) == Decimal("819294.00")
    # Jan-Apr 2027 legally uses the confirmed 1 May 2026 1G; 1 May-31 Dec 2027
    # returns the provisional 2027 1G cleanly instead of raising, while 2028+ fails.
    assert feriepenger.grunnbelop(2027) == Decimal("136549.00")
    assert feriepenger.is_grunnbelop_provisional(2026) is False
    assert feriepenger.is_grunnbelop_provisional(2027) is True
    assert feriepenger.is_grunnbelop_provisional_on(date(2027, 4, 30)) is False
    assert feriepenger.is_grunnbelop_provisional_on(date(2027, 5, 1)) is True
    assert feriepenger.grunnbelop_on(date(2027, 5, 1)) == Decimal("136549.00")
    assert feriepenger.grunnbelop_on(date(2027, 12, 31)) == Decimal("136549.00")
    assert feriepenger.twelve_g_cap(2026) == Decimal("1638588.00")
    with pytest.raises(InvalidPayrollDataError, match="2028"):
        feriepenger.grunnbelop(2028)
    with pytest.raises(InvalidPayrollDataError, match="2022"):
        feriepenger.grunnbelop(2022)
    with pytest.raises(InvalidPayrollDataError, match="2028-01-01"):
        feriepenger.grunnbelop_on(date(2028, 1, 1))

    # Per ferieloven § 5 (2) & § 10 (3), the +2.3 % supplement is earned starting
    # in the calendar year the employee turns 59 (paid out in the holiday year they turn 60):
    # - born 1966 (turns 60 in 2026): earns 14.3 % in 2026
    # - born 1967 (turns 59 in 2026, 60 in 2027): earns 14.3 % in 2026
    # - born 1968 (turns 58 in 2026, 59 in 2027): still 12.0 % in 2026
    assert feriepenger.effective_feriepenger_rate(
        Decimal("0.1200"), birth_date=date(1966, 9, 15), year=2026
    ) == Decimal("0.1430")
    assert feriepenger.effective_feriepenger_rate(
        Decimal("0.1200"), birth_date=date(1967, 9, 15), year=2026
    ) == Decimal("0.1430")
    assert feriepenger.effective_feriepenger_rate(
        Decimal("0.1020"), birth_date=date(1967, 1, 1), year=2026
    ) == Decimal("0.1250")
    assert feriepenger.effective_feriepenger_rate(
        Decimal("0.1200"), birth_date=date(1968, 9, 15), year=2026
    ) == Decimal("0.1200")
    # Vacation-day entitlement (holiday year) still activates in the year the employee turns 60.
    assert feriepenger.turns_60_in_or_before(date(1966, 9, 15), 2026) is True
    assert feriepenger.turns_60_in_or_before(date(1967, 9, 15), 2026) is False
    assert feriepenger.earns_age_60_supplement(date(1967, 9, 15), 2026) is True
    assert feriepenger.earns_age_60_supplement(date(1968, 9, 15), 2026) is False

    # Crossing the 6G cap (819 294 kr): ordinary 12.0 % applies to all 100 000 kr,
    # while +2.3 % supplement applies only to the remaining 19 294 kr below 6G.
    res = feriepenger.compute_feriepenger_accrual(
        Decimal("100000.00"),
        rate=Decimal("0.1430"),
        ytd_feriepenger_basis=Decimal("800000.00"),
        year=2026,
    )
    assert res.base_amount == Decimal("12000.00")
    assert res.supplement_amount == (Decimal("19294.00") * Decimal("0.0230")).quantize(
        Decimal("0.01")
    )
    assert res.total_accrued == res.base_amount + res.supplement_amount


def test_feriepenger_zero_rate_for_someone_outside_ferieloven() -> None:
    """0 % is a valid rate, stays 0 % at 60+, and accrues nothing.

    It exists for an owner who is the company's only employee and whom the
    company considers outside ferieloven § 2 (1): before it, Myntos forced at
    least 10.2 % on them and the income statement showed 5020 and 5401 for
    holiday pay the company did not owe.
    """
    assert feriepenger.validate_feriepenger_rate(Decimal("0")) == feriepenger.RATE_NONE
    assert str(feriepenger.validate_feriepenger_rate(Decimal("-0"))) == "0.0000"
    # The +2.3 % supplement tops up holiday pay the law requires; there is none here.
    assert feriepenger.effective_feriepenger_rate(
        Decimal("0.0000"), birth_date=date(1950, 1, 1), year=2026
    ) == Decimal("0.0000")
    res = feriepenger.compute_feriepenger_accrual(Decimal("50000.00"), rate=Decimal("0"))
    assert res.total_accrued == Decimal("0.00")
    assert res.supplement_amount == Decimal("0.00")
    # Anything between 0 and the statutory minimum is still refused.
    with pytest.raises(InvalidPayrollDataError, match=r"0\.0000"):
        feriepenger.validate_feriepenger_rate(Decimal("0.0500"))


def test_pii_validation_encryption_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    real_fnr = _make_valid_fnr(15, 5, 85, 100)
    dnr = _make_valid_fnr(55, 5, 85, 100)  # Day + 40 = D-nummer
    assert pii.validate_fnr(real_fnr) == real_fnr
    assert pii.validate_fnr(dnr) == dnr
    assert pii.validate_fnr(TENOR_FNR_1) == TENOR_FNR_1
    assert pii.mask_fnr(real_fnr) == "150585 *****"

    with pytest.raises(InvalidPayrollDataError):
        pii.validate_fnr("15058500000")

    # Without any encryption key configured: fail closed (503).
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", "")
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(PayrollPiiNotAvailableError):
        pii.seal_fnr(real_fnr)

    # With key configured: Fernet encrypt/decrypt + company-scoped HMAC uniqueness.
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    sealed = pii.seal_fnr(real_fnr)
    assert real_fnr.encode("ascii") not in sealed
    assert pii.open_fnr(sealed) == real_fnr
    assert pii.fnr_hmac(1, real_fnr) == pii.fnr_hmac(1, real_fnr)
    assert pii.fnr_hmac(1, real_fnr) != pii.fnr_hmac(2, real_fnr)
    get_settings.cache_clear()


# --- Full HTTP API integration tests ----------------------------------------------------


def test_payroll_full_lifecycle_ledger_no_1950_period_lock_reversal_and_payslip_pdf(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Fastlønn AS")
    cid = int(company["id"])

    # 1. Configure settings: zone 1 (14.1 %), 12.0 % feriepenger, 2.0 % OTP, underenhet orgnr.
    saved_settings = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "aga_beregningsregel": "generelleNaeringer",
            "default_feriepenger_rate": "0.1200",
            "otp_rate": "0.0200",
            "otp_provider_name": "Test Pensjon AS",
            "default_payday_day": 25,
        },
    )
    assert saved_settings.status_code == 200, saved_settings.text
    assert saved_settings.json()["skatteetaten_payment_account"] == "76940524802"
    assert Decimal(saved_settings.json()["aga_rate"]) == Decimal("0.141")

    # 2. Register employee; verify fnr is masked and never leaked in JSON.
    emp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Kari Utvikler",
            "fnr": TENOR_FNR_1,
            "employee_number": "101",
            "email": "kari@fastlonn.no",
            "bank_account": "15062033158",
        },
    )
    assert emp_resp.status_code == 201, emp_resp.text
    emp = emp_resp.json()
    emp_id = int(emp["id"])
    assert TENOR_FNR_1 not in emp_resp.text
    assert emp["fnr_masked"] == "268293 *****"

    # Duplicate fnr on same company is rejected with 409.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Duplikat", "fnr": TENOR_FNR_1},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_employee"

    # Rule 5: agent key is REFUSED (403 not_for_agent_keys) if setting/changing bank_account!
    key_hdr = agent_header(client, cid, scopes=("read", "write"))
    key_create_bank = client.post(
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Agent Ansatt", "fnr": TENOR_FNR_2, "bank_account": "15062033158"},
        headers=key_hdr,
    )
    assert key_create_bank.status_code == 403
    assert key_create_bank.json()["code"] == "not_for_agent_keys"

    key_patch_bank = client.patch(
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"bank_account": "15062033158"},
        headers=key_hdr,
    )
    assert key_patch_bank.status_code == 403
    assert key_patch_bank.json()["code"] == "not_for_agent_keys"

    # 3. Set manual tax card (30 % prosentkort for exact predictable math) and add employment.
    tc = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
    )
    assert tc.status_code == 200, tc.text
    assert tc.json()["skattekort_type"] == "prosentkort"

    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": "50000.00",
            "occupation_code": "2512101",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
        },
    )
    assert af.status_code == 201, af.text

    # 4. Preview payroll run for March: check exact math and balanced voucher lines.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert preview.status_code == 200, preview.text
    prev_body = preview.json()
    assert prev_body["total_gross"] == "50000.00"
    assert prev_body["total_forskuddstrekk"] == "15000.00"  # 30 % of 50 000
    assert prev_body["total_net"] == "35000.00"
    assert prev_body["total_otp"] == "1000.00"  # 2 % of 50 000
    # AGA on gross + OTP = 51 000 * 14.1 % = 7 191.00
    assert prev_body["total_aga"] == "7191.00"
    # Feriepenger accrued = 50 000 * 12 % = 6 000.00; AGA on feriepenger = 6 000 * 14.1 % = 846.00
    assert prev_body["total_feriepenger_accrued"] == "6000.00"
    assert prev_body["total_aga_feriepenger_accrued"] == "846.00"

    # Verify planned voucher balances and NEVER mentions account 1950!
    v_lines = prev_body["voucher_lines"]
    accounts_used = {vl["account_number"] for vl in v_lines}
    assert "1950" not in accounts_used
    assert accounts_used == {
        "5000",
        "2600",
        "2930",
        "5400",
        "2770",
        "5020",
        "2940",
        "5401",
        "2780",
        "5940",
        "2950",
    }
    assert sum(Decimal(vl["debit"]) for vl in v_lines) == sum(
        Decimal(vl["credit"]) for vl in v_lines
    )

    # 5. Create draft, lock March -> posting MUST be refused with 409 period_locked!
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])

    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 3},
    )
    assert lock.status_code == 200, lock.text

    blocked_post = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert blocked_post.status_code == 409
    assert blocked_post.json()["code"] == "period_locked"

    # Unlock March, then post!
    unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Skal bokføre marslønn"},
    )
    assert unlock.status_code == 200, unlock.text

    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    posted_body = posted.json()
    assert posted_body["status"] == "bokfort"
    assert posted_body["transaction_pk"] is not None
    line_id = int(posted_body["lines"][0]["id"])
    assert posted_body["lines"][0]["has_payslip_pdf"] is True

    # Confirm kontoplan never created account 1950!
    chart_resp = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert chart_resp.status_code == 200
    assert not any(a["number"] == "1950" for a in chart_resp.json()["accounts"])

    # 6. Payslip PDF: readable, unencrypted, contains details, ZERO fnr!
    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/lonnsslipp/{line_id}/pdf"
    )
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    assert not reader.is_encrypted
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Kari Utvikler" in text
    assert "Fastl" in text
    assert "50 000,00" in text
    assert "15 000,00" in text
    assert "35 000,00" in text
    assert TENOR_FNR_1 not in text
    assert "268293" not in text

    # 7. Posted run cannot be deleted, and cashflow reversal refuses reversing a LONN voucher.
    del_posted = write(client, "DELETE", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}")
    assert del_posted.status_code == 409
    assert del_posted.json()["code"] == "payroll_run_state"

    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{posted_body['transaction_pk']}/reversal",
    )
    assert cf_rev.status_code == 409
    assert cf_rev.json()["code"] == "cannot_reverse_here"

    # 8. Lock March again -> reversal must also be refused by period lock!
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 3},
        ).status_code
        == 200
    )
    blocked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Feil bonustillegg i mars"},
    )
    assert blocked_rev.status_code == 409
    assert blocked_rev.json()["code"] == "period_locked"

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Må reversere marslønn"},
        ).status_code
        == 200
    )

    reversed_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Feil fastlønn, kjøres på nytt"},
    )
    assert reversed_resp.status_code == 200, reversed_resp.text
    assert reversed_resp.json()["status"] == "reversert"
    assert reversed_resp.json()["reversal_transaction_pk"] is not None


def test_june_feriepenger_settlement_and_electronic_skattekort_fetch(
    client: TestClient, payroll_pii_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """June settlement releases 2940->2930 and 2780->2770; Skattekort fetch uses systembruker."""
    del payroll_pii_key
    session = register(client, "juni-lonn@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Feriepenger AS")
    cid = int(company["id"])

    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Ola Ferie", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
        ).status_code
        == 201
    )

    # Stub Maskinporten + Skatteetaten Skattekort API (OpenAPI 3.0.1 async order + poll).
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))
    monkeypatch.setenv(
        "SKATTEETATEN_SKATTEKORT_API_BASE_URL", "https://skattekort.test/api/forskudd"
    )
    get_settings.cache_clear()
    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _cfg=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _StubTokenProvider)

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_skattekort, "_sleep", _no_sleep)
    poll_calls = {"count": 0}

    def skattekort_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/forskudd/bestillSkattekort":
            assert request.url.params.get("idempotensid")
            body = json.loads(request.content)
            assert body["inntektsaar"] == THIS_YEAR
            assert body["bestillingstype"] == "HENT_ALLE_OPPGITTE"
            assert body["kontaktinformasjon"]["epostadresse"] == "juni-lonn@example.no"
            assert body["forespoerselOmSkattekortTilArbeidsgiver"]["arbeidsgiver"] == [
                {
                    "arbeidsgiveridentifikator": {"organisasjonsnummer": "910000012"},
                    "arbeidstakeridentifikator": [TENOR_FNR_1],
                }
            ]
            return httpx.Response(
                200,
                json={"bestillingsreferanse": "BR12345", "dialogreferanse": "dlg-1"},
            )
        if (
            request.method == "GET"
            and request.url.path == "/api/forskudd/skattekortTilArbeidsgiver/svar/BR12345"
        ):
            poll_calls["count"] += 1
            if poll_calls["count"] == 1:
                return httpx.Response(204)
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
                                    "inntektsaar": str(THIS_YEAR),
                                    "skattekort": {
                                        "utstedtDato": f"{THIS_YEAR}-01-02",
                                        "skattekortidentifikator": 543210,
                                        "forskuddstrekk": [
                                            {
                                                "trekkode": "loennFraHovedarbeidsgiver",
                                                "trekktabell": {
                                                    "tabellnummer": "8000",
                                                    "prosentsats": 34,
                                                    "antallMaanederForTrekk": 10.5,
                                                },
                                            },
                                            {
                                                "trekkode": "loennFraBiarbeidsgiver",
                                                "trekkprosent": {"prosentsats": 40},
                                            },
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

    # Agent key call to fetch skattekort MUST wait for approval (202 approval_pending, key_send).
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
        headers=key_hdr,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # Human fetch succeeds and updates employee card.
    fetched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["updated_count"] == 1
    assert fetched.json()["employees"][0]["skattekort_type"] == "tabellkort"
    assert fetched.json()["employees"][0]["skattekort_tabell"] == "8000"
    assert fetched.json()["employees"][0]["skattekort_source"] == "skatteetaten"

    # Preview June feriepenger settlement with 60 000 kr tax-free prior-year holiday pay
    # and 50 000 kr vacation deduction (net taxable salary = 0 -> 0 kr forskuddstrekk!).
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
                    "employee_id": emp_id,
                    "base_salary": "50000.00",
                    "vacation_deduction": "50000.00",
                    "holiday_pay_payout": "60000.00",
                }
            ],
        },
    )
    assert june_prev.status_code == 200, june_prev.text
    jb = june_prev.json()
    assert jb["total_holiday_pay_payout"] == "60000.00"
    assert jb["total_forskuddstrekk"] == "0.00"
    assert jb["total_net"] == "60000.00"
    v_map = {
        (v["account_number"], Decimal(v["debit"]) > 0): Decimal(v["debit"] or v["credit"])
        for v in jb["voucher_lines"]
    }
    # Dr 2940 60 000, Cr 2930 60 000, Dr 2780 8 460 (14.1% of 60k), Cr 2770 8 460, Cr 5000 50 000
    assert ("2940", True) in v_map
    assert ("2780", True) in v_map
    assert ("2770", False) in v_map
    assert ("5000", False) in v_map
    assert sum(Decimal(v["debit"]) for v in jb["voucher_lines"]) == sum(
        Decimal(v["credit"]) for v in jb["voucher_lines"]
    )
    get_settings.cache_clear()


def test_employment_accepts_norwegian_decimals_and_refuses_bad_input_without_server_error(
    client: TestClient, payroll_pii_key: str
) -> None:
    """User form mistakes on /arbeidsforhold return domain 422s, not ERROR logs on /drift/."""
    del payroll_pii_key
    session = register(client, "af-decimal@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000039", name="Arbeidsforhold AS")
    cid = int(company["id"])

    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Per Arbeidsforhold", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])
    url = f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold"
    RECORDER.take()

    # Blank or malformed monthly_salary/fte_percent/hours_per_week/start_date return localized
    # domain 422 refusals (code=invalid_payroll_data) without recording RequestValidationError.
    for bad_payload, expected_nb in (
        ({"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": ""}, "månedslønn"),
        ({"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "55 000 kr"}, "månedslønn"),
        (
            {
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "55000",
                "fte_percent": "ikke-tall",
            },
            "stillingsprosent",
        ),
        (
            {
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "55000",
                "hours_per_week": "",
            },
            "timer per uke",
        ),
        ({"start_date": "", "monthly_salary": "55000"}, "startdato"),
    ):
        resp = write(client, "POST", url, json=bad_payload)
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "invalid_payroll_data"
        assert expected_nb in resp.json()["detail"].lower()

    # English clients get localized English detail for blank monthly_salary too.
    bad_en = client.post(
        url,
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": ""},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert bad_en.status_code == 422
    assert bad_en.json()["code"] == "invalid_payroll_data"
    assert bad_en.json()["detail"] == (
        "Enter a valid fixed monthly salary (enter 0 for hourly-only employees)."
    )

    # Norwegian formatted decimals with spaces and commas are accepted cleanly.
    created = write(
        client,
        "POST",
        url,
        json={
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_salary": "55 000,50",
            "fte_percent": "80,5",
            "hours_per_week": "37,5",
        },
    )
    assert created.status_code == 201, created.text
    af = created.json()
    assert af["monthly_salary"] == "55000.50"
    assert af["fte_percent"] == "80.50"
    assert af["hours_per_week"] == "37.50"

    # PATCH follows the same Norwegian parsing and domain refusal behavior.
    patch_url = f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af['id']}"
    bad_patch = write(client, "PATCH", patch_url, json={"monthly_salary": ""})
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "invalid_payroll_data"

    ok_patch = write(client, "PATCH", patch_url, json={"monthly_salary": "60.000,25"})
    assert ok_patch.status_code == 200, ok_patch.text
    assert ok_patch.json()["monthly_salary"] == "60000.25"

    # None of these user form inputs should pollute /drift/.
    assert RECORDER.take() == []

    # True contract mismatches (missing JSON keys) still hit RequestValidationError -> /drift/.
    broken_contract = write(client, "POST", url, json={})
    assert broken_contract.status_code == 422
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].exception == "fastapi.exceptions.RequestValidationError"


def test_payroll_draft_edit_zero_otp_and_backdated_previous_months(
    client: TestClient, payroll_pii_key: str
) -> None:
    """Draft payroll runs can be edited inline, OTP set to 0 %, and employments backdated."""
    del payroll_pii_key
    session = register(client, "solo-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000047", name="Enperson AS")
    cid = int(company["id"])

    # Start with default 2 % OTP, then later switch off OTP (0 %) as a solo-owner AS.
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "default_feriepenger_rate": "0.1020",
            "otp_rate": "0.0200",
            "default_payday_day": 25,
        },
    )
    assert saved.status_code == 200, saved.text

    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Eier Ansatt", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )

    # Create an employment starting in March with 1 kr placeholder salary.
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-03-01", "monthly_salary": "1.00"},
    ).json()
    af_id = int(af["id"])

    # Trying to create a payroll run for January (before start_date) returns an actionable 422.
    jan_blocked_en = client.post(
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-25"},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert jan_blocked_en.status_code == 422
    assert jan_blocked_en.json()["code"] == "invalid_payroll_data"
    assert "start date" in jan_blocked_en.json()["detail"].lower()

    # Backdate employment start_date to January 1 so previous months this year can be registered.
    bad_dates = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"start_date": f"{THIS_YEAR}-05-01", "end_date": f"{THIS_YEAR}-04-01"},
    )
    assert bad_dates.status_code == 422

    backdated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/arbeidsforhold/{af_id}",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "0.00"},
    )
    assert backdated.status_code == 200, backdated.text
    assert backdated.json()["start_date"] == f"{THIS_YEAR}-01-01"
    assert backdated.json()["monthly_salary"] == "0.00"

    # Create a January draft with a per-run salary override + one variable overtime line.
    draft_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 1,
            "payday": f"{THIS_YEAR}-01-25",
            "overrides": [{"employee_id": emp_id, "base_salary": "30 000,00"}],
            "variable_lines": [
                {
                    "employee_id": emp_id,
                    "kind": "tillegg",
                    "description": "Prosjekttillegg",
                    "amount": "2000.00",
                }
            ],
        },
    )
    assert draft_res.status_code == 201, draft_res.text
    draft = draft_res.json()
    run_id = int(draft["id"])
    assert draft["total_gross"] == "32000.00"
    assert Decimal(draft["total_otp"]) == Decimal("640.00")
    assert len(draft["lines"][0]["variable_lines"]) == 1

    # Turn off OTP (0 %) for this one-person AS.
    no_otp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={
            "underenhet_orgnr": "910000047",
            "aga_zone": "1",
            "default_feriepenger_rate": "0.1020",
            "otp_rate": "0,0000",
            "default_payday_day": 25,
        },
    )
    assert no_otp.status_code == 200, no_otp.text
    assert no_otp.json()["otp_rate"] == "0.0000"

    # Malformed amount on PATCH returns localized domain 422 without polluting /drift/.
    RECORDER.take()
    bad_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"overrides": [{"employee_id": emp_id, "base_salary": "ikke-tall"}]},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["code"] == "invalid_payroll_data"
    assert RECORDER.take() == []

    # Adjust the draft directly: change base_salary to 45 000,50 kr, add 5 000 kr bonus,
    # change payday to Jan 28. Variable lines must be preserved and OTP recalculated to 0.00.
    patched_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={
            "payday": f"{THIS_YEAR}-01-28",
            "overrides": [{"employee_id": emp_id, "base_salary": "45 000,50", "bonus": "5 000"}],
        },
    )
    assert patched_res.status_code == 200, patched_res.text
    patched = patched_res.json()
    assert patched["payday"] == f"{THIS_YEAR}-01-28"
    assert patched["otp_rate"] == "0.0000"
    assert patched["total_otp"] == "0.00"
    # Gross = 45000.50 base + 5000.00 bonus + 2000.00 preserved variable line = 52000.50
    assert patched["total_gross"] == "52000.50"
    assert len(patched["lines"][0]["variable_lines"]) == 1
    assert patched["lines"][0]["variable_lines"][0]["description"] == "Prosjekttillegg"
    # 30 % flat tax card -> 30 % of 52000.50 rounded to whole kroner = 15600.00
    assert patched["total_forskuddstrekk"] == "15600.00"
    assert patched["total_net"] == "36400.50"

    # Post the edited draft and verify zero OTP accounts (5940 / 2950) hit the general ledger.
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    assert posted.json()["total_otp"] == "0.00"

    # Posted runs are immutable and refuse PATCH with 409 payroll_run_state (and English detail).
    edit_posted = client.patch(
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}",
        json={"overrides": [{"employee_id": emp_id, "base_salary": "10000.00"}]},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert edit_posted.status_code == 409
    assert edit_posted.json()["code"] == "payroll_run_state"
    assert "cannot be edited" in edit_posted.json()["detail"].lower()


def test_zero_feriepenger_override_beats_company_default_and_books_no_holiday_pay(
    client: TestClient, payroll_pii_key: str
) -> None:
    """A 0 % employee override is honoured over a 12 % default, and books no 5020/5401.

    Decimal("0.0000") is falsy, so reading the override with ``or`` silently fell
    back to the company default: the trap this test pins down.
    """
    del payroll_pii_key
    session = register(client, "eneeier@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000055", name="Eneeier AS")
    cid = int(company["id"])
    settings_body = {
        "underenhet_orgnr": "910000055",
        "aga_zone": "1",
        "default_feriepenger_rate": "0.1200",
        "otp_rate": "0.0000",
        "default_payday_day": 25,
    }
    saved = write(client, "PUT", f"/api/v1/companies/{cid}/lonn/innstillinger", json=settings_body)
    assert saved.status_code == 200, saved.text

    emp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Eier Eneansatt", "fnr": TENOR_FNR_1, "feriepenger_rate": "0"},
    )
    assert emp_res.status_code == 201, emp_res.text
    # The frontend matches the select option on this exact string.
    assert emp_res.json()["feriepenger_rate"] == "0.0000"
    emp_id = int(emp_res.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "40000.00"},
    )
    assert af.status_code == 201, af.text

    def preview() -> dict[str, Any]:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            json={"year": THIS_YEAR, "month": 2, "payday": f"{THIS_YEAR}-02-25"},
        )
        assert res.status_code == 200, res.text
        body: dict[str, Any] = res.json()
        return body

    holiday_pay_accounts = {"5020", "2940", "5401", "2780"}

    no_fp = preview()
    assert no_fp["total_gross"] == "40000.00"
    assert no_fp["total_feriepenger_accrued"] == "0.00"
    assert no_fp["total_aga_feriepenger_accrued"] == "0.00"
    accounts = {vl["account_number"] for vl in no_fp["voucher_lines"]}
    assert "5000" in accounts
    assert not accounts & holiday_pay_accounts

    # Back to the company default: 12 % of 40 000, with AGA on it in zone 1 (14.1 %).
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"clear_feriepenger_rate": True},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["feriepenger_rate"] is None
    with_fp = preview()
    assert with_fp["total_feriepenger_accrued"] == "4800.00"
    assert with_fp["total_aga_feriepenger_accrued"] == "676.80"
    accounts = {vl["account_number"] for vl in with_fp["voucher_lines"]}
    assert holiday_pay_accounts <= accounts

    # 0 % as the company default reaches an employee without an override.
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={**settings_body, "default_feriepenger_rate": "0.0000"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["default_feriepenger_rate"] == "0.0000"
    assert preview()["total_feriepenger_accrued"] == "0.00"

    # A rate the law does not know is refused, in the caller's language.
    refused = client.put(
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={**settings_body, "default_feriepenger_rate": "0.0500"},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert refused.status_code == 422
    assert refused.json()["detail"].startswith("Invalid holiday pay rate.")


def test_payroll_run_payment_status_tracks_open_partial_and_settled_liabilities(
    client: TestClient, payroll_pii_key: str
) -> None:
    """Posted runs expose live open/partial/paid state from ledger accounts 2930, 2600, 2770."""
    del payroll_pii_key
    session = register(client, "payout-status@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000063", name="Utbetaling AS")
    cid = int(company["id"])

    emp_id = int(
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={"full_name": "Kari Lønn", "fnr": TENOR_FNR_1},
        ).json()["id"]
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
        ).status_code
        == 201
    )

    # Draft run has payment_status=None until posted.
    jan_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-25"},
    ).json()
    jan_id = int(jan_draft["id"])
    assert jan_draft["payment_status"] is None

    # Post January and February runs: both start with 3 open payments (2930, 2600, 2770).
    jan_posted = write(
        client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{jan_id}/bokfor"
    ).json()
    assert jan_posted["payment_status"]["open_count"] == 3
    assert jan_posted["payment_status"]["all_settled"] is False
    assert jan_posted["payment_status"]["net_salary"]["status"] == "open"
    assert Decimal(jan_posted["payment_status"]["net_salary"]["remaining_amount"]) == Decimal(
        "35000.00"
    )
    assert Decimal(jan_posted["payment_status"]["forskuddstrekk"]["remaining_amount"]) == Decimal(
        "15000.00"
    )
    aga_one = Decimal(jan_posted["total_aga"])
    assert Decimal(jan_posted["payment_status"]["aga"]["remaining_amount"]) == aga_one

    feb_id = int(
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={"year": THIS_YEAR, "month": 2, "payday": f"{THIS_YEAR}-02-25"},
        ).json()["id"]
    )
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{feb_id}/bokfor").status_code
        == 200
    )

    # Pay January net salary (full), half of February net salary (partial), January tax, and
    # combined Jan+Feb bimonthly AGA in one transfer: FIFO marks January settled and February
    # open/partial accurately.
    for type_code, amount, day, desc in (
        ("lonn_utbetaling", "35000.00", f"{THIS_YEAR}-01-25", "Lønn januar"),
        ("lonn_utbetaling", "10000.00", f"{THIS_YEAR}-02-25", "Delbetaling lønn februar"),
        ("forskuddstrekk", "15000.00", f"{THIS_YEAR}-01-26", "Forskuddstrekk januar"),
        (
            "arbeidsgiveravgift_oppgjor",
            f"{(aga_one * 2):.2f}",
            f"{THIS_YEAR}-03-15",
            "AGA 1. termin",
        ),
    ):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": type_code,
                "occurred_on": day,
                "gross_amount": amount,
                "description": desc,
                "tax_code": "0",
            },
        )
        assert res.status_code == 201, res.text

    runs = client.get(f"/api/v1/companies/{cid}/lonn/kjoringer").json()
    by_id = {int(r["id"]): r for r in runs}

    jan_ps = by_id[jan_id]["payment_status"]
    assert jan_ps["all_settled"] is True
    assert jan_ps["open_count"] == 0
    assert jan_ps["net_salary"]["status"] == "paid"
    assert jan_ps["forskuddstrekk"]["status"] == "paid"
    assert jan_ps["aga"]["status"] == "paid"

    feb_ps = by_id[feb_id]["payment_status"]
    assert feb_ps["all_settled"] is False
    assert feb_ps["open_count"] == 2
    assert feb_ps["net_salary"]["status"] == "partial"
    assert Decimal(feb_ps["net_salary"]["remaining_amount"]) == Decimal("25000.00")
    assert Decimal(feb_ps["net_salary"]["account_balance"]) == Decimal("25000.00")
    assert feb_ps["forskuddstrekk"]["status"] == "open"
    assert Decimal(feb_ps["forskuddstrekk"]["remaining_amount"]) == Decimal("15000.00")
    assert feb_ps["aga"]["status"] == "paid"
    assert Decimal(feb_ps["aga"]["account_balance"]) == Decimal("0.00")
