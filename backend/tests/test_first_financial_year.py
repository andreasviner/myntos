"""Viewing and safely changing a company's first financial year («Første regnskapsår i Myntos»).

Tests both the domain invariants in :func:`myntos.domain.ledger.service.change_first_financial_year`
and the HTTP surface on ``/api/v1/companies``: empty-books moves, moving earlier
with open entries, trimming leading empty open years, historical pre-2022 VAT
rate clamping, refusals (closed years, standing opening balance, fixed asset
openings, earlier entries/locks/budgets/filings, wound-up companies), role/key
enforcement, and English localization.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from myntos.core.clock import utc_now
from myntos.domain.anlegg.models import FixedAssetOpening
from myntos.domain.arsoppgjor.models import FinancialYearEvent
from myntos.domain.budsjett.models import Budget
from myntos.domain.ledger.errors import InvalidFirstFinancialYearError
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Company,
    FinancialYear,
    Journal,
    PeriodLock,
    TaxCode,
    TaxRate,
    Transaction,
)
from myntos.domain.ledger.service import change_first_financial_year
from myntos.saft.models import ImportStatus, SaftImport
from tests.conftest import (
    agent_header,
    insert_mva_filing,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import ORGNR, OTHER_ORGNR, record

# --- Helpers ------------------------------------------------------------------------


def _create_company(
    client: TestClient,
    *,
    first_year: int = 2026,
    orgnr: str = ORGNR,
    name: str = "Oppstart AS",
    vat_registered: bool = True,
    bank_account: str | None = "15062033158",
) -> dict[str, Any]:
    session = register(client)
    payload: dict[str, Any] = {
        "organization_id": session["memberships"][0]["organization_id"],
        "orgnr": orgnr,
        "name": name,
        "first_financial_year": first_year,
        "organisation_form": "AS",
        "vat_registered": vat_registered,
    }
    if bank_account is not None:
        payload["bank_account"] = bank_account
    response = write(client, "POST", "/api/v1/companies", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _patch_start_year(
    client: TestClient,
    company_id: int,
    year: int,
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    extra: dict[str, Any] = {}
    if headers is not None:
        extra["headers"] = headers
    return write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}",
        json={"first_financial_year": year},
        **extra,
    )


def _sync_engine(database_url: str) -> sa.Engine:
    return sa.create_engine(database_url.replace("+aiosqlite", ""))


def _db_state(database_url: str, company_id: int) -> dict[str, Any]:
    """Read financial years, groupings, seeded accounts and tax rates directly."""
    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            years = list(
                db.scalars(
                    select(FinancialYear)
                    .where(FinancialYear.company_id == company_id)
                    .order_by(FinancialYear.year)
                )
            )
            accounts = list(db.scalars(select(Account).where(Account.company_id == company_id)))
            account_ids = [a.id for a in accounts]
            groupings_by_year: dict[int, int] = {}
            for fy_year, count in db.execute(
                select(AccountGrouping.financial_year, sa.func.count(AccountGrouping.id))
                .where(AccountGrouping.account_id.in_(account_ids))
                .group_by(AccountGrouping.financial_year)
            ):
                groupings_by_year[int(fy_year)] = int(count)
            rates = {
                str(code): (rate.valid_from, rate.rate)
                for code, rate in db.execute(
                    select(TaxCode.code, TaxRate)
                    .join(TaxCode, TaxCode.id == TaxRate.tax_code_id)
                    .where(TaxCode.company_id == company_id)
                )
            }
            return {
                "years": [(fy.year, fy.start_date, fy.end_date) for fy in years],
                "account_count": len(accounts),
                "created_dates": {a.created_date for a in accounts},
                "groupings_by_year": groupings_by_year,
                "rates": rates,
            }
    finally:
        engine.dispose()


def _post_opening(client: TestClient, company_id: int) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "50000.00", "credit": "0"},
                {"account_number": "2000", "debit": "0", "credit": "50000.00"},
            ]
        },
    )


def _post_sale(
    client: TestClient,
    company_id: int,
    *,
    on: str,
    gross_amount: str = "1250.00",
    type_code: str = "salg_hoy_sats",
) -> Any:
    return record(
        client,
        company_id,
        type_code=type_code,
        gross_amount=gross_amount,
        occurred_on=on,
    )


def _post_manual_voucher(
    client: TestClient,
    company_id: int,
    *,
    on: str,
    account: str = "6800",
    amount: str = "1000.00",
    tax_code: str | None = None,
) -> Any:
    debit_line: dict[str, Any] = {
        "account_number": account,
        "debit": amount,
        "credit": "0",
    }
    if tax_code is not None:
        debit_line["tax_code"] = tax_code
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": on,
            "description": "Testbilag",
            "explanation": "Dokumentasjon for test av oppstartsår",
            "lines": [
                debit_line,
                {"account_number": "1920", "debit": "0", "credit": amount},
            ],
        },
    )


# --- Exposure & redaction -----------------------------------------------------------


def test_first_financial_year_is_exposed_and_redacted_for_ansatt(client: TestClient) -> None:
    company = _create_company(client, first_year=2025)
    assert company["first_financial_year"] == 2025

    listed = client.get("/api/v1/companies")
    assert listed.status_code == 200
    assert listed.json()[0]["first_financial_year"] == 2025

    fetched = client.get(f"/api/v1/companies/{company['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["first_financial_year"] == 2025

    # Employee role (zero-books) cannot read first_financial_year.
    join_company(client, company["id"], email="ansatt@example.no", role="ansatt")
    ansatt_list = client.get("/api/v1/companies")
    assert ansatt_list.status_code == 200
    assert ansatt_list.json()[0]["first_financial_year"] is None

    ansatt_get = client.get(f"/api/v1/companies/{company['id']}")
    assert ansatt_get.status_code == 200
    assert ansatt_get.json()["first_financial_year"] is None


# --- Case A: completely empty books -------------------------------------------------


def test_empty_company_moves_earlier_and_later_cleanly(
    client: TestClient, database_url: str
) -> None:
    company = _create_company(client, first_year=2026)
    company_id = company["id"]

    # Add non-year-bound setup data (party, confirmed ownership) that must survive.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "kunde", "name": "Fast Kunde AS"},
    )
    assert party.status_code == 201
    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            row = db.get(Company, company_id)
            assert row is not None
            row.verified_at = utc_now()
            db.commit()
    finally:
        engine.dispose()

    # Move earlier: 2026 -> 2025.
    moved = _patch_start_year(client, company_id, 2025)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2025
    assert moved.json()["verified"] is True
    assert len(moved.json()["bank_accounts"]) == 1

    state = _db_state(database_url, company_id)
    assert state["years"] == [(2025, date(2025, 1, 1), date(2025, 12, 31))]
    assert state["created_dates"] == {date(2025, 1, 1)}
    assert state["groupings_by_year"] == {2025: state["account_count"]}
    assert state["rates"]["3"] == (date(2025, 1, 1), Decimal("0.2500"))
    assert state["rates"]["0"] == (date(2025, 1, 1), Decimal("0.0000"))

    # Move later: 2025 -> 2027.
    moved_later = _patch_start_year(client, company_id, 2027)
    assert moved_later.status_code == 200, moved_later.text
    assert moved_later.json()["first_financial_year"] == 2027

    state_later = _db_state(database_url, company_id)
    assert state_later["years"] == [(2027, date(2027, 1, 1), date(2027, 12, 31))]
    assert state_later["created_dates"] == {date(2027, 1, 1)}
    assert state_later["groupings_by_year"] == {2027: state_later["account_count"]}
    assert state_later["rates"]["3"] == (date(2027, 1, 1), Decimal("0.2500"))

    # Move back to 2025 and verify posting + SAF-T check work cleanly.
    back = _patch_start_year(client, company_id, 2025)
    assert back.status_code == 200
    assert _post_sale(client, company_id, on="2024-12-31").status_code == 422
    posted = _post_sale(client, company_id, on="2025-03-15")
    assert posted.status_code == 201, posted.text

    saft = client.get(f"/api/v1/companies/{company_id}/saft/kontroll?aar=2025")
    assert saft.status_code == 200, saft.text
    assert saft.json()["exportable"] is True, saft.json()["findings"]

    # Party added before moving is still intact.
    parties = client.get(f"/api/v1/companies/{company_id}/parties")
    assert parties.status_code == 200
    assert any(p["name"] == "Fast Kunde AS" for p in parties.json())


def test_pre_2022_start_year_clamps_positive_vat_rates_to_2022(
    client: TestClient, database_url: str
) -> None:
    """Today's positive VAT rates must never be silently stamped onto pre-2022 years."""
    company = _create_company(client, first_year=2026)
    company_id = company["id"]

    moved = _patch_start_year(client, company_id, 2021)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2021

    state = _db_state(database_url, company_id)
    assert state["years"] == [(2021, date(2021, 1, 1), date(2021, 12, 31))]
    assert state["created_dates"] == {date(2021, 1, 1)}
    # Zero-rate codes cover 2021; positive seeded rates stay clamped at 2022-01-01.
    assert state["rates"]["0"] == (date(2021, 1, 1), Decimal("0.0000"))
    assert state["rates"]["5"] == (date(2021, 1, 1), Decimal("0.0000"))
    assert state["rates"]["3"] == (date(2022, 1, 1), Decimal("0.2500"))
    assert state["rates"]["13"] == (date(2022, 1, 1), Decimal("0.1200"))

    # Moving forward again from 2021 -> 2024 advances both 0 % and positive seeded rates.
    moved_forward = _patch_start_year(client, company_id, 2024)
    assert moved_forward.status_code == 200, moved_forward.text
    state_2024 = _db_state(database_url, company_id)
    assert state_2024["rates"]["0"] == (date(2024, 1, 1), Decimal("0.0000"))
    assert state_2024["rates"]["3"] == (date(2024, 1, 1), Decimal("0.2500"))
    assert state_2024["rates"]["13"] == (date(2024, 1, 1), Decimal("0.1200"))

    # Back to 2021: VAT-free posting in 2021 works, while 25 % posting in 2021 is refused.
    assert _patch_start_year(client, company_id, 2021).status_code == 200
    vat_free = _post_manual_voucher(client, company_id, on="2021-06-15", tax_code="0")
    assert vat_free.status_code == 201, vat_free.text
    with_vat = _post_sale(client, company_id, on="2021-06-15", gross_amount="1250.00")
    assert with_vat.status_code == 422, with_vat.text
    assert with_vat.json()["code"] == "tax_rate_not_found"


