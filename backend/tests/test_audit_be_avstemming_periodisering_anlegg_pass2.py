"""Pass 2 deep-audit regression tests for avstemming, periodisering, and anlegg."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import (
    _writedown,
    avskrivning,
    regnskapsmessig,
)
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg.errors import (
    AccountingEventNotFoundError,
    FixedAssetNotFoundError,
)
from myntos.domain.avstemming import export as avstemming_export
from myntos.domain.avstemming import service as avstemming_service
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.errors import InvalidTaxBookingError
from myntos.domain.avstemming.service.types import DetailMetric, ReconciliationCheck
from myntos.domain.ledger.errors import CompanyNotFoundError, InactiveAccountError
from myntos.domain.ledger.models import Account, Company
from myntos.domain.periodisering import service as periodisering_service
from myntos.domain.periodisering.errors import (
    AccrualScheduleNotFoundError,
    InvalidAccrualError,
)
from myntos.domain.periodisering.models import AccrualKind
from tests.conftest import register, write
from tests.test_anlegg_api import LAST_YEAR
from tests.test_kontoplan import in_app

D = Decimal
BIG_INT32_OVERFLOW = 9_999_999_999_999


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
            "name": "Audit Pass2 AS",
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


# --- 1. Soft-deleted company race refusal under Company FOR UPDATE ---------------


def test_closed_company_is_refused_by_all_mutating_services(client: TestClient) -> None:
    """Every mutating domain entrypoint refuses a concurrently soft-deleted company (404)."""
    company = _create_company(client, email="closed-race@example.no")
    cid = int(company["id"])

    asset_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "60000.00",
            "accounting_depreciation_method": "linear_monthly",
            "useful_life_months": 60,
        },
    )
    assert asset_res.status_code == 201, asset_res.text
    asset_id = int(asset_res.json()["id"])

    sched_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring",
            "total_amount": "6000.00",
            "result_account_number": "7500",
            "start_month": f"{LAST_YEAR}-01",
            "months": 6,
            "for_omklassifisering": True,
        },
    )
    assert sched_res.status_code == 201, sched_res.text
    schedule_id = int(sched_res.json()["id"])

    async def check_deleted_company(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        # Simulate concurrent closure.delete_company setting closed_at before lock acquisition.
        comp.closed_at = datetime.now(UTC)
        await db.flush()

        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.create_asset(
                db,
                company=comp,
                data=anlegg_register.AssetInput(
                    description="Ny",
                    saldogruppe="d",
                    account_number="1250",
                    acquired_on=date(LAST_YEAR, 2, 1),
                    cost=D("50000.00"),
                ),
            )
        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.update_asset(
                db,
                company=comp,
                asset_id=asset_id,
                patch=anlegg_register.AssetPatchInput(description="Endret"),
                fields_set={"description"},
            )
        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.delete_asset(db, company=comp, asset_id=asset_id)
        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.dispose(
                db,
                company=comp,
                asset_id=asset_id,
                disposed_on=date(LAST_YEAR, 6, 1),
                proceeds=D("10000.00"),
            )
        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.undo_disposal(db, company=comp, asset_id=asset_id)
        with pytest.raises(CompanyNotFoundError):
            await anlegg_register.set_openings(db, company=comp, year=LAST_YEAR, rows=[])
        with pytest.raises(CompanyNotFoundError):
            await avskrivning.post(
                db, company=comp, year=LAST_YEAR, today=date(LAST_YEAR + 1, 2, 1)
            )
        with pytest.raises(CompanyNotFoundError):
            await avskrivning.reverse(db, company=comp, year=LAST_YEAR)
        with pytest.raises(CompanyNotFoundError):
            await regnskapsmessig.post_monthly(db, company=comp, year=LAST_YEAR, month=1)
        with pytest.raises(CompanyNotFoundError):
            await regnskapsmessig.reverse_monthly(db, company=comp, event_id=1)
        with pytest.raises(CompanyNotFoundError):
            await _writedown.post_writedown(
                db,
                company=comp,
                asset_id=asset_id,
                event_date=date(LAST_YEAR, 6, 1),
                amount=D("1000.00"),
                reason="Skade",
            )
        with pytest.raises(CompanyNotFoundError):
            await _writedown.reverse_writedown(
                db, company=comp, asset_id=asset_id, event_id=1, reason="Angret"
            )
        with pytest.raises(CompanyNotFoundError):
            await periodisering_service.create_schedule(
                db,
                company=comp,
                data=periodisering_service.AccrualInput(
                    kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD,
                    description="Ny plan",
                    total_amount=D("2000.00"),
                    result_account_number="7500",
                    start_month=f"{LAST_YEAR}-01",
                    months=2,
                ),
                today=date(LAST_YEAR, 2, 1),
            )
        with pytest.raises(CompanyNotFoundError):
            await periodisering_service.post_installments(
                db, company=comp, schedule_id=schedule_id, today=date(LAST_YEAR, 2, 1)
            )
        with pytest.raises(CompanyNotFoundError):
            await periodisering_service.cancel_schedule(
                db, company=comp, schedule_id=schedule_id, reason="Avbrutt"
            )
        with pytest.raises(CompanyNotFoundError):
            await periodisering_service.reverse_schedule(
                db,
                company=comp,
                schedule_id=schedule_id,
                explanation="Tilbakeføring av slettet selskap",
            )
        with pytest.raises(CompanyNotFoundError):
            await skatt_booking.book_forskuddsskatt(
                db,
                company=comp,
                income_year=LAST_YEAR,
                payment_date=date(LAST_YEAR, 2, 15),
                amount=D("5000.00"),
            )
        with pytest.raises(CompanyNotFoundError):
            await skatt_booking.book_skatteoppgjor(
                db,
                company=comp,
                income_year=LAST_YEAR,
                settlement_date=date(LAST_YEAR, 10, 15),
                assessed_tax=D("5000.00"),
                book_bank_settlement=True,
            )

    in_app(client, check_deleted_company)


# --- 2. PostgreSQL int32 (INT4) ID bounds & NUL/C0 control byte guards -----------


def test_int32_overflow_ids_return_clean_404_or_422(client: TestClient) -> None:
    """Out-of-range int32 path and body IDs never hit PostgreSQL INT4 overflow."""
    company = _create_company(client, email="int32-bounds@example.no")
    cid = int(company["id"])

    # Path IDs above INT32_MAX return clean 404 (not 500).
    for method, path, payload in (
        ("PATCH", f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}", {"description": "X"}),
        ("DELETE", f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}/avgang",
            {"disposed_on": f"{LAST_YEAR}-05-01", "proceeds": "0.00"},
        ),
        ("DELETE", f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}/avgang", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/{BIG_INT32_OVERFLOW}/reverser",
            {"reason": "Test"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}/nedskrivning",
            {"event_date": f"{LAST_YEAR}-05-01", "amount": "100.00", "reason": "Test"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/anlegg/{BIG_INT32_OVERFLOW}/nedskrivning/{BIG_INT32_OVERFLOW}/reverser",
            {"reason": "Test"},
        ),
        ("GET", f"/api/v1/companies/{cid}/periodisering/{BIG_INT32_OVERFLOW}", None),
        ("POST", f"/api/v1/companies/{cid}/periodisering/{BIG_INT32_OVERFLOW}/bokfor", {}),
        ("POST", f"/api/v1/companies/{cid}/periodisering/{BIG_INT32_OVERFLOW}/avbryt", {}),
        (
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{BIG_INT32_OVERFLOW}/reverser",
            {"explanation": "Gyldig begrunnelse på mer enn ti tegn"},
        ),
    ):
        res = client.get(path) if method == "GET" else write(client, method, path, json=payload)
        assert res.status_code == 404, f"{method} {path} -> {res.status_code} {res.text}"

    # Body FK/list IDs above INT32_MAX return clean 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg",
            json={
                "description": "Maskin",
                "saldogruppe": "d",
                "account_number": "1250",
                "acquired_on": f"{LAST_YEAR}-01-01",
                "cost": "50000.00",
                "voucher_id": BIG_INT32_OVERFLOW,
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for",
            json={"year": LAST_YEAR, "month": 1, "asset_ids": [BIG_INT32_OVERFLOW]},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/forhandsvis",
            json={
                "kind": "forskuddsbetalt_kostnad",
                "description": "Forsikring",
                "total_amount": "1200.00",
                "result_account_number": "7500",
                "start_month": f"{LAST_YEAR}-01",
                "months": 2,
                "source_transaction_id": BIG_INT32_OVERFLOW,
            },
        ).status_code
        == 422
    )

    # Also verify direct domain guards reject out-of-range int32 without querying SQL.
    async def check_domain_guards(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(FixedAssetNotFoundError):
            await anlegg_register.get_asset(db, company=comp, asset_id=BIG_INT32_OVERFLOW)
        with pytest.raises(AccountingEventNotFoundError):
            await regnskapsmessig.get_event(db, company=comp, event_id=BIG_INT32_OVERFLOW)
        with pytest.raises(AccrualScheduleNotFoundError):
            await periodisering_service.get_schedule_row(
                db, company=comp, schedule_id=BIG_INT32_OVERFLOW
            )

    in_app(client, check_domain_guards)


def test_nul_and_c0_control_bytes_are_rejected_across_all_three_domains(
    client: TestClient,
) -> None:
    """NUL (\\x00) and illegal C0 control characters return 422 cleanly across all endpoints."""
    company = _create_company(client, email="nul-guard@example.no")
    cid = int(company["id"])

    # Anlegg asset description & note with NUL byte -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg",
            json={
                "description": "Traktor\x00",
                "saldogruppe": "d",
                "account_number": "1250",
                "acquired_on": f"{LAST_YEAR}-01-10",
                "cost": "50000.00",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg/avskrivning/kontroll",
            json={"aar": LAST_YEAR, "valg": {"d\x00": "100.00"}},
        ).status_code
        == 422
    )

    # Legitimate multiline note (with \n) still works on asset creation.
    ok_multiline = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Traktor med notat",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "50000.00",
            "note": "Linje 1\nLinje 2",
        },
    )
    assert ok_multiline.status_code == 201, ok_multiline.text
    asset_id = int(ok_multiline.json()["id"])

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
            json={
                "event_date": f"{LAST_YEAR}-06-01",
                "amount": "1000.00",
                "reason": "Skade\x00med NUL",
            },
        ).status_code
        == 422
    )

    # Periodisering with NUL byte -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/forhandsvis",
            json={
                "kind": "forskuddsbetalt_kostnad",
                "description": "Forsikring\x00",
                "total_amount": "1200.00",
                "result_account_number": "7500",
                "start_month": f"{LAST_YEAR}-01",
                "months": 2,
            },
        ).status_code
        == 422
    )

    # Avstemming forskuddsskatt & skatteoppgjør description with NUL byte -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avstemming/forskuddsskatt",
            json={
                "income_year": LAST_YEAR,
                "payment_date": f"{LAST_YEAR}-02-15",
                "amount": "1000.00",
                "description": "Skatt\x00",
                "preview_only": True,
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
            json={
                "income_year": LAST_YEAR,
                "settlement_date": f"{LAST_YEAR}-10-15",
                "assessed_tax": "1000.00",
                "description": "Oppgjør\x07",
            },
        ).status_code
        == 422
    )


# --- 3. Skatteoppgjør Numeric(14, 2) overflow guard ------------------------------


def test_skatteoppgjor_rejects_computed_numeric14_overflow(client: TestClient) -> None:
    """Computed net_payable / delta_2500 exceeding Numeric(14, 2) fails cleanly with 422."""
    company = _create_company(client, email="tax-overflow@example.no")
    cid = int(company["id"])

    # assessed_tax - (-interest) = 1,999,999,999,999.98 (15 digits -> overflows Numeric(14, 2)).
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
        json={
            "income_year": LAST_YEAR,
            "settlement_date": f"{LAST_YEAR}-10-15",
            "assessed_tax": "999999999999.99",
            "advance_tax_paid": "0.00",
            "provision_booked": "0.00",
            "interest_amount": "-999999999999.99",
            "book_bank_settlement": True,
        },
    )
    assert r1.status_code == 422, r1.text
    assert r1.json()["code"] == "invalid_tax_booking"

    # delta_2500 = net_payable - provision = -2,999,999,999,999.97 -> 422.
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": LAST_YEAR,
            "settlement_date": f"{LAST_YEAR}-10-15",
            "assessed_tax": "0.00",
            "advance_tax_paid": "999999999999.99",
            "provision_booked": "999999999999.99",
            "interest_amount": "999999999999.99",
            "book_bank_settlement": False,
        },
    )
    assert r2.status_code == 422, r2.text
    assert r2.json()["code"] == "invalid_tax_booking"

    async def check_direct(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(InvalidTaxBookingError):
            await skatt_booking.preview_skatteoppgjor(
                db,
                company=comp,
                income_year=LAST_YEAR,
                settlement_date=date(LAST_YEAR, 10, 15),
                assessed_tax=D("999999999999.99"),
                advance_tax_paid=D("0.00"),
                provision_booked=D("0.00"),
                interest_amount=D("-999999999999.99"),
            )

    in_app(client, check_direct)


# --- 4. Anlegg saldo continuity, stale-voucher disposal, sub-øre & overflow ------


def test_anlegg_saldo_continuity_after_account_change_and_stale_disposal(
    client: TestClient,
) -> None:
    """Changing an asset's account or disposing after posting keeps saldo math consistent."""
    company = _create_company(client, email="saldo-cont@example.no")
    cid = int(company["id"])

    # Add balance accounts 1200 and 1100.
    for num, desc in (("1200", "Maskiner og anlegg"), ("1100", "Bygninger")):
        acc_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/kontoplan",
            json={"number": num, "description": desc},
            params={"aar": LAST_YEAR},
        )
        assert acc_res.status_code == 201, acc_res.text

    tractor = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Traktor",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "100000.00",
        },
    ).json()
    building = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Lagerbygg",
            "saldogruppe": "h",
            "account_number": "1100",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "500000.00",
        },
    ).json()

    # Post LAST_YEAR depreciation (d: 20 000 on 1250, h: 20 000 on 1100).
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning",
        json={"aar": LAST_YEAR},
    )
    assert posted.status_code == 201, posted.text

    # Move tractor from 1250 to 1200 while LAST_YEAR is still open.
    moved = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/anlegg/{tractor['id']}",
        json={"account_number": "1200"},
    )
    assert moved.status_code == 200, moved.text

    spec_last = client.get(
        f"/api/v1/companies/{cid}/anlegg/saldo", params={"aar": LAST_YEAR}
    ).json()
    d_last = next(s for s in spec_last["saldi"] if s["key"] == "d")
    assert D(d_last["closing"]) == D("80000.00")
    assert sum((D(a["depreciation"]) for a in d_last["accounts"]), D("0.00")) == D("20000.00")

    spec_next = client.get(
        f"/api/v1/companies/{cid}/anlegg/saldo", params={"aar": LAST_YEAR + 1}
    ).json()
    d_next = next(s for s in spec_next["saldi"] if s["key"] == "d")
    # Next year's opening must equal LAST_YEAR's closing (no 20 000 kr jump!).
    assert D(d_next["opening"]) == D(d_last["closing"]) == D("80000.00")

    # Dispose building in LAST_YEAR while stale depreciation voucher still stands -> closing == 0.
    disp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{building['id']}/avgang",
        json={"disposed_on": f"{LAST_YEAR}-11-01", "proceeds": "600000.00"},
    )
    assert disp.status_code == 200, disp.text

    spec_after_disp = client.get(
        f"/api/v1/companies/{cid}/anlegg/saldo", params={"aar": LAST_YEAR}
    ).json()
    h_last = next(s for s in spec_after_disp["saldi"] if s["key"] == f"h:{building['id']}")
    assert D(h_last["closing"]) == D("0.00")

    # Sub-øre choice in /kontroll flags ugyldig_valg without leaking 3-decimal lines.
    sub_ore = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning/kontroll",
        json={"aar": LAST_YEAR, "valg": {"d": "100.005"}},
    )
    assert sub_ore.status_code == 200, sub_ore.text
    body = sub_ore.json()
    assert body["postable"] is False
    assert "ugyldig_valg" in {f["code"] for f in body["findings"]}
    for line in body["lines"]:
        assert D(line["debit"]) == D(line["debit"]).quantize(D("0.01"))
        assert D(line["credit"]) == D(line["credit"]).quantize(D("0.01"))


