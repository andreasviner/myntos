"""Pass 1 deep-audit regression tests for avstemming, periodisering, and anlegg."""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import zipfile
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import (
    _writedown,
    avskrivning,
    regnskapsmessig,
    saldo,
)
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg.errors import InvalidFixedAssetError, InvalidOpeningSaldoError
from myntos.domain.avstemming import _skatt_booking_db, skatt_booking
from myntos.domain.avstemming import export as avstemming_export
from myntos.domain.avstemming import service as avstemming_service
from myntos.domain.avstemming.errors import InvalidTaxBookingError
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.periodisering.service import lifecycle as periodisering_lifecycle
from myntos.domain.periodisering.service import planning as periodisering_planning
from myntos.domain.periodisering.service import posting as periodisering_posting
from tests.conftest import register, write
from tests.test_anlegg_api import LAST_YEAR
from tests.test_kontoplan import in_app

D = Decimal


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000004",
    first_year: int = LAST_YEAR,
    organisation_form: str = "AS",
) -> dict[str, Any]:
    session = register(client, email=email)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Audit Pass1 AS",
            "organisation_form": organisation_form,
            "first_financial_year": first_year,
            "vat_registered": True,
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Unbounded / non-finite Decimal guards (no HTTP 500 / InvalidOperation) ----


def test_unbounded_and_non_finite_decimals_return_clean_domain_errors() -> None:
    """Huge or non-finite Decimals must raise 422 domain errors, never InvalidOperation."""
    for bad in (D("1e30"), D("-1e30"), D("NaN"), D("Infinity"), D("-Infinity")):
        with pytest.raises(InvalidTaxBookingError):
            skatt_booking._check_ore(bad, "Beløpet", allow_negative=True)
        with pytest.raises(InvalidAmountError):
            periodisering_planning.split_amount(bad, 6)
        with pytest.raises(InvalidFixedAssetError):
            anlegg_register._money(bad, "kostprisen")
        with pytest.raises(InvalidOpeningSaldoError):
            anlegg_register._money(bad, "beløpet", signed=True, error=InvalidOpeningSaldoError)


def test_api_rejects_huge_decimals_with_422_across_all_three_domains(
    client: TestClient,
) -> None:
    """HTTP routes reject 1e30 Decimals with 422 rather than crashing .quantize() with 500."""
    company = _create_company(client, email="huge-dec@example.no")
    cid = int(company["id"])

    # 1. avstemming: forskuddsskatt + skatteoppgjør preview/book.
    r_forskudd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/forskuddsskatt",
        json={
            "income_year": LAST_YEAR,
            "payment_date": f"{LAST_YEAR}-02-15",
            "amount": "1e30",
            "preview_only": True,
        },
    )
    assert r_forskudd.status_code == 422, r_forskudd.text
    assert r_forskudd.json()["code"] == "invalid_tax_booking"

    r_oppgjor = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
        json={
            "income_year": LAST_YEAR,
            "settlement_date": f"{LAST_YEAR}-10-15",
            "assessed_tax": "1000.00",
            "interest_amount": "-1e30",
        },
    )
    assert r_oppgjor.status_code == 422, r_oppgjor.text
    assert r_oppgjor.json()["code"] == "invalid_tax_booking"

    # 2. periodisering: preview with 1e30.
    r_period = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Enorm forsikring",
            "total_amount": "1e30",
            "result_account_number": "7500",
            "start_month": f"{LAST_YEAR}-01",
            "months": 12,
        },
    )
    assert r_period.status_code == 422, r_period.text
    assert r_period.json()["code"] == "invalid_amount"

    # 3. anlegg: create asset, set openings, and avskrivning/kontroll with huge/non-finite valg.
    r_asset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Enorm maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "1e30",
        },
    )
    assert r_asset.status_code == 422, r_asset.text
    assert r_asset.json()["code"] == "invalid_fixed_asset"

    r_open = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/anlegg/inngaende-saldo",
        json={
            "aar": LAST_YEAR,
            "rows": [{"saldogruppe": "d", "account_number": "1250", "amount": "-1e30"}],
        },
    )
    assert r_open.status_code == 422, r_open.text
    assert r_open.json()["code"] == "invalid_opening_saldo"

    # Valid asset so we can test avskrivning/kontroll with huge/NaN valg.
    ok_asset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Normal maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "100000.00",
        },
    )
    assert ok_asset.status_code == 201, ok_asset.text

    r_ctrl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning/kontroll",
        json={"aar": LAST_YEAR, "valg": {"d": "1e30"}},
    )
    assert r_ctrl.status_code == 200, r_ctrl.text
    ctrl_body = r_ctrl.json()
    assert ctrl_body["postable"] is False
    assert "ugyldig_valg" in {f["code"] for f in ctrl_body["findings"]}

    # Also test NaN/Infinity directly at the domain layer (non-JSON callers).
    async def check_nan_choice(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        for bad_val in (D("NaN"), D("Infinity"), D("-Infinity"), D("1e30")):
            plan = await avskrivning.plan(
                db,
                company=comp,
                year=LAST_YEAR,
                today=date(LAST_YEAR + 1, 2, 1),
                choices={"d": bad_val},
            )
            assert plan.postable is False
            assert "ugyldig_valg" in {f.code for f in plan.findings}

    in_app(client, check_nan_choice)


# --- 2. Periodisering remaining_amount after selective reversal + cancel ----------


def test_periodisering_cancel_after_selective_reversal_zeroes_remaining_amount(
    client: TestClient,
) -> None:
    """Cancelling after reversing an installment sweeps 1700 to 0.00 and reports 0.00 remaining."""
    company = _create_company(client, email="period-cancel-rev@example.no", first_year=2026)
    cid = int(company["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring 2026",
            "total_amount": "12000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 12,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201, created.text
    sched = created.json()
    sid = sched["id"]

    # Post Jan and Feb (2 000.00 released; 10 000.00 left on 1700).
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sid}/bokfor",
        json={"up_to_date": "2026-02-28"},
    )
    assert posted.status_code == 200, posted.text
    feb_id = posted.json()["schedule"]["installments"][1]["id"]

    # Selectively reverse Feb -> 11 000.00 left on 1700 (10 000 planned + 1 000 reversed).
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sid}/reverser",
        json={
            "explanation": "Februar feilført og må tilbakeføres før avbrytelse",
            "installment_ids": [feb_id],
        },
    )
    assert rev.status_code == 200, rev.text
    assert Decimal(rev.json()["schedule"]["remaining_amount"]) == D("11000.00")

    # Cancel remaining planned installments -> clearing voucher sweeps full 11 000.00 off 1700.
    cancelled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sid}/avbryt",
        json={"reason": "Avtalen ble sagt opp"},
    )
    assert cancelled.status_code == 200, cancelled.text
    cancel_body = cancelled.json()
    assert cancel_body["status"] == "avbrutt"
    assert Decimal(cancel_body["remaining_amount"]) == D("0.00")

    # Verify GL balance on 1700 is 0.00 (matches remaining_amount == 0.00).
    report = client.get(f"/api/v1/companies/{cid}/regnskap").json()
    year_2026 = next(y for y in report["years"] if y["year"] == 2026)
    acc_1700 = [
        row
        for line in year_2026["balanse"]
        for row in line["accounts"]
        if row["account_number"] == "1700"
    ]
    assert not acc_1700 or Decimal(acc_1700[0]["amount"]) == D("0.00")