# --- Bounds & no-op -----------------------------------------------------------------


def test_bounds_validation_and_noop_on_existing_books(client: TestClient) -> None:
    company = _create_company(client, first_year=2025)
    company_id = company["id"]
    assert _post_sale(client, company_id, on="2025-05-10").status_code == 201
    # Close 2025: a no-op PATCH submitting first_financial_year=2025 must still succeed.
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/arsavslutning",
        json={"aar": 2025, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    noop = _patch_start_year(client, company_id, 2025)
    assert noop.status_code == 200, noop.text
    assert noop.json()["first_financial_year"] == 2025

    assert _patch_start_year(client, company_id, 1999).status_code == 422
    assert _patch_start_year(client, company_id, 2101).status_code == 422


# --- Case B: moving earlier when books have entries ---------------------------------


def test_moving_earlier_with_open_entries_opens_missing_years_and_groupings(
    client: TestClient, database_url: str
) -> None:
    company = _create_company(client, first_year=2026)
    company_id = company["id"]

    # Add a custom account and post a voucher in 2026.
    custom = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json={
            "number": "6895",
            "description": "Egen kontorkostnad",
            "account_type": "kostnad",
        },
        params={"aar": 2026},
    )
    assert custom.status_code == 201, custom.text
    assert _post_sale(client, company_id, on="2026-02-10").status_code == 201

    moved = _patch_start_year(client, company_id, 2024)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2024

    state = _db_state(database_url, company_id)
    assert [y for y, _, _ in state["years"]] == [2024, 2025, 2026]
    assert state["groupings_by_year"] == {
        2024: state["account_count"],
        2025: state["account_count"],
        2026: state["account_count"],
    }
    assert state["rates"]["3"] == (date(2024, 1, 1), Decimal("0.2500"))

    # Posting into the newly opened 2024 year succeeds.
    assert _post_sale(client, company_id, on="2024-08-20").status_code == 201