def test_anlegg_summed_basis_overflow_blocks_posting_cleanly(client: TestClient) -> None:
    """Two huge assets summing above Numeric(14, 2) surface belop_for_stort instead of 500."""
    company = _create_company(client, email="anlegg-overflow@example.no")
    cid = int(company["id"])

    for label in ("Anlegg A", "Anlegg B"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg",
            json={
                "description": label,
                "saldogruppe": "d",
                "account_number": "1250",
                "acquired_on": f"{LAST_YEAR}-01-10",
                "cost": "800000000000.00",
            },
        )
        assert res.status_code == 201, res.text

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning",
        json={"aar": LAST_YEAR},
    )
    assert posted.status_code == 422, posted.text
    assert posted.json()["code"] == "depreciation_not_postable"
    assert "belop_for_stort" in {f["code"] for f in posted.json()["findings"]}


# --- 5. Anlegg deactivated accounts & wound-up company checks --------------------


def test_anlegg_refuses_posting_to_deactivated_accounts(client: TestClient) -> None:
    """Annual tax depreciation, monthly depreciation, and write-downs refuse inactive accounts."""
    company = _create_company(client, email="anlegg-inactive@example.no")
    cid = int(company["id"])

    asset_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "60000.00",
            "accounting_depreciation_method": "linear_monthly",
            "useful_life_months": 60,
        },
    )
    assert asset_res.status_code == 201, asset_res.text
    asset_id = int(asset_res.json()["id"])

    saldo_asset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Verktøy",
            "saldogruppe": "a",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "40000.00",
        },
    )
    assert saldo_asset.status_code == 201, saldo_asset.text

    async def deactivate_1250(db: AsyncSession) -> None:
        acc = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1250")
        )
        assert acc is not None
        acc.is_active = False
        await db.flush()

    in_app(client, deactivate_1250)

    # Monthly depreciation refuses with 409 inactive_account.
    m_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for",
        json={"year": LAST_YEAR, "month": 1},
    )
    assert m_res.status_code == 409, m_res.text
    assert m_res.json()["code"] == "inactive_account"

    # Write-down refuses with 409 inactive_account.
    wd_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}/nedskrivning",
        json={"event_date": f"{LAST_YEAR}-06-01", "amount": "5000.00", "reason": "Skade"},
    )
    assert wd_res.status_code == 409, wd_res.text
    assert wd_res.json()["code"] == "inactive_account"

    # Annual tax depreciation plan flags inaktiv_konto and refuses posting.
    plan = client.get(
        f"/api/v1/companies/{cid}/anlegg/avskrivning", params={"aar": LAST_YEAR}
    ).json()
    assert plan["postable"] is False
    assert "inaktiv_konto" in {f["code"] for f in plan["findings"]}

    # Also test direct inactive expense account (6015) check in avskrivning.post.
    async def check_direct_inactive_expense(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        acc = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1250")
        )
        assert acc is not None
        acc.is_active = True
        await db.flush()
        # Deactivate 6050 after creating it via kontoplan, then test post_writedown.
        from myntos.domain.ledger import kontoplan

        acc_6050 = await kontoplan.ensure_seeded_account(db, company=comp, number="6050")
        acc_6050.is_active = False
        await db.flush()
        with pytest.raises(InactiveAccountError):
            await _writedown.post_writedown(
                db,
                company=comp,
                asset_id=asset_id,
                event_date=date(LAST_YEAR, 6, 1),
                amount=D("5000.00"),
                reason="Skade",
            )

    in_app(client, check_direct_inactive_expense)


