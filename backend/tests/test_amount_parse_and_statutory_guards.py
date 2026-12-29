"""Regression tests for strict amount parsing (#31), lost filing answers (#22),
year-closing concurrency (#32), small-company PDF/thresholds (#30), and Oslo dates (#32).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.api.v1 import aksjonaer as aksjonaer_api
from myntos.api.v1 import cashflow as _cashflow_api  # noqa: F401
from myntos.auth.digdir_check import sample_grunnlag
from myntos.core import clock as clock_mod
from myntos.core.amount_parse import (
    parse_optional_decimal,
    parse_optional_int,
    parse_strict_decimal,
)
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.service.financial_years import ensure_financial_year
from myntos.integrations.altinn import instances as altinn_instances
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from myntos.skattemelding.naeringsspesifikasjon import (
    GENERAL_RULES,
    SMALL_COMPANY_RULES,
    AccountFigures,
    build,
    small_company_thresholds,
)
from tests.conftest import register, write
from tests.test_aarsregnskap_api import (
    PARTY_ID,
    _create_closed_as,
    _enable_brreg_env,
    _stub_brreg_altinn,
)
from tests.test_aarsregnskap_api import _approve_systembruker as _approve_aars_sysuser
from tests.test_aksjonaer_api import _approve_systembruker as _approve_aksj_sysuser
from tests.test_aksjonaer_api import (
    _as_company,
    _configure_altinn_and_ske,
    _seed_register,
)
from tests.test_kontoplan import in_app
from tests.test_skattemelding import _codes, _with

# --- #31: Shared strict amount parser + Årsregnskap 422 validation ----------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (Decimal("1234.56"), Decimal("1234.56")),
        (0, Decimal("0")),
        (1500000, Decimal("1500000")),
        (-42, Decimal("-42")),
        (1.5, Decimal("1.5")),
        ("1234.56", Decimal("1234.56")),
        ("-1234.56", Decimal("-1234.56")),
        ("1.234", Decimal("1.234")),  # single dot is ALWAYS canonical decimal, never 1234
        ("1,5", Decimal("1.5")),
        ("1234,56", Decimal("1234.56")),
        ("1 500 000", Decimal("1500000")),
        ("1 500 000,50", Decimal("1500000.50")),
        ("1\u00a0500\u00a0000,50", Decimal("1500000.50")),
        ("1.500.000", Decimal("1500000")),
        ("1.500.000,50", Decimal("1500000.50")),
        ("1.500,50", Decimal("1500.50")),
        ("1,500,000", Decimal("1500000")),
        ("1,500,000.50", Decimal("1500000.50")),
        ("\u22121 200,25", Decimal("-1200.25")),
    ],
)
def test_parse_strict_decimal_valid_inputs(raw: object, expected: Decimal) -> None:
    assert parse_strict_decimal(raw) == expected
    assert parse_optional_decimal(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        "   ",
        True,
        False,
        "abc",
        "100 kr",
        "1.50.000",
        "1 23",
        "1,2,3",
        ".5",
        "1.",
        "1..2",
        "1e5",
        "NaN",
        "Infinity",
        float("nan"),
        float("inf"),
        Decimal("NaN"),
        "9" * 25,
    ],
)
def test_parse_strict_decimal_refuses_unreadable_inputs(bad: object) -> None:
    with pytest.raises(ValueError):
        parse_strict_decimal(bad)


def test_parse_optional_helpers_handle_empty_and_rounding() -> None:
    assert parse_optional_decimal(None) is None
    assert parse_optional_decimal("") is None
    assert parse_optional_decimal("   ") is None
    assert parse_optional_int(None) is None
    assert parse_optional_int("") is None
    assert parse_optional_int("1.500.000") == 1_500_000
    assert parse_optional_int("1234,50") == 1235
    with pytest.raises(ValueError):
        parse_optional_int("abc")


def test_aarsregnskap_api_parses_grouped_amounts_and_rejects_unreadable_with_422(
    client: TestClient,
) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    # Valid Norwegian grouped string "1.500.000" must NOT become 0!
    ok = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
            "notes": {
                "garantiforpliktelser": "1.500.000",
                "pantstillelser_gjeld": "250 000",
                "laan_til_styret": "12 500,00",
                "antall_aarsverk": "2,5",
                "laan_rentesats_styret": "4.25",
            },
        },
    )
    assert ok.status_code == 200, ok.text
    notes = ok.json()["notes"]
    assert notes["garantiforpliktelser"] == 1_500_000
    assert notes["pantstillelser_gjeld"] == 250_000
    assert notes["laan_til_styret"] == 12_500
    assert Decimal(notes["antall_aarsverk"]) == Decimal("2.5")
    assert Decimal(notes["laan_rentesats_styret"]) == Decimal("4.25")

    # Unreadable amounts MUST fail with 422 instead of silently becoming 0!
    for field_name, bad_val in (
        ("garantiforpliktelser", "abc"),
        ("pantstillelser_gjeld", "1.50.000"),
        ("laan_til_styret", "ti tusen"),
        ("antall_aarsverk", "to og et halvt"),
        ("laan_rentesats_styret", "4%"),
    ):
        bad = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/aarsregnskap",
            json={"aar": 2025, "notes": {field_name: bad_val}},
        )
        assert bad.status_code == 422, f"{field_name}={bad_val!r}: {bad.text}"


# --- #22: Lost confirmation / signing answer must NOT mark filing FEILET ----------


def test_aksjonaer_lost_confirm_answer_keeps_sendt_and_blocks_blind_resubmit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid)
    _approve_aksj_sysuser(client, cid, monkeypatch)

    hoved_uuid = str(uuid.uuid4())
    confirm_calls = 0

    def timeout_on_confirm(request: httpx.Request) -> httpx.Response:
        nonlocal confirm_calls
        if request.url.path.endswith("/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            confirm_calls += 1
            raise httpx.ReadTimeout("timed out waiting for confirmation", request=request)
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout_on_confirm)),
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 502, res.text
    filing = res.json()["filing"]
    # Must stay SENDT (never FEILET) with hovedskjema_id and clear Altinn check message!
    assert filing["status"] == "sendt"
    assert filing["hovedskjema_id"] == hoved_uuid
    assert "Altinn" in filing["error"]
    assert confirm_calls == 1

    # Blind retry without prov_paa_nytt is blocked with 409, even after >10 minutes!
    async def _age_filing(db: AsyncSession) -> None:
        row = await db.scalar(select(AksjonaerFiling).where(AksjonaerFiling.id == filing["id"]))
        assert row is not None
        row.submitted_at = clock_mod.utc_now() - timedelta(minutes=30)

    in_app(client, _age_filing)

    blind_retry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert blind_retry.status_code == 409, blind_retry.text
    assert blind_retry.json()["code"] == "aksjonaer_not_ready"
    assert confirm_calls == 1

    # Also verify HTTP 503 on confirm_submission keeps SENDT (unlike 4xx which marks FEILET).
    def err503_on_confirm(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": str(uuid.uuid4())})
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(err503_on_confirm)),
    )
    res_503 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True, "prov_paa_nytt": True},
    )
    assert res_503.status_code == 502, res_503.text
    assert res_503.json()["filing"]["status"] == AksjonaerFilingStatus.SENDT.value


def test_aarsregnskap_lost_sign_answer_keeps_laast_and_warns_to_check_altinn(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
        },
    )

    # 1. Direct /send with signer_direkte=True hitting 504 on action="sign"
    guid = str(uuid.uuid4())
    hoved_id = str(uuid.uuid4())
    under_id = str(uuid.uuid4())

    def sign_504_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/instances"):
            return httpx.Response(
                201,
                json={
                    "id": f"{PARTY_ID}/{guid}",
                    "data": [
                        {"id": hoved_id, "dataType": "Hovedskjema"},
                        {"id": under_id, "dataType": "Underskjema"},
                    ],
                    "process": {"currentTask": {"elementId": "Utfylling"}, "ended": None},
                },
            )
        if request.method == "PUT" and f"/data/{hoved_id}" in path:
            return httpx.Response(200, json={"id": hoved_id, "dataType": "Hovedskjema"})
        if request.method == "PUT" and f"/data/{under_id}" in path:
            return httpx.Response(200, json={"id": under_id, "dataType": "Underskjema"})
        if request.method == "POST" and "/data" in path:
            return httpx.Response(201, json={"id": str(uuid.uuid4()), "dataType": "Vedlegg"})
        if request.method == "GET" and path.endswith("/validate"):
            return httpx.Response(200, json=[])
        if request.method == "PUT" and path.endswith("/process/next"):
            import json as _json

            action = _json.loads(request.content.decode("utf-8")).get("action")
            if action == "confirm":
                return httpx.Response(
                    200,
                    json={
                        "id": f"{PARTY_ID}/{guid}",
                        "process": {"currentTask": {"elementId": "Signering"}, "ended": None},
                    },
                )
            if action == "sign":
                return httpx.Response(504, text="Gateway Timeout")
        return httpx.Response(404)

    monkeypatch.setattr(
        altinn_instances,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(sign_504_handler)),
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "signer_direkte": True,
        },
    )
    assert res.status_code == 502, res.text
    detail = res.json()["detail"]
    assert "Altinn" in detail
    assert "prøv igjen" not in detail.lower()

    overview = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar=2025").json()
    assert overview["filings"][0]["status"] == "laast"
    assert "Altinn" in (overview["filings"][0]["error"] or "")
    fid1 = overview["filings"][0]["id"]

    # Duplicate /klargjor on top of an uncertain LAAST filing is strictly refused (409).
    _approve_aars_sysuser(client, cid, monkeypatch)
    _stub_brreg_altinn(monkeypatch)
    dup_prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
        },
    )
    assert dup_prep.status_code == 409, dup_prep.text
    assert dup_prep.json()["code"] == "aarsregnskap_not_submittable"

    # 2. Separate /signer endpoint hitting ReadTimeout also preserves status LAAST
    def sign_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("connection dropped during sign", request=request)

    monkeypatch.setattr(
        altinn_instances,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(sign_timeout)),
    )
    sign_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{fid1}/signer",
        json={"bekreftet": True},
    )
    assert sign_res.status_code == 502, sign_res.text
    assert "Altinn" in sign_res.json()["detail"]
    assert "prøv igjen" not in sign_res.json()["detail"].lower()
    overview2 = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar=2025").json()
    row2 = next(f for f in overview2["filings"] if f["id"] == fid1)
    assert row2["status"] == "laast"


# --- #32: Year closing concurrency (FOR SHARE in ensure_financial_year) -----------


def test_ensure_financial_year_emits_for_share_on_postgres_and_runs_on_sqlite(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ``on`` is provided, ensure_financial_year locks FinancialYear FOR SHARE on Postgres."""
    session = register(client, "fy-lock@example.no", full_name="FY Lock")
    org_id = session["memberships"][0]["organization_id"]
    cid = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "FY Lock AS",
            "first_financial_year": 2026,
        },
    ).json()["id"]

    pg_dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    captured_sql: list[str] = []

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        orig_scalar: Any = db.scalar

        async def _spy_scalar(statement: Any, *args: Any, **kwargs: Any) -> Any:
            if hasattr(statement, "compile"):
                captured_sql.append(str(statement.compile(dialect=pg_dialect)))
            return await orig_scalar(statement, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _spy_scalar)
        fy_posting = await ensure_financial_year(db, co, 2026, on=date(2026, 6, 15))
        assert fy_posting.year == 2026
        fy_readonly = await ensure_financial_year(db, co, 2026, on=None)
        assert fy_readonly.year == 2026

    in_app(client, _check)
    assert any("FOR SHARE" in sql for sql in captured_sql), captured_sql
    assert any("FOR SHARE" not in sql and "financial_year" in sql for sql in captured_sql)