def test_moving_earlier_refused_when_year_closed_and_succeeds_after_reopen(
    client: TestClient,
) -> None:
    company = _create_company(client, first_year=2025)
    company_id = company["id"]
    assert _post_sale(client, company_id, on="2025-04-01").status_code == 201
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/arsavslutning",
        json={"aar": 2025, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    blocked = _patch_start_year(client, company_id, 2024)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_closed_year"
    assert "Årsavslutning" in blocked.json()["detail"]

    # English error translation works via Accept-Language: en.
    blocked_en = _patch_start_year(client, company_id, 2024, headers={"Accept-Language": "en"})
    assert blocked_en.status_code == 409
    assert blocked_en.json()["code"] == "first_financial_year_closed_year"
    assert "Year-end closing" in blocked_en.json()["detail"]

    reopened = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/arsavslutning/gjenapning",
        json={"aar": 2025, "begrunnelse": "Skal legge inn bilag for 2024 først", "bekreftet": True},
    )
    assert reopened.status_code == 200, reopened.text

    moved = _patch_start_year(client, company_id, 2024)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2024


def test_moving_earlier_refused_with_opening_balance_and_succeeds_after_withdraw(
    client: TestClient,
) -> None:
    company = _create_company(client, first_year=2026)
    company_id = company["id"]

    ib = _post_opening(client, company_id)
    assert ib.status_code == 201, ib.text

    blocked = _patch_start_year(client, company_id, 2025)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_opening_exists"
    assert "Inngående balanse" in blocked.json()["detail"]

    # Withdraw the opening balance, then moving earlier to 2025 succeeds.
    withdrawn = write(
        client, "POST", f"/api/v1/companies/{company_id}/inngaende-balanse/reversering"
    )
    assert withdrawn.status_code == 201, withdrawn.text

    moved = _patch_start_year(client, company_id, 2025)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2025

    # Opening balance now targets 2025 cleanly.
    ib_state = client.get(f"/api/v1/companies/{company_id}/inngaende-balanse")
    assert ib_state.status_code == 200
    assert ib_state.json()["year"] == 2025
    assert _post_opening(client, company_id).status_code == 201