def test_anlegg_wound_up_company_caps_depreciation_date_and_blocks_later_years(
    client: TestClient,
) -> None:
    """Wound-up companies cap annual AVSKR date at wound_up_on and refuse post-dissolution years."""
    company = _create_company(client, email="anlegg-woundup@example.no")
    cid = int(company["id"])

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/anlegg",
            json={
                "description": "Traktor",
                "saldogruppe": "d",
                "account_number": "1250",
                "acquired_on": f"{LAST_YEAR}-01-10",
                "cost": "100000.00",
            },
        ).status_code
        == 201
    )

    async def set_wound_up(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        comp.wound_up_on = date(LAST_YEAR, 6, 30)
        await db.flush()

    in_app(client, set_wound_up)

    # Depreciation voucher posts on wound_up_on (June 30), not Dec 31, and reverses cleanly!
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning",
        json={"aar": LAST_YEAR},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["transaction_date"] == f"{LAST_YEAR}-06-30"

    reversed_ = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg/avskrivning/reversering",
        json={"aar": LAST_YEAR},
    )
    assert reversed_.status_code == 201, reversed_.text

    # Year after dissolution is refused by plan() with etter_opplosning.
    next_plan = client.get(
        f"/api/v1/companies/{cid}/anlegg/avskrivning", params={"aar": LAST_YEAR + 1}
    ).json()
    assert next_plan["postable"] is False
    assert "etter_opplosning" in {f["code"] for f in next_plan["findings"]}


