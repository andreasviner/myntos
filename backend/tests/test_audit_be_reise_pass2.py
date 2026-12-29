"""Regression tests for ``be-reise`` audit pass 2 findings and handoffs.

Covers:
1. Handoff #1 & INT32 bounds: ``get_claim_row``, ``book_claim`` (pre-check), and
   ``_validate_project_ids`` reject out-of-range / non-positive / bool IDs
   before querying PostgreSQL ``INT4`` columns (404 / 422, never 500).
2. Handoff #2 & post-I/O ORM freshness: ``get_claim_row(..., populate_existing=True)``
   reloads modified state after ``release_db_before_io()`` without locking;
   ``create_claim``, ``update_claim``, and ``import_autopass_csv`` reload open
   ``Company`` and re-verify FKs after external I/O.
3. UTF-8 NUL-byte rejection across claim/item text fields, ``vehicle_reg``,
   and reversal ``explanation`` (preventing PG 500 and § 5-12 empty-reason
   bypass), plus AutoPASS invalid-date warning control-char sanitization and
   cumulative row-cap enforcement.
4. UTC timestamp normalization so mixed-offset ``started_at`` / ``ended_at``
   never trip ``ck_travel_claim_item_trip_time_order`` (HTTP 500) and
   round-tripped UTC timestamps still format/post in Europe/Oslo.
5. Strict ASCII ISO 4217 currency validation and sub-1e-6 Norges Bank rate
   guard (preventing ``ck_travel_claim_item_positive_fx_rate`` 500).
6. Year upper-bound & ``bool`` guards in ``rates.py`` and safe PDF footer
   year clamping when ``items`` is empty.
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import get_session, release_db_before_io
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.reise import autopass, pdf, rates, service
from myntos.domain.reise.errors import (
    InvalidTravelClaimError,
    TravelClaimNotFoundError,
    UnsupportedRateYearError,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.domain.reise.rates import DiettType, RateScheme
from myntos.domain.timer.models import Project
from myntos.integrations import norgesbank
from tests.conftest import write
from tests.test_reise import AS_ORGNR, ENK_ORGNR, MINIMAL_PDF, _setup_company

OVERFLOW_INT32 = 2_147_483_648


# --- 1. Handoff #1 & PostgreSQL INT32 bounds ------------------------------------


@pytest.mark.parametrize("bad_id", [0, -1, OVERFLOW_INT32, 9_999_999_999_999])
def test_out_of_range_claim_id_returns_404_across_all_reise_routes(
    client: TestClient, bad_id: int
) -> None:
    company = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    cid = company["id"]

    assert client.get(f"/api/v1/companies/{cid}/reise/{bad_id}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/reise/{bad_id}/pdf").status_code == 404
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/reise/{bad_id}",
            json={"title": "Ny tittel"},
        ).status_code
        == 404
    )
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/reise/{bad_id}").status_code == 404
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{bad_id}/godkjenn").status_code == 404
    )
    # Exercises book_claim's pre_claim_type query BEFORE get_claim_row.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{bad_id}/bokfor",
            json={"posting_date": "2026-04-10"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{bad_id}/utbetal",
            json={"paid_on": "2026-04-12"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{bad_id}/reverser",
            json={"explanation": "Reversering av ikke-eksisterende krav."},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{bad_id}/vedlegg",
            files={"file": ("kvittering.pdf", MINIMAL_PDF, "application/pdf")},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{bad_id}/autopass-csv",
            files={"file": ("pass.csv", b"Dato;Bomstasjon;Belop\n2026-04-10;Ring 3;32,00\n")},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/kjorebok/tur",
            json={
                "occurred_on": "2026-04-10",
                "from_place": "Oslo",
                "to_place": "Moss",
                "km": "50.0",
                "purpose": "Kundebesøk",
                "claim_id": bad_id,
            },
        ).status_code
        == 404
    )


@pytest.mark.anyio
async def test_get_claim_row_and_book_claim_reject_bool_and_overflow_without_query(
    client: TestClient,
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    sessions = override()
    db: AsyncSession = await sessions.__anext__()
    try:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        for bad_id in (0, -5, OVERFLOW_INT32, True):
            with pytest.raises(TravelClaimNotFoundError):
                await service.get_claim_row(db, company=company, claim_id=bad_id)
            with pytest.raises(TravelClaimNotFoundError):
                await service.book_claim(
                    db, company=company, claim_id=bad_id, today=date(2026, 4, 10)
                )
    finally:
        await sessions.aclose()


@pytest.mark.parametrize("bad_project_id", [0, -1, OVERFLOW_INT32])
def test_out_of_range_project_id_returns_422_never_500(
    client: TestClient, bad_project_id: int
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Prosjekt-ID grense",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Utstyr",
                    "gross_amount": "150.00",
                    "project_id": bad_project_id,
                }
            ],
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_travel_claim"

    trip_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Oslo",
            "to_place": "Drammen",
            "km": "40.0",
            "purpose": "Kundemøte",
            "project_id": bad_project_id,
        },
    )
    assert trip_res.status_code == 422, trip_res.text
    assert trip_res.json()["code"] == "invalid_travel_claim"


# --- 2. Handoff #2: populate_existing & post-I/O company/FK refresh -------------


@pytest.mark.anyio
async def test_get_claim_row_populate_existing_reloads_after_release_db_before_io(
    client: TestClient,
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Før oppdatering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Kvittering",
                    "gross_amount": "100.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    claim_id = int(created.json()["id"])

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    sessions = override()
    db: AsyncSession = await sessions.__anext__()
    try:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None

        # Populate identity map before I/O.
        loaded = await service.get_claim_row(db, company=company, claim_id=claim_id)
        assert loaded.title == "Før oppdatering"
        await release_db_before_io(db)

        # Simulate concurrent DB update in another session via raw SQL UPDATE.
        sessions2 = override()
        db2: AsyncSession = await sessions2.__anext__()
        try:
            await db2.execute(
                update(TravelClaim)
                .where(TravelClaim.id == claim_id)
                .values(title="Endret under I/O")
            )
            await db2.commit()
        finally:
            await sessions2.aclose()

        # Re-read with populate_existing=True (without for_update=True) sees fresh DB row.
        refreshed = await service.get_claim_row(
            db, company=company, claim_id=claim_id, populate_existing=True
        )
        assert refreshed.title == "Endret under I/O"
    finally:
        await sessions.aclose()


@pytest.mark.anyio
async def test_create_claim_rechecks_closed_company_and_deleted_project_after_fx_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    proj_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "FX-1", "name": "Utland", "default_hourly_rate": "900.00"},
    )
    assert proj_res.status_code == 201
    project_id = int(proj_res.json()["id"])

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    # Case A: Project deleted during external Norges Bank HTTP -> 422 instead of 500 IntegrityError.
    async def rate_deleting_project(currency_code: str, *, on: date) -> norgesbank.Rate:
        s2 = override()
        db2: AsyncSession = await s2.__anext__()
        try:
            await db2.execute(delete(Project).where(Project.id == project_id))
            await db2.commit()
        finally:
            await s2.aclose()
        return norgesbank.Rate(
            currency_code=currency_code.upper(), quoted_on=on, kroner_per_unit=Decimal("11.50")
        )

    monkeypatch.setattr(norgesbank, "rate_for", rate_deleting_project)

    s1 = override()
    db1: AsyncSession = await s1.__anext__()
    try:
        company = await db1.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        with pytest.raises(InvalidTravelClaimError, match="prosjekt"):
            await service.create_claim(
                db1,
                company=company,
                data=service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    claimant_name="Kari",
                    title="EUR utlegg",
                    items=(
                        service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 4, 10),
                            description="Hotell",
                            currency="EUR",
                            foreign_amount=Decimal("100.00"),
                            project_id=project_id,
                        ),
                    ),
                ),
                created_by_user_id=None,
            )
    finally:
        await s1.aclose()

    # Case B: Company closed during external Norges Bank HTTP -> 404 CompanyNotFoundError.
    async def rate_closing_company(currency_code: str, *, on: date) -> norgesbank.Rate:
        s2 = override()
        db2: AsyncSession = await s2.__anext__()
        try:
            await db2.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db2.commit()
        finally:
            await s2.aclose()
        return norgesbank.Rate(
            currency_code=currency_code.upper(), quoted_on=on, kroner_per_unit=Decimal("11.50")
        )

    monkeypatch.setattr(norgesbank, "rate_for", rate_closing_company)

    s3 = override()
    db3: AsyncSession = await s3.__anext__()
    try:
        company = await db3.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        with pytest.raises(CompanyNotFoundError):
            await service.create_claim(
                db3,
                company=company,
                data=service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    claimant_name="Kari",
                    title="EUR utlegg lukket selskap",
                    items=(
                        service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 4, 10),
                            description="Taxi",
                            currency="EUR",
                            foreign_amount=Decimal("50.00"),
                        ),
                    ),
                ),
                created_by_user_id=None,
            )
    finally:
        await s3.aclose()


# --- 3. NUL-byte rejection, § 5-12 bypass guard & AutoPASS hardening -----------


def test_nul_bytes_rejected_in_claim_fields_vehicle_reg_and_reversal(client: TestClient) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]

    bad_payloads = [
        {"claimant_name": "Kari\x00Nordmann"},
        {"title": "Reise\x00Oslo"},
        {"purpose": "Formål\x00med nul"},
        {"destination": "Bergen\x00"},
    ]
    for patch in bad_payloads:
        body = {
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Test",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Kvittering",
                    "gross_amount": "100.00",
                }
            ],
            **patch,
        }
        res = write(client, "POST", f"/api/v1/companies/{cid}/reise", json=body)
        assert res.status_code == 422, res.text
        assert res.json()["code"] == "invalid_travel_claim"

    # NUL byte in vehicle_reg and item description / places
    bad_item = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari",
            "title": "Kjøretur",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-04-10",
                    "from_place": "Oslo",
                    "to_place": "Moss",
                    "vehicle_reg": "EV\x0012345",
                    "km": "20",
                }
            ],
        },
    )
    assert bad_item.status_code == 422, bad_item.text

    # Reversal explanation of 15 NUL bytes must NOT pass § 5-12 minimum length!
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Reverser test",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Billett",
                    "gross_amount": "200.00",
                }
            ],
        },
    )
    assert ok.status_code == 201
    claim_id = ok.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
            json={"posting_date": "2026-04-10"},
        ).status_code
        == 200
    )

    nul_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/reverser",
        json={"explanation": "\x00" * 15},
    )
    assert nul_rev.status_code == 422, nul_rev.text
    assert nul_rev.json()["code"] == "invalid_travel_claim"


def test_autopass_warning_sanitizes_control_chars_and_enforces_cumulative_cap(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_bytes = (
        "Dato;Bomstasjon;Beløp\nUGYLDIG\x07\x1b\u202eDATO;Ring 3;32,00\n2026-04-10;Ring 3;32,00\n"
    ).encode()
    parsed = autopass.parse_autopass_csv(csv_bytes)
    assert len(parsed.warnings) == 1
    assert "\x07" not in parsed.warnings[0]
    assert "\x1b" not in parsed.warnings[0]
    assert "\u202e" not in parsed.warnings[0]

    # Cumulative row cap across repeated AutoPASS imports on the same draft claim.
    monkeypatch.setattr(autopass, "MAX_AUTOPASS_CSV_ROWS", 3)
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "AutoPASS kumulativ",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Eksisterende utlegg",
                    "gross_amount": "50.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    claim_id = created.json()["id"]

    two_rows = b"Dato;Bomstasjon;Belop\n2026-04-10;A;10,00\n2026-04-10;B;20,00\n"
    first_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/autopass-csv",
        files={"file": ("pass1.csv", two_rows)},
    )
    assert first_imp.status_code == 201, first_imp.text  # 1 + 2 = 3 <= 3

    one_more = b"Dato;Bomstasjon;Belop\n2026-04-11;C;15,00\n"
    overflow_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/autopass-csv",
        files={"file": ("pass2.csv", one_more)},
    )
    assert overflow_imp.status_code == 422, overflow_imp.text  # 3 + 1 = 4 > 3
    assert overflow_imp.json()["code"] == "invalid_travel_claim"


# --- 4. Mixed-offset timestamps normalized to UTC & Oslo PDF/posting parity -----


def test_mixed_offset_trip_timestamps_succeed_and_render_oslo_time_in_pdf(
    client: TestClient,
) -> None:
    cid = _setup_company(client, organisation_form="ENK", orgnr=ENK_ORGNR)["id"]

    # 08:15+02:00 == 06:15Z; 07:00Z == 09:00+02:00 (45 minutes later!).
    # Without UTC normalization, SQLite stripped offsets and failed CHECK ended_at >= started_at.
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Oslo",
            "to_place": "Drammen",
            "km": "42.0",
            "purpose": "Befaring",
            "started_at": "2026-04-10T08:15:00+02:00",
            "ended_at": "2026-04-10T07:00:00Z",
            "tracking_source": "gps",
        },
    )
    assert res.status_code == 201, res.text
    claim_id = res.json()["id"]

    pdf_res = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}/pdf")
    assert pdf_res.status_code == 200
    text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_res.content)).pages)
    assert "08:15-09:00" in text


def test_roundtripped_utc_return_at_uses_oslo_default_posting_date(client: TestClient) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    # 2026-03-31 22:30 UTC == 2026-04-01 00:30 CEST (Europe/Oslo).
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Sen retur",
            "departure_at": "2026-03-31T08:00:00Z",
            "return_at": "2026-03-31T22:30:00Z",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-31",
                    "description": "Tog",
                    "gross_amount": "300.00",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = created.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    booked = write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor")
    assert booked.status_code == 200, booked.text

    bilag = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "journal": "REISE"})
    assert bilag.status_code == 200
    assert bilag.json()["vouchers"][0]["transaction_date"] == "2026-04-01"


# --- 5. FX ASCII ISO 4217 validation & tiny Norges Bank rate guard --------------


@pytest.mark.parametrize("bad_currency", ["ÅÄÖ", "\u0395\u03a5\u03a1"])
def test_non_ascii_currency_code_rejected_with_422(client: TestClient, bad_currency: str) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Ugyldig valuta",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Kjøp",
                    "currency": bad_currency,
                    "foreign_amount": "100.00",
                    "exchange_rate": "10.00",
                }
            ],
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_travel_claim"


def test_tiny_norgesbank_rate_quantizing_to_zero_returns_422_never_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]

    async def tiny_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency_code.upper(),
            quoted_on=on,
            kroner_per_unit=Decimal("0.0000001"),
        )

    monkeypatch.setattr(norgesbank, "rate_for", tiny_rate)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Mikrokurs",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Valutautlegg",
                    "currency": "VND",
                    "foreign_amount": "1000000.00",
                }
            ],
        },
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_amount"


# --- 6. Rate-year upper bound, bool guards & PDF empty-items pre-2026 fallback --


def test_rates_reject_year_above_9999_and_bool_inputs() -> None:
    with pytest.raises(UnsupportedRateYearError):
        rates.rates_for_year(10000)
    with pytest.raises(UnsupportedRateYearError):
        rates.rates_for_year(True)

    table = rates.rates_for_year(2026)
    with pytest.raises(InvalidTravelClaimError):
        rates.calculate_kjoring(
            table, km=Decimal("10"), scheme=RateScheme.SKATTEETATEN_TREKKFRI, passengers=True
        )
    with pytest.raises(InvalidTravelClaimError):
        rates.calculate_diett(
            table,
            diett_type=DiettType.DAG_6_12,
            scheme=RateScheme.SKATTEETATEN_TREKKFRI,
            days=True,
        )
    with pytest.raises(InvalidTravelClaimError):
        rates.calculate_nattillegg(table, nights=True)


def test_pdf_handles_empty_items_with_pre_2026_departure_at() -> None:
    company = Company(name="Eldre ENK", orgnr=ENK_ORGNR)
    view = service.ClaimView(
        id=1,
        company_id=1,
        claim_number=1,
        claim_type=ClaimType.KJOREBOK,
        status=ClaimStatus.UTKAST,
        journal="REISE",
        employee_id=None,
        payroll_run_id=None,
        claimant_name="Ola",
        title="Tom kjørebok",
        purpose=None,
        departure_at=datetime(2025, 12, 31, 10, 0, tzinfo=UTC),
        return_at=None,
        destination=None,
        rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
        total_amount=Decimal("0.00"),
        tax_free_amount=Decimal("0.00"),
        taxable_amount=Decimal("0.00"),
        transaction_id=None,
        voucher_no=None,
        payout_transaction_id=None,
        payout_voucher_no=None,
        reversal_transaction_id=None,
        reversal_voucher_no=None,
        payout_reversal_transaction_id=None,
        payout_reversal_voucher_no=None,
        approved_by_id=None,
        approved_by_name=None,
        approved_at=None,
        created_by_id=None,
        created_by_name=None,
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        items=[],
        attachments=[],
    )
    rendered = pdf.render(company, view)
    assert rendered.startswith(b"%PDF-1.4")


@pytest.mark.anyio
async def test_update_claim_and_autopass_import_refuse_closed_company_after_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Lukket under I/O",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Original",
                    "gross_amount": "100.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    claim_id = int(created.json()["id"])

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def rate_closing_company(currency_code: str, *, on: date) -> norgesbank.Rate:
        s2 = override()
        db2: AsyncSession = await s2.__anext__()
        try:
            await db2.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db2.commit()
        finally:
            await s2.aclose()
        return norgesbank.Rate(
            currency_code=currency_code.upper(), quoted_on=on, kroner_per_unit=Decimal("11.50")
        )

    monkeypatch.setattr(norgesbank, "rate_for", rate_closing_company)

    s1 = override()
    db1: AsyncSession = await s1.__anext__()
    try:
        company = await db1.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        with pytest.raises(CompanyNotFoundError):
            await service.update_claim(
                db1,
                company=company,
                claim_id=claim_id,
                data=service.ClaimUpdateInput(
                    items=(
                        service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 4, 10),
                            description="EUR kjøp",
                            currency="EUR",
                            foreign_amount=Decimal("20.00"),
                        ),
                    )
                ),
            )
        # Company is now closed; import_autopass_csv with stale Company must also raise 404.
        with pytest.raises(CompanyNotFoundError):
            await service.import_autopass_csv(
                db1,
                company=company,
                claim_id=claim_id,
                content=b"Dato;Bomstasjon;Belop\n2026-04-10;Ring 3;32,00\n",
            )
    finally:
        await s1.aclose()