def test_moving_earlier_refused_when_fixed_asset_opening_exists(
    client: TestClient, database_url: str
) -> None:
    company = _create_company(client, first_year=2026)
    company_id = company["id"]

    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            db.add(
                FixedAssetOpening(
                    company_id=company_id,
                    year=2026,
                    saldogruppe="d",
                    amount=Decimal("100000.00"),
                )
            )
            db.commit()
    finally:
        engine.dispose()

    blocked = _patch_start_year(client, company_id, 2025)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_opening_exists"
    assert "anleggsregisteret" in blocked.json()["detail"]


# --- Case C: moving later when books have entries -----------------------------------


def test_moving_later_trims_completely_empty_leading_years(
    client: TestClient, database_url: str
) -> None:
    """User accidentally started in 2025, entered nothing in 2025, only in 2026."""
    company = _create_company(client, first_year=2025)
    company_id = company["id"]

    # Posting into 2026 opens 2026 automatically, leaving 2025 completely empty.
    assert _post_sale(client, company_id, on="2026-01-20").status_code == 201

    moved = _patch_start_year(client, company_id, 2026)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2026

    state = _db_state(database_url, company_id)
    assert state["years"] == [(2026, date(2026, 1, 1), date(2026, 12, 31))]
    assert state["created_dates"] == {date(2026, 1, 1)}
    assert state["groupings_by_year"] == {2026: state["account_count"]}
    assert state["rates"]["3"] == (date(2026, 1, 1), Decimal("0.2500"))