# --- 6. Anlegg register useful_life / residual_value & closed-year set_openings ---


def test_anlegg_blocks_shortening_life_raising_residual_and_shifting_closed_start(
    client: TestClient,
) -> None:
    """Cannot orphan posted monthly depreciation or shift start_year past a closed year."""
    company = _create_company(client, email="anlegg-guards@example.no")
    cid = int(company["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/anlegg",
        json={
            "description": "Maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{LAST_YEAR}-01-10",
            "cost": "12000.00",
            "accounting_depreciation_method": "linear_monthly",
            "useful_life_months": 12,
            "residual_value": "0.00",
        },
    )
    assert created.status_code == 201, created.text
    asset_id = int(created.json()["id"])

    # Post Jan, Feb, Mar (3 000.00 posted).
    for m in (1, 2, 3):
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for",
                json={"year": LAST_YEAR, "month": m},
            ).status_code
            == 201
        )

    # Shortening useful_life_months to 2 would orphan month 3 -> 422.
    short_life = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}",
        json={"useful_life_months": 2},
    )
    assert short_life.status_code == 422, short_life.text
    assert short_life.json()["code"] == "invalid_fixed_asset"

    # Raising residual_value to 10 000 (basis - residual = 2 000 < 3 000 posted) -> 422.
    high_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/anlegg/{asset_id}",
        json={"residual_value": "10000.00"},
    )
    assert high_res.status_code == 422, high_res.text
    assert high_res.json()["code"] == "invalid_fixed_asset"

    # Close LAST_YEAR -> trying to set openings for LAST_YEAR + 1 shifts start_year past
    # closed LAST_YEAR which has registered assets -> 409 register_year_closed!
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": LAST_YEAR, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    shift_start = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/anlegg/inngaende-saldo",
        json={
            "aar": LAST_YEAR + 1,
            "rows": [{"saldogruppe": "d", "account_number": "1250", "amount": "9000.00"}],
        },
    )
    assert shift_start.status_code == 409, shift_start.text
    assert shift_start.json()["code"] == "register_year_closed"