# --- #32: Oslo date instead of UTC date at 23:30 UTC on 31 December ---------------


def test_oslo_today_returns_jan_1_when_utc_is_still_dec_31(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 23:30 UTC on 31 Dec 2026, Oslo is 00:30 on 1 Jan 2027."""
    monkeypatch.setattr(clock_mod, "utc_now", lambda: datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
    assert clock_mod.oslo_today() == date(2027, 1, 1)


# --- #30: Small company size limits (regnskapsloven § 1-5 from FY 2024) -----------


@pytest.mark.parametrize("year", [2024, 2025, 2026, 2027])
def test_small_company_limits_2024_through_2027_classify_100m_sales_50m_assets_as_small(
    year: int,
) -> None:
    """AS with 100M sales and 50M assets is små foretak under regnskapsloven § 1-5 (2024+)."""
    rev_limit, bal_limit, emp_limit, section_ref = small_company_thresholds(year)
    assert (rev_limit, bal_limit, emp_limit, section_ref) == (
        Decimal("168000000"),
        Decimal("84000000"),
        50,
        "§ 1-5",
    )
    sales = Decimal("100000000")
    assets = Decimal("50000000")
    base = sample_grunnlag(year)
    if year not in (2025, 2026):
        base = replace(base, schema_year=2025)
    nsp = build(
        _with(
            base,
            AccountFigures("3001", "Salg", "salgsinntekt", "3000", Decimal("0"), -sales),
            AccountFigures("4301", "Varer", "varekostnad", "4005", Decimal("0"), sales),
            AccountFigures(
                "1501", "Fordringer", "balanseverdiForOmloepsmiddel", "1500", Decimal("0"), assets
            ),
            AccountFigures(
                "2401", "Leverandører", "kortsiktigGjeld", "2400", Decimal("0"), -assets
            ),
        )
    )
    assert nsp.rules == SMALL_COMPANY_RULES
    assert "ikke_sma_foretak" not in _codes(nsp, Severity.MERKNAD)


def test_pre_2024_small_company_limits_still_use_70m_and_35m_section_1_6() -> None:
    """Historical financial years before 2024 keep regnskapsloven § 1-6 (70M / 35M)."""
    rev_limit, bal_limit, emp_limit, section_ref = small_company_thresholds(2023)
    assert (rev_limit, bal_limit, emp_limit, section_ref) == (
        Decimal("70000000"),
        Decimal("35000000"),
        50,
        "§ 1-6",
    )
    sales = Decimal("80000000")
    assets = Decimal("40000000")
    nsp = build(
        _with(
            replace(sample_grunnlag(2023), schema_year=2025),
            AccountFigures("3001", "Salg", "salgsinntekt", "3000", Decimal("0"), -sales),
            AccountFigures("4301", "Varer", "varekostnad", "4005", Decimal("0"), sales),
            AccountFigures(
                "1501", "Fordringer", "balanseverdiForOmloepsmiddel", "1500", Decimal("0"), assets
            ),
            AccountFigures(
                "2401", "Leverandører", "kortsiktigGjeld", "2400", Decimal("0"), -assets
            ),
        )
    )
    assert nsp.rules == GENERAL_RULES
    assert any("§ 1-6" in f.message for f in nsp.findings if f.code == "ikke_sma_foretak")