def test_moving_later_across_gap_opens_new_start_year(
    client: TestClient, database_url: str
) -> None:
    """Books have [2024, 2026] with entries only in 2026 -> moving to 2025 yields [2025, 2026]."""
    company = _create_company(client, first_year=2024)
    company_id = company["id"]
    assert _post_sale(client, company_id, on="2026-03-01").status_code == 201

    moved = _patch_start_year(client, company_id, 2025)
    assert moved.status_code == 200, moved.text
    assert moved.json()["first_financial_year"] == 2025

    state = _db_state(database_url, company_id)
    assert [y for y, _, _ in state["years"]] == [2025, 2026]
    assert state["groupings_by_year"] == {
        2025: state["account_count"],
        2026: state["account_count"],
    }


@pytest.mark.parametrize(
    "record_kind",
    [
        "voucher",
        "reversed_voucher",
        "draft_voucher",
        "period_lock",
        "budget",
        "mva_filing",
        "year_event",
    ],
)
def test_moving_later_refused_when_earlier_year_has_records(
    client: TestClient, database_url: str, record_kind: str
) -> None:
    company = _create_company(client, first_year=2025)
    company_id = company["id"]

    if record_kind == "voucher":
        assert _post_sale(client, company_id, on="2025-05-01").status_code == 201
    elif record_kind == "reversed_voucher":
        posted = _post_sale(client, company_id, on="2025-05-01")
        assert posted.status_code == 201
        vid = posted.json()["id"]
        rev = write(client, "POST", f"/api/v1/companies/{company_id}/cashflow/{vid}/reversal")
        assert rev.status_code == 201, rev.text
    elif record_kind == "draft_voucher":
        engine = _sync_engine(database_url)
        try:
            with Session(engine) as db:
                journal = db.scalar(select(Journal).where(Journal.company_id == company_id))
                assert journal is not None
                db.add(
                    Transaction(
                        journal_id=journal.id,
                        transaction_id="UTKAST-1",
                        financial_year=2025,
                        period=3,
                        transaction_date=date(2025, 3, 10),
                        gl_posting_date=date(2025, 3, 10),
                        description="Utkastbilag",
                        posted_at=None,
                    )
                )
                db.commit()
        finally:
            engine.dispose()
    elif record_kind == "period_lock":
        engine = _sync_engine(database_url)
        try:
            with Session(engine) as db:
                db.add(PeriodLock(company_id=company_id, year=2025, month=1))
                db.commit()
        finally:
            engine.dispose()
    elif record_kind == "budget":
        engine = _sync_engine(database_url)
        try:
            with Session(engine) as db:
                db.add(Budget(company_id=company_id, financial_year=2025))
                db.commit()
        finally:
            engine.dispose()
    elif record_kind == "mva_filing":
        insert_mva_filing(client, company_id, year=2025, index=1)
    elif record_kind == "year_event":
        engine = _sync_engine(database_url)
        try:
            with Session(engine) as db:
                db.add(
                    FinancialYearEvent(
                        company_id=company_id,
                        financial_year=2025,
                        action="avsluttet",
                    )
                )
                db.commit()
        finally:
            engine.dispose()

    blocked = _patch_start_year(client, company_id, 2026)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_entries_exist"