# --- 7. Periodisering no-reclass full reversal, selective rev on cancelled, >2100 ---


def test_periodisering_no_reclass_full_reversal_status_and_selective_cancel_guard(
    client: TestClient,
) -> None:
    """No-reclass full reversal gives reversert & 0 remaining; cancel blocks partial reversal."""
    company = _create_company(client, email="period-pass2@example.no", first_year=2026)
    cid = int(company["id"])

    # Case A: for_omklassifisering=False, post month 1, then full reversal -> reversert & 0.00.
    s1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Uten omklassifisering A",
            "total_amount": "6000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 6,
            "for_omklassifisering": False,
        },
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{s1['id']}/bokfor",
            json={"up_to_date": "2026-01-31"},
        ).status_code
        == 200
    )
    rev_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{s1['id']}/reverser",
        json={"explanation": "Full reversering av plan uten omklassifisering"},
    )
    assert rev_a.status_code == 200, rev_a.text
    assert rev_a.json()["schedule"]["status"] == "reversert"
    assert D(rev_a.json()["schedule"]["remaining_amount"]) == D("0.00")

    # Case B: for_omklassifisering=True, post month 1, cancel (posts clearing voucher),
    # then selective reversal of month 1 MUST be refused (422) while full reversal succeeds!
    s2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Avbrutt plan B",
            "total_amount": "6000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 6,
            "for_omklassifisering": True,
        },
    ).json()
    jan_id = s2["installments"][0]["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{s2['id']}/bokfor",
            json={"installment_ids": [jan_id]},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodisering/{s2['id']}/avbryt",
            json={"reason": "Sagt opp"},
        ).status_code
        == 200
    )

    bad_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{s2['id']}/reverser",
        json={
            "explanation": "Prøver delvis reversering etter restoppgjør",
            "installment_ids": [jan_id],
        },
    )
    assert bad_partial.status_code == 422, bad_partial.text
    assert bad_partial.json()["code"] == "invalid_accrual"

    ok_full = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{s2['id']}/reverser",
        json={"explanation": "Reverserer hele planen inkludert restoppgjør"},
    )
    assert ok_full.status_code == 200, ok_full.text
    assert ok_full.json()["schedule"]["status"] == "reversert"
    assert D(ok_full.json()["schedule"]["remaining_amount"]) == D("0.00")