# --- 3. Anlegg date consistency against standing accounting events ----------------


def test_anlegg_rejects_moving_dates_across_standing_accounting_events(
    client: TestClient,
) -> None:
    """Update/dispose cannot orphan standing monthly depreciation or write-down vouchers."""
    company = _create_company(client, email="anlegg-dates@example.no")
    cid = int(company["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Produksjonsmaskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "12000.00",
            "accounting_depreciation_method": "linear_monthly",
            "useful_life_months": 12,
        },
    )
    assert created.status_code == 201, created.text
    asset_id = int(created.json()["id"])

    # Post monthly depreciation for Jan, Feb, Mar.
    for month in (1, 2, 3):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for",
            json={"year": LAST_YEAR, "month": month},
        )
        assert res.status_code == 201, res.text

    # Disposing in Feb while March depreciation stands is refused.
    bad_dispose = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang",
        json={"disposed_on": f"{LAST_YEAR}-02-15", "proceeds": "5000.00"},
    )
    assert bad_dispose.status_code == 422, bad_dispose.text
    assert bad_dispose.json()["code"] == "invalid_fixed_asset"

    # Moving acquired_on or depreciation_start_date after posted Jan depreciation is refused.
    bad_acq = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}",
        json={"acquired_on": f"{LAST_YEAR}-04-01"},
    )
    assert bad_acq.status_code == 422, bad_acq.text
    assert bad_acq.json()["code"] == "invalid_fixed_asset"

    bad_start = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}",
        json={"depreciation_start_date": f"{LAST_YEAR}-02-01"},
    )
    assert bad_start.status_code == 422, bad_start.text
    assert bad_start.json()["code"] == "invalid_fixed_asset"

    # Disposing inside the latest posted depreciation month (March) is permitted.
    ok_dispose = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang",
        json={"disposed_on": f"{LAST_YEAR}-03-20", "proceeds": "5000.00"},
    )
    assert ok_dispose.status_code == 200, ok_dispose.text

    # Undo disposal, post a May 15 write-down, then verify May 10 disposal is refused.
    undo = write(client, "DELETE", f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang")
    assert undo.status_code == 200, undo.text

    wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": f"{LAST_YEAR}-05-15",
            "amount": "2000.00",
            "reason": "Skade på motor",
        },
    )
    assert wd.status_code == 201, wd.text
    wd_id = int(wd.json()["id"])

    bad_wd_dispose = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang",
        json={"disposed_on": f"{LAST_YEAR}-05-10", "proceeds": "5000.00"},
    )
    assert bad_wd_dispose.status_code == 422, bad_wd_dispose.text
    assert bad_wd_dispose.json()["code"] == "invalid_fixed_asset"

    # Once the write-down is reversed, May 10 disposal succeeds cleanly.
    rev_wd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning/{wd_id}/reverser",
        json={"reason": "Utbedret før salg"},
    )
    assert rev_wd.status_code == 201, rev_wd.text

    ok_after_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/avgang",
        json={"disposed_on": f"{LAST_YEAR}-05-10", "proceeds": "5000.00"},
    )
    assert ok_after_rev.status_code == 200, ok_after_rev.text


