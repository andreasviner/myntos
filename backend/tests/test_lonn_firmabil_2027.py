"""Tests for the enacted 2027 Norwegian firmabil (company car) two-part tax model.

Covers Prop. 1 LS 2026-2027 (effective 2027-01-01):
- 2025 and 2026 bracket model remains 100 % unchanged.
- EKOM remains 4 392 kr/year (366.00 kr/month) in 2027.
- 2027 two-part model: flat 20 % list-price component + fixed annual drivetrain
  surcharge (elbil 16 200, ladbar_hybrid 22 400, diesel 28 100, bensin 39 700).
- Older car (> 3 years on 1 Jan): 75 % reduction applies ONLY to the 20 %
  list-price component, NEVER to the fixed annual drivetrain surcharge.
- Rule 12 (never silently guess drivetrain): creating/recalculating a 2027+
  standard-rule firmabil without ``car_fuel_type`` raises localized 422; pre-2027
  carryover rows keep their stored monthly value and emit a clear payroll warning
  in both Norwegian and English.
- Migration ``f2d3e4f5a652`` upgrade, DB check constraint, and safe downgrade.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.verify_schema import find_schema_drift
from myntos.domain.lonn import benefits
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.server_errors.recorder import RECORDER
from tests.conftest import TEST_ORIGIN, register, write
from tests.test_cashflow_api import create_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2

BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- Pure domain unit tests: 2025/2026 unchanged & 2027 two-part model ------------------


def test_2025_and_2026_firmabil_and_ekom_unchanged() -> None:
    assert benefits.BENEFIT_RATES_BY_YEAR[2027].ekom_annual_cap == Decimal("4392.00")
    assert benefits.BENEFIT_RATES_BY_YEAR[2027].ekom_monthly_cap == Decimal("366.00")
    assert benefits.BENEFIT_RATES_BY_YEAR[2025].firmabil_bracket == Decimal("362300.00")
    assert benefits.BENEFIT_RATES_BY_YEAR[2026].firmabil_bracket == Decimal("370300.00")

    for yr in (2025, 2026, 2027):
        tbl = benefits.benefit_rates_for_year(yr)
        assert tbl.provisional is False
        assert tbl.ekom_annual_cap == Decimal("4392.00")
        assert tbl.ekom_monthly_cap == Decimal("366.00")
        assert benefits.compute_ekom_monthly_value(year=yr) == Decimal("366.00")

    # 2028 falls back to 2027 with provisional=True.
    tbl_2028 = benefits.benefit_rates_for_year(2028)
    assert tbl_2028.provisional is True
    assert tbl_2028.uses_two_part_firmabil is True

    # 2025 & 2026 calculations identical with or without car_fuel_type.
    assert benefits.compute_firmabil_annual_value(
        Decimal("500000.00"), car_first_reg_year=2024, year=2025
    ) == Decimal("136230.00")
    assert benefits.compute_firmabil_annual_value(
        Decimal("500000.00"), car_first_reg_year=2024, car_fuel_type="elbil", year=2025
    ) == Decimal("136230.00")
    assert benefits.compute_firmabil_annual_value(
        Decimal("500000.00"), car_first_reg_year=2025, year=2026
    ) == Decimal("137030.00")
    assert benefits.compute_firmabil_monthly_value(
        Decimal("500000.00"), car_first_reg_year=2025, car_fuel_type="bensin", year=2026
    ) == Decimal("11419.17")
    assert benefits.compute_firmabil_monthly_value(
        Decimal("400000.00"), car_first_reg_year=2022, year=2026
    ) == Decimal("7500.00")


@pytest.mark.parametrize(
    ("fuel_type", "expected_annual", "expected_monthly"),
    [
        ("elbil", Decimal("116200.00"), Decimal("9683.33")),
        ("ladbar_hybrid", Decimal("122400.00"), Decimal("10200.00")),
        ("diesel", Decimal("128100.00"), Decimal("10675.00")),
        ("bensin", Decimal("139700.00"), Decimal("11641.67")),
    ],
)
def test_2027_firmabil_all_four_drivetrains_standard_car(
    fuel_type: str, expected_annual: Decimal, expected_monthly: Decimal
) -> None:
    # 500 000 kr car registered in 2024 -> 2027 - 2024 = 3 (not > 3, so 100 % price basis).
    annual = benefits.compute_firmabil_annual_value(
        Decimal("500000.00"),
        car_first_reg_year=2024,
        car_fuel_type=fuel_type,
        year=2027,
    )
    monthly = benefits.compute_firmabil_monthly_value(
        Decimal("500000.00"),
        car_first_reg_year=2024,
        car_fuel_type=fuel_type,
        year=2027,
    )
    assert annual == expected_annual
    assert monthly == expected_monthly


@pytest.mark.parametrize(
    ("fuel_type", "surcharge", "expected_annual", "expected_monthly"),
    [
        ("elbil", Decimal("16200.00"), Decimal("91200.00"), Decimal("7600.00")),
        ("ladbar_hybrid", Decimal("22400.00"), Decimal("97400.00"), Decimal("8116.67")),
        ("diesel", Decimal("28100.00"), Decimal("103100.00"), Decimal("8591.67")),
        ("bensin", Decimal("39700.00"), Decimal("114700.00"), Decimal("9558.33")),
    ],
)
def test_2027_older_car_75_percent_applies_only_to_price_component_not_surcharge(
    fuel_type: str,
    surcharge: Decimal,
    expected_annual: Decimal,
    expected_monthly: Decimal,
) -> None:
    # 500 000 kr car registered in 2023 -> 2027 - 2023 = 4 > 3:
    # price_basis = 500 000 * 0.75 = 375 000; 20 % = 75 000; surcharge is NOT reduced by 75 %.
    annual = benefits.compute_firmabil_annual_value(
        Decimal("500000.00"),
        car_first_reg_year=2023,
        car_fuel_type=fuel_type,
        year=2027,
    )
    monthly = benefits.compute_firmabil_monthly_value(
        Decimal("500000.00"),
        car_first_reg_year=2023,
        car_fuel_type=fuel_type,
        year=2027,
    )
    assert annual == expected_annual
    assert monthly == expected_monthly
    wrongly_reduced = Decimal("75000.00") + surcharge * Decimal("0.75")
    assert annual != wrongly_reduced


def test_2027_missing_or_invalid_drivetrain_never_guesses() -> None:
    with pytest.raises(InvalidPayrollDataError, match="drivlinje"):
        benefits.compute_firmabil_annual_value(
            Decimal("500000.00"), car_first_reg_year=2025, car_fuel_type=None, year=2027
        )

    with pytest.raises(InvalidPayrollDataError, match="drivlinje"):
        benefits.resolve_benefit_monthly_value(
            benefit_kind="firmabil",
            monthly_taxable_value=None,
            car_list_price=Decimal("500000.00"),
            car_first_reg_year=2025,
            car_fuel_type=None,
            year=2027,
        )

    # Invalid drivetrain rejected in both 2026 and 2027.
    for yr in (2026, 2027):
        with pytest.raises(InvalidPayrollDataError, match="ugyldig drivlinje"):
            benefits.compute_firmabil_annual_value(
                Decimal("500000.00"), car_fuel_type="biogass", year=yr
            )

    # Explicit manual override allowed in 2027 without drivetrain.
    assert benefits.resolve_benefit_monthly_value(
        benefit_kind="firmabil",
        monthly_taxable_value=Decimal("7500.00"),
        car_list_price=Decimal("500000.00"),
        car_fuel_type=None,
        year=2027,
    ) == Decimal("7500.00")

    # Pre-2027 persisted benefit carried into 2027 without drivetrain keeps stored value + flags.
    carryover = benefits.resolve_benefit_for_year(
        benefit_kind="firmabil",
        stored_monthly_value=Decimal("11419.17"),
        car_list_price=Decimal("500000.00"),
        car_first_reg_year=2024,
        car_fuel_type=None,
        start_year=2026,
        year=2027,
        reference_year=2026,
    )
    assert carryover.monthly_taxable_value == Decimal("11419.17")
    assert carryover.missing_car_fuel_type is True
    assert carryover.provisional_rates is False

    # Manual override carried into 2027 does NOT flag missing_car_fuel_type.
    manual = benefits.resolve_benefit_for_year(
        benefit_kind="firmabil",
        stored_monthly_value=Decimal("7500.00"),
        car_list_price=Decimal("500000.00"),
        car_first_reg_year=2025,
        car_fuel_type=None,
        start_year=2026,
        year=2027,
        reference_year=2026,
    )
    assert manual.monthly_taxable_value == Decimal("7500.00")
    assert manual.missing_car_fuel_type is False


# --- HTTP API integration tests: CRUD, EN translations, 2026 -> 2027 carryover ----------


def test_api_2027_firmabil_crud_validation_carryover_and_english_errors(
    client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(client, "firmabil2027@example.no", full_name="Firmabil 2027 Admin")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000772", name="Bilmodell 2027 AS")
    cid = int(company["id"])

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000780",
                "aga_zone": "1",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )

    emp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Elbil", "fnr": TENOR_FNR_1, "employee_number": "401"},
    ).json()
    emp1_id = int(emp1["id"])
    emp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Ola Overgang", "fnr": TENOR_FNR_2, "employee_number": "402"},
    ).json()
    emp2_id = int(emp2["id"])

    for eid in (emp1_id, emp2_id):
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/skattekort",
                json={"skattekort_type": "prosentkort", "year": 2027, "prosent": "30.00"},
            ).status_code
            == 200
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/lonn/ansatte/{eid}/arbeidsforhold",
                json={"start_date": "2026-01-01", "monthly_salary": "60000.00"},
            ).status_code
            == 201
        )

    benefits_url = f"/api/v1/companies/{cid}/lonn/naturalytelser"
    RECORDER.take()

    # 1. Creating a 2027 standard-rule firmabil without car_fuel_type fails with localized 422.
    missing_nb = write(
        client,
        "POST",
        benefits_url,
        json={
            "employee_id": emp1_id,
            "benefit_kind": "firmabil",
            "description": "Ny firmabil 2027",
            "car_list_price": "500000.00",
            "car_first_reg_year": 2025,
            "start_date": "2027-01-01",
        },
    )
    assert missing_nb.status_code == 422, missing_nb.text
    assert missing_nb.json()["code"] == "invalid_payroll_data"
    assert "drivlinje" in missing_nb.json()["detail"].lower()

    missing_en = client.post(
        benefits_url,
        json={
            "employee_id": emp1_id,
            "benefit_kind": "firmabil",
            "description": "New company car 2027",
            "car_list_price": "500000.00",
            "car_first_reg_year": 2025,
            "start_date": "2027-01-01",
        },
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert missing_en.status_code == 422, missing_en.text
    assert "drivetrain" in missing_en.json()["detail"].lower()

    # Invalid drivetrain returns localized 422 in both nb and en.
    bad_fuel_en = client.post(
        benefits_url,
        json={
            "employee_id": emp1_id,
            "benefit_kind": "firmabil",
            "description": "Invalid fuel car",
            "car_list_price": "500000.00",
            "car_fuel_type": "parafin",
            "start_date": "2027-01-01",
        },
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert bad_fuel_en.status_code == 422, bad_fuel_en.text
    assert bad_fuel_en.json()["detail"] == (
        'Invalid company-car drivetrain "parafin". Choose elbil, ladbar_hybrid, diesel, or bensin.'
    )
    assert RECORDER.take() == []

    # 2. Create 2027 firmabil with car_fuel_type="elbil", list & PATCH drivetrain -> auto-recalc.
    created_2027 = write(
        client,
        "POST",
        benefits_url,
        json={
            "employee_id": emp1_id,
            "benefit_kind": "firmabil",
            "description": "Polestar 2",
            "car_list_price": "500000.00",
            "car_first_reg_year": 2025,
            "car_fuel_type": "elbil",
            "start_date": "2027-01-01",
        },
    )
    assert created_2027.status_code == 201, created_2027.text
    ben1_id = int(created_2027.json()["id"])
    assert created_2027.json()["car_fuel_type"] == "elbil"
    assert Decimal(created_2027.json()["monthly_taxable_value"]) == Decimal("9683.33")

    listed = client.get(benefits_url)
    assert listed.status_code == 200
    assert listed.json()[0]["car_fuel_type"] == "elbil"

    # Switching drivetrain via PATCH auto-recalculates standard-rule firmabil.
    switched = write(
        client,
        "PATCH",
        f"{benefits_url}/{ben1_id}",
        json={"car_fuel_type": "bensin"},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["car_fuel_type"] == "bensin"
    assert Decimal(switched.json()["monthly_taxable_value"]) == Decimal("11641.67")

    # 3. Employee 2: pre-2027 standard-rule firmabil created in 2026 WITHOUT car_fuel_type.
    legacy_2026 = write(
        client,
        "POST",
        benefits_url,
        json={
            "employee_id": emp2_id,
            "benefit_kind": "firmabil",
            "description": "Firmabil fra 2026",
            "car_list_price": "500000.00",
            "car_first_reg_year": 2024,
            "start_date": "2026-01-01",
        },
    )
    assert legacy_2026.status_code == 201, legacy_2026.text
    ben2_id = int(legacy_2026.json()["id"])
    assert legacy_2026.json()["car_fuel_type"] is None
    assert Decimal(legacy_2026.json()["monthly_taxable_value"]) == Decimal("11419.17")

    # 2027 payroll preview does NOT crash and does NOT guess emp2's drivetrain:
    # emp1 gets 2027 bensin value (11 641.67), emp2 keeps stored 11 419.17 + clear warning.
    preview_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert preview_nb.status_code == 200, preview_nb.text
    body_nb = preview_nb.json()
    lines_nb = {int(ln["employee_id"]): ln for ln in body_nb["lines"]}
    assert Decimal(str(lines_nb[emp1_id]["taxable_benefits"])) == Decimal("11641.67")
    assert Decimal(str(lines_nb[emp2_id]["taxable_benefits"])) == Decimal("11419.17")
    assert any(
        "Ola Overgang" in w and "Firmabil fra 2026" in w and "drivlinje" in w
        for w in body_nb["warnings"]
    )

    # Same 2027 payroll preview under Accept-Language: en translates the warning cleanly.
    preview_en = client.post(
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert preview_en.status_code == 200, preview_en.text
    assert any(
        "Ola Overgang" in w and "Firmabil fra 2026" in w and "drivetrain" in w
        for w in preview_en.json()["warnings"]
    )

    # Registering drivetrain on emp2 via PATCH resolves the 2027 calculation and clears warning.
    fixed_emp2 = write(
        client,
        "PATCH",
        f"{benefits_url}/{ben2_id}",
        json={"car_fuel_type": "diesel", "year": 2027},
    )
    assert fixed_emp2.status_code == 200, fixed_emp2.text
    assert fixed_emp2.json()["car_fuel_type"] == "diesel"
    assert Decimal(fixed_emp2.json()["monthly_taxable_value"]) == Decimal("10675.00")

    preview_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
        json={"year": 2027, "month": 1, "payday": "2027-01-25"},
    )
    assert preview_after.status_code == 200, preview_after.text
    lines_after = {int(ln["employee_id"]): ln for ln in preview_after.json()["lines"]}
    assert Decimal(str(lines_after[emp2_id]["taxable_benefits"])) == Decimal("10675.00")
    assert not any("drivlinje" in w for w in preview_after.json()["warnings"])


# --- Alembic migration f2d3e4f5a652 test ------------------------------------------------


def test_migration_f2d3e4f5a652_upgrade_check_constraint_and_safe_downgrade() -> None:
    load_all_core_models()
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    heads = list(script.get_heads())
    assert len(heads) == 1
    head_rev = script.get_revision("f2d3e4f5a652")
    assert head_rev is not None
    assert head_rev.down_revision == "e1c2d3e4f551"

    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            ctx = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(ctx):
                for rev in reversed(list(script.walk_revisions())):
                    rev.module.upgrade()
            conn.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            conn.execute(
                sa.text("INSERT INTO alembic_version VALUES (:head)"),
                {"head": heads[0]},
            )

        # Schema parity passes with zero drift.
        with engine.connect() as conn:
            drift = find_schema_drift(
                conn,
                Base.metadata,
                alembic_targets=[(BACKEND_ROOT, "alembic_version")],
            )
            assert drift.ok, drift.format_report()
            cols = {c["name"]: c for c in sa.inspect(conn).get_columns("employee_benefit")}
            assert "car_fuel_type" in cols
            assert cols["car_fuel_type"]["nullable"] is True

        # Check constraint accepts valid values / NULL and rejects invalid drivetrain.
        with engine.begin() as conn:
            for idx, fuel in enumerate((None, "elbil", "ladbar_hybrid", "diesel", "bensin"), 1):
                conn.execute(
                    sa.text(
                        "INSERT INTO employee_benefit (id, company_id, employee_id, benefit_kind, "
                        "description, monthly_taxable_value, car_fuel_type, active, start_date, "
                        "created_at, updated_at) "
                        "VALUES (:id, 1, 1, 'firmabil', 'Bil', 9683.33, :fuel, 1, '2027-01-01', "
                        "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
                    ),
                    {"id": idx, "fuel": fuel},
                )

        with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO employee_benefit (id, company_id, employee_id, benefit_kind, "
                    "description, monthly_taxable_value, car_fuel_type, active, start_date, "
                    "created_at, updated_at) "
                    "VALUES (99, 1, 1, 'firmabil', 'Bad', 9683.33, 'parafin', 1, "
                    "'2027-01-01', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
                )
            )

        # Downgrade refuses while non-null car_fuel_type values exist.
        with (
            pytest.raises(RuntimeError, match="Cannot downgrade f2d3e4f5a652"),
            engine.begin() as conn,
        ):
            ctx = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(ctx):
                head_rev.module.downgrade()

        # Once cleared to NULL, downgrade succeeds cleanly and drops the column.
        with engine.begin() as conn:
            conn.execute(sa.text("UPDATE employee_benefit SET car_fuel_type = NULL"))
            ctx = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            with Operations.context(ctx):
                head_rev.module.downgrade()
            cols_after = {c["name"] for c in sa.inspect(conn).get_columns("employee_benefit")}
            assert "car_fuel_type" not in cols_after
    finally:
        engine.dispose()