def test_periodisering_rejects_horizon_past_2100_and_reversed_source_voucher(
    client: TestClient,
) -> None:
    """Schedules cannot run past year 2100 or attach to an already-reversed source voucher."""
    company = _create_company(client, email="period-horizon@example.no", first_year=2026)
    cid = int(company["id"])

    # Spanning into 2101 -> 422 invalid_accrual.
    with pytest.raises(InvalidAccrualError):
        periodisering_service.build_installment_plan(2100, 6, 12, D("1200.00"))
    past_2100 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/forhandsvis",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Langt fram i tid",
            "total_amount": "1200.00",
            "result_account_number": "7500",
            "start_month": "2100-06",
            "months": 12,
        },
    )
    assert past_2100.status_code == 422, past_2100.text
    assert past_2100.json()["code"] == "invalid_accrual"

    # Create and reverse a cashflow voucher, then try to accrue it -> 422 invalid_accrual.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "forsikring",
            "occurred_on": "2026-01-05",
            "gross_amount": "6000.00",
            "description": "Forsikring",
        },
    )
    assert paid.status_code == 201, paid.text
    voucher_id = int(paid.json()["id"])

    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 201, rev.text

    accrue_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring på reversert bilag",
            "total_amount": "6000.00",
            "result_account_number": "7500",
            "start_month": "2026-01",
            "months": 6,
            "source_transaction_id": voucher_id,
        },
    )
    assert accrue_rev.status_code == 422, accrue_rev.text
    assert accrue_rev.json()["code"] == "invalid_accrual"