# --- 4. Unposted draft reversal never masks a standing depreciation voucher -------


def test_unposted_reversal_draft_does_not_suppress_standing_depreciation(
    client: TestClient,
) -> None:
    """standing_transaction_filter and _standing ignore unposted draft reversals."""
    company = _create_company(client, email="draft-rev@example.no")
    cid = int(company["id"])

    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Traktor",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-03-01",
            "cost": "100000.00",
        },
    )
    assert made.status_code == 201, made.text

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning",
        json={"aar": LAST_YEAR},
    )
    assert posted.status_code == 201, posted.text
    standing_id = int(posted.json()["id"])

    async def check_draft(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == "AVSKR")
        )
        assert journal is not None
        # Insert an unposted draft transaction pointing at the standing voucher.
        draft = Transaction(
            journal_id=journal.id,
            transaction_id=f"{LAST_YEAR}-9999",
            financial_year=LAST_YEAR,
            period=12,
            transaction_date=date(LAST_YEAR, 12, 31),
            gl_posting_date=date(LAST_YEAR, 12, 31),
            description="Ubokført utkast",
            voucher_type="avskrivning",
            reverses_transaction_pk=standing_id,
            posted_at=None,
        )
        db.add(draft)
        await db.flush()

        spec = await saldo.specification(db, company=comp, year=LAST_YEAR)
        assert spec.posted is True
        found = await avskrivning._standing(db, comp, LAST_YEAR)
        assert found is not None and found.id == standing_id

    in_app(client, check_draft)


# --- 5. Canonical Company FOR UPDATE lock order contract --------------------------


def test_canonical_company_lock_order_across_write_paths() -> None:
    """Every mutating path in anlegg, periodisering, and avstemming locks Company first."""
    targets: list[Callable[..., Any]] = [
        regnskapsmessig.post_monthly,
        regnskapsmessig.reverse_monthly,
        _writedown.post_writedown,
        _writedown.reverse_writedown,
        avskrivning.post,
        avskrivning.reverse,
        periodisering_posting.create_schedule,
        periodisering_posting.post_installments,
        periodisering_lifecycle.cancel_schedule,
        periodisering_lifecycle.reverse_schedule,
        _skatt_booking_db._lock_and_prepare_tax_posting,
    ]
    for fn in targets:
        src = inspect.getsource(fn)
        assert "select(Company)" in src, f"{fn.__qualname__} must lock and refresh Company"
        assert "with_for_update()" in src, f"{fn.__qualname__} must acquire FOR UPDATE"
        assert "populate_existing=True" in src, f"{fn.__qualname__} must refresh under lock"
        company_pos = src.index("select(Company)")
        for later_marker in (
            "select(FixedAsset",
            "select(AccrualSchedule",
            "select(FinancialYear",
            "ensure_financial_year(",
        ):
            if later_marker in src:
                assert company_pos < src.index(later_marker), (
                    f"{fn.__qualname__} must lock Company before {later_marker}"
                )


# --- 6. Avstemming export handles naive generated_at safely -----------------------


def test_reconciliation_zip_accepts_naive_generated_at_and_verifies_checksums(
    client: TestClient,
) -> None:
    """build_reconciliation_zip normalizes naive UTC datetimes without crashing."""
    company = _create_company(client, email="export-naive@example.no", first_year=2026)
    cid = int(company["id"])

    async def build_and_check(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        report = await avstemming_service.build_reconciliation(
            db, comp, year=2026, as_of=date(2026, 6, 15)
        )
        pkg = avstemming_export.build_reconciliation_zip(
            report, comp, generated_at=datetime(2026, 6, 15, 10, 30, 0)
        )
        with zipfile.ZipFile(io.BytesIO(pkg.content), "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["generated_at"].endswith("+00:00")
            for entry in manifest["files"]:
                raw = zf.read(entry["filename"])
                assert hashlib.sha256(raw).hexdigest() == entry["sha256"]

    in_app(client, build_and_check)