def test_moving_past_wound_up_year_is_refused(client: TestClient, database_url: str) -> None:
    company = _create_company(client, first_year=2025)
    company_id = company["id"]
    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            row = db.get(Company, company_id)
            assert row is not None
            row.wound_up_on = date(2025, 6, 30)
            db.commit()
    finally:
        engine.dispose()

    blocked = _patch_start_year(client, company_id, 2026)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_change_blocked"


def test_running_saft_import_blocks_changing_first_financial_year(
    client: TestClient, database_url: str
) -> None:
    company = _create_company(client, first_year=2026)
    company_id = company["id"]
    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            db.add(SaftImport(company_id=company_id, status=ImportStatus.POSTING.value))
            db.commit()
    finally:
        engine.dispose()

    blocked = _patch_start_year(client, company_id, 2025)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "first_financial_year_change_blocked"


def test_custom_tax_rate_is_preserved_when_start_year_moves(
    client: TestClient, database_url: str
) -> None:
    """User-added historical tax rates must never be overwritten or cause collisions."""
    company = _create_company(client, first_year=2025)
    company_id = company["id"]
    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            code_13 = db.scalar(
                select(TaxCode).where(TaxCode.company_id == company_id, TaxCode.code == "13")
            )
            assert code_13 is not None
            db.add(
                TaxRate(
                    tax_code_id=code_13.id,
                    valid_from=date(2020, 4, 1),
                    valid_to=date(2021, 9, 30),
                    rate=Decimal("0.0600"),
                )
            )
            db.commit()
    finally:
        engine.dispose()

    moved = _patch_start_year(client, company_id, 2024)
    assert moved.status_code == 200, moved.text

    engine = _sync_engine(database_url)
    try:
        with Session(engine) as db:
            rows = list(
                db.scalars(
                    select(TaxRate)
                    .join(TaxCode, TaxCode.id == TaxRate.tax_code_id)
                    .where(TaxCode.company_id == company_id, TaxCode.code == "13")
                    .order_by(TaxRate.valid_from)
                )
            )
            assert [(r.valid_from, r.valid_to, r.rate) for r in rows] == [
                (date(2020, 4, 1), date(2021, 9, 30), Decimal("0.0600")),
                (date(2024, 1, 1), None, Decimal("0.1200")),
            ]
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_domain_change_first_financial_year_rejects_out_of_bounds(
    client: TestClient, database_url: str
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    company = _create_company(client, first_year=2026)
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as db:
            row = await db.get(Company, company["id"])
            assert row is not None
            with pytest.raises(InvalidFirstFinancialYearError):
                await change_first_financial_year(db, company=row, new_year=1999)
            with pytest.raises(InvalidFirstFinancialYearError):
                await change_first_financial_year(db, company=row, new_year=2101)
    finally:
        await engine.dispose()


# --- Permissions & agent key refusal ------------------------------------------------


@pytest.mark.parametrize("role", ["member", "viewer", "ansatt"])
def test_non_admin_roles_cannot_change_first_financial_year(client: TestClient, role: str) -> None:
    company = _create_company(client, first_year=2026, orgnr=OTHER_ORGNR)
    join_company(client, company["id"], email=f"{role}@example.no", role=role)

    refused = _patch_start_year(client, company["id"], 2025)
    assert refused.status_code == 403, refused.text


def test_agent_key_cannot_change_first_financial_year(client: TestClient) -> None:
    company = _create_company(client, first_year=2026)
    headers = agent_header(client, company["id"], scopes=("read", "write"))

    # Agent key CAN read first_financial_year on GET /companies/{id}.
    read_resp = client.get(f"/api/v1/companies/{company['id']}", headers=headers)
    assert read_resp.status_code == 200, read_resp.text
    assert read_resp.json()["first_financial_year"] == 2026

    # Agent key CANNOT PATCH /companies/{id}.
    refused = client.patch(
        f"/api/v1/companies/{company['id']}",
        json={"first_financial_year": 2025},
        headers=headers,
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_for_agent_keys"