# --- 8. Avstemming PDF export resilience -----------------------------------------


def test_reconciliation_pdf_handles_long_bold_titles_and_metric_values(
    client: TestClient,
) -> None:
    """render_reconciliation_pdf safely fits long bold titles, metric values, and controls."""
    company = _create_company(client, email="pdf-fit@example.no", first_year=2026)
    cid = int(company["id"])

    async def render_and_parse(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        report = await avstemming_service.build_reconciliation(
            db, comp, year=2026, as_of=date(2026, 6, 15)
        )
        # Inject an extreme long title + metric value + control chars to stress-test PDF layout.
        stressed_check = ReconciliationCheck(
            code="bank",
            title="Bank (" + "/".join(f"192{i}" for i in range(10)) + ") \x00\x07",
            status="avvik",
            accounts=("1920", "1921", "1922", "1923", "1924"),
            gl_balance=D("1234567890.12"),
            reference_balance=D("1234567890.00"),
            difference=D("0.12"),
            summary="Svært lang oppsummering\nmed linjeskift og spesialtegn æøå ÆØÅ.",
            drilldown_href="/bank/",
            drilldown_label="Bank",
            metrics=(
                DetailMetric(
                    "Veldig lang etikett " * 10,
                    "Veldig lang verdi som ikke må overlappe etiketten " * 5,
                ),
            ),
            issues=("Avvik med kontrolltegn\x00 og norsk æøå",),
        )
        stressed = avstemming_service.ReconciliationReport(
            company_id=report.company_id,
            year=report.year,
            as_of=report.as_of,
            organisation_form=report.organisation_form,
            summary=report.summary,
            checks=(stressed_check, *report.checks[1:]),
            tax_balances=report.tax_balances,
            bank_details=report.bank_details,
            customer_subledger=report.customer_subledger,
            supplier_subledger=report.supplier_subledger,
            mva_details=report.mva_details,
            payroll_details=report.payroll_details,
            tax_details=report.tax_details,
        )
        pdf_bytes = avstemming_export.render_reconciliation_pdf(
            stressed, comp, generated_on=date(2026, 6, 15)
        )
        assert pdf_bytes.startswith(b"%PDF-1.4")
        reader = PdfReader(io.BytesIO(pdf_bytes))
        assert len(reader.pages) >= 1
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        assert "Avstemmingsdokumentasjon 2026" in text

    in_app(client, render_and_parse)
