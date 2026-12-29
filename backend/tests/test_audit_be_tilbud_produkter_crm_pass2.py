"""Pass 2 audit regression tests for tilbud, produkter, crm, lager, and forening.

Covers:
- PostgreSQL INT4 (int32) bounds on path IDs, FK filters, body IDs, and offsets
- UTF-8 NUL and C0 control-character rejection across request schemas and queries
- Quote promotion (tilbud -> ordrebekreftelse) fingerprint parity and VAT date boundary
- Product auto-numbering immunity to oversized 64-digit numeric product numbers
- Inventory stocktake Numeric(14, 3) overflow guard, date bounds, and ASCII ISO currency
- Forening batch dues chunking, int32 filtering, and gift date bounds
- Closed-company guards on domain service writers across all five modules
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core.clock import utc_now
from myntos.domain.crm import service as crm_service
from myntos.domain.forening import service as forening_service
from myntos.domain.lager import service as lager_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.produkter import service as produkt_service
from myntos.domain.tilbud import service as tilbud_service
from tests.conftest import register, write

OVER_INT32 = 2_147_483_648
HUGE_INT = 9_999_999_999_999
THIS_YEAR = date.today().year


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str,
    vat_registered: bool = True,
    vat_registered_from: str | None = None,
) -> int:
    session = register(client, email=email, full_name="Audit Eier", organization_name="Audit AS")
    org_id = int(session["memberships"][0]["organization_id"])
    body: dict[str, Any] = {
        "organization_id": org_id,
        "orgnr": orgnr,
        "name": "Audit Drift AS",
        "first_financial_year": THIS_YEAR,
        "vat_registered": vat_registered,
    }
    res = write(client, "POST", "/api/v1/companies", json=body)
    assert res.status_code == 201, res.text
    cid = int(res.json()["id"])
    if vat_registered_from is not None:
        patched = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={"vat_registered_from": vat_registered_from},
        )
        assert patched.status_code == 200, patched.text
    return cid


def test_tilbud_ordrebekreftelse_fingerprint_and_vat_boundary(client: TestClient) -> None:
    """Promoting tilbud -> ordrebekreftelse keeps fingerprint exact and checks VAT date boundary."""
    cid = _setup_company(
        client,
        email="tilbud-audit@nordlys.no",
        orgnr="910000004",
        vat_registered=True,
        vat_registered_from=f"{THIS_YEAR}-06-01",
    )

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Kunde AS",
            "issue_date": f"{THIS_YEAR}-06-10",
            "valid_until": f"{THIS_YEAR}-07-10",
            "intro_text": "Linje 1\nLinje 2",
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "2",
                    "unit": "timer",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    quote = created.json()
    qid = int(quote["id"])

    # Promoting with a delivery_date before vat_registered_from must be refused (422).
    bad_vat_date = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{qid}/status",
        json={
            "status": "ordrebekreftelse",
            "delivery_date": f"{THIS_YEAR}-05-15",
            "expected_fingerprint": quote["content_fingerprint"],
        },
    )
    assert bad_vat_date.status_code == 422, bad_vat_date.text

    # Promoting with a valid delivery_date must align accepted_fingerprint == content_fingerprint.
    promoted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{qid}/status",
        json={
            "status": "ordrebekreftelse",
            "delivery_date": f"{THIS_YEAR}-06-20",
            "expected_fingerprint": quote["content_fingerprint"],
        },
    )
    assert promoted.status_code == 200, promoted.text
    order = promoted.json()
    assert order["kind"] == "ordrebekreftelse"
    assert order["status"] == "akseptert"
    assert order["delivery_date"] == f"{THIS_YEAR}-06-20"
    assert order["accepted_fingerprint"] == order["content_fingerprint"]

    # Non-ASCII digits in buyer_orgnr are rejected cleanly.
    bad_orgnr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={"buyer_name": "Test", "buyer_orgnr": "²²²²²²²²²"},
    )
    assert bad_orgnr.status_code == 422, bad_orgnr.text


def test_tilbud_and_produkter_int32_nul_and_64digit_product_number(client: TestClient) -> None:
    """Guard PG int32 bounds, NUL/C0 chars, and 64-digit numeric product_number increment."""
    cid = _setup_company(client, email="prod-audit@nordlys.no", orgnr="910000012")

    # 1. Oversized 64-digit numeric product_number must never break next auto-numbered product.
    big_num = "9" * 64
    p_big = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"product_number": big_num, "name": "Importert SKU", "unit_price": "100.00"},
    )
    assert p_big.status_code == 201, p_big.text
    assert p_big.json()["product_number"] == big_num

    p_auto = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Vanlig vare", "unit_price": "250.00"},
    )
    assert p_auto.status_code == 201, p_auto.text
    assert p_auto.json()["product_number"] == "1001"

    # 2. Out-of-range int32 IDs return 404; offsets > int32 return 422.
    assert client.get(f"/api/v1/companies/{cid}/tilbud/{HUGE_INT}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/tilbud/0").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/tilbud?offset={OVER_INT32}").status_code == 422
    assert client.get(f"/api/v1/companies/{cid}/produkter/{HUGE_INT}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/produkter?offset={OVER_INT32}").status_code == 422

    # 3. NUL and C0 control bytes rejected with 422 on writes; NUL in ?sok= sanitized.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/tilbud",
            json={"buyer_name": "Bad\x00Name"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/produkter",
            json={"name": "Bad\x07Prod", "unit_price": "10.00"},
        ).status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/tilbud", params={"sok": "foo\x00bar"}).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/produkter", params={"sok": "foo\x00bar"}).status_code
        == 200
    )


def test_crm_int32_and_control_char_guards(client: TestClient) -> None:
    """CRM routes reject NUL/C0 chars and out-of-range int32 IDs/offsets without 500."""
    cid = _setup_company(client, email="crm-audit@nordlys.no", orgnr="910000020")

    assert (
        client.get(f"/api/v1/companies/{cid}/crm/kontakter?offset={OVER_INT32}").status_code == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/crm/kontakter?party_id={OVER_INT32}").status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/crm/muligheter?offset={OVER_INT32}").status_code == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/crm/aktiviteter?deal_id={OVER_INT32}").status_code
        == 422
    )
    assert client.get(f"/api/v1/companies/{cid}/crm/muligheter/{HUGE_INT}").status_code == 404
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/crm/kontakter/{HUGE_INT}",
            json={"full_name": "Ny"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/crm/aktiviteter/{HUGE_INT}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/muligheter",
            json={"title": "Avtale\x00X", "value_nok": "100.00"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/muligheter",
            json={"title": "Avtale", "quote_id": HUGE_INT},
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/crm/muligheter", params={"sok": "a\x00b"}).status_code
        == 200
    )


def test_lager_int32_nul_dates_currency_and_stocktake_qty_overflow(client: TestClient) -> None:
    """Lager enforces int32 bounds, NUL/C0 guards, date/currency checks, and Numeric(14,3) caps."""
    cid = _setup_company(client, email="lager-audit@nordlys.no", orgnr="910000039")

    wh_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "HOVED", "name": "Hovedlager"},
    )
    assert wh_res.status_code == 201, wh_res.text
    wh_id = int(wh_res.json()["id"])

    prod_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Skruer", "unit_price": "10.00", "cost_price": "1.00"},
    )
    assert prod_res.status_code == 201, prod_res.text
    prod_id = int(prod_res.json()["id"])

    sup_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Grossist AS"},
    )
    assert sup_res.status_code == 201, sup_res.text
    sup_id = int(sup_res.json()["id"])

    # Control chars rejected on request bodies and pick-list query param.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/lagre",
            json={"code": "L\x002", "name": "Bad"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/lager/lagre/{wh_id}/plukkliste/pdf",
            params={"reference": "ref\x00bad"},
        ).status_code
        == 422
    )

    # Out-of-range int32 lookups return 404/422 instead of 500.
    assert (
        client.get(f"/api/v1/companies/{cid}/lager/oversikt?warehouse_id={HUGE_INT}").status_code
        == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/lager/innkjopsordrer/{HUGE_INT}").status_code == 404
    assert (
        client.get(f"/api/v1/companies/{cid}/lager/bevegelser?product_id={OVER_INT32}").status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/varetelling",
            json={
                "warehouse_id": wh_id,
                "counted_on": f"{THIS_YEAR}-06-01",
                "items": [{"product_id": HUGE_INT, "counted_qty": "0"}],
            },
        ).status_code
        == 404
    )

    # Out-of-range dates & non-ASCII currency rejected cleanly.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh_id,
                "product_id": prod_id,
                "movement_kind": "mottak",
                "quantity_delta": "1",
                "unit_cost": "1.00",
                "moved_on": "1999-12-31",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/innkjopsordrer",
            json={
                "supplier_id": sup_id,
                "warehouse_id": wh_id,
                "order_date": f"{THIS_YEAR}-06-01",
                "currency": "ÆØÅ",
                "lines": [{"description": "Vare", "ordered_qty": "1", "unit_price": "10.00"}],
            },
        ).status_code
        == 422
    )

    # Accumulated negative movements exceeding -_MAX_STOCK_QTY must return 422, not 500.
    for _ in range(2):
        mov = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh_id,
                "product_id": prod_id,
                "movement_kind": "uttak",
                "quantity_delta": "-60000000000.000",
                "unit_cost": "0.00",
                "moved_on": f"{THIS_YEAR}-06-01",
            },
        )
        assert mov.status_code == 201, mov.text

    overflow_stocktake = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh_id,
            "counted_on": f"{THIS_YEAR}-06-02",
            "items": [{"product_id": prod_id, "counted_qty": "0"}],
        },
    )
    assert overflow_stocktake.status_code == 422, overflow_stocktake.text


def test_forening_int32_nul_and_gift_date_guards(client: TestClient) -> None:
    """Forening guards int32 IDs/offsets, NUL/C0 control bytes, and gift date range."""
    cid = _setup_company(client, email="forening-audit@nordlys.no", orgnr="910000047")

    assert (
        client.get(f"/api/v1/companies/{cid}/forening/medlemmer?offset={OVER_INT32}").status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/forening/gaver?offset={OVER_INT32}").status_code == 422
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/forening/medlemmer/{HUGE_INT}",
            json={"active": False},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/forening/gaver/{HUGE_INT}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/medlemmer",
            json={"full_name": "Medlem\x00X", "annual_dues_nok": "500.00"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/kontingent/fakturer",
            json={"year": THIS_YEAR, "member_ids": [HUGE_INT]},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/gaver",
            json={
                "donor_name": "Giver AS",
                "gift_date": "1999-05-01",
                "amount_nok": "600.00",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/gaver",
            json={
                "donor_name": "Giver AS",
                "gift_date": f"{THIS_YEAR}-05-01",
                "amount_nok": "600.00",
                "transaction_pk": HUGE_INT,
            },
        ).status_code
        == 422
    )


def test_closed_company_guards_across_all_five_domain_services(
    client: TestClient, database_url: str
) -> None:
    """Writers in tilbud, produkter, crm, lager, and forening refuse closed companies."""
    cid = _setup_company(client, email="closed-audit@nordlys.no", orgnr="910000055")

    async def _exercise_closed_company() -> None:
        engine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as db:
                company = await db.get(Company, cid)
                assert company is not None
                company.closed_at = utc_now()
                await db.commit()

                with pytest.raises(CompanyNotFoundError):
                    await tilbud_service.create_quote(db, company=company, buyer_name="Kunde AS")

                with pytest.raises(CompanyNotFoundError):
                    await produkt_service.create_product(
                        db, company=company, name="Vare", unit_price=Decimal("100.00")
                    )

                with pytest.raises(CompanyNotFoundError):
                    await crm_service.create_deal(db, company=company, title="Avtale")

                with pytest.raises(CompanyNotFoundError):
                    await lager_service.create_warehouse(
                        db, company=company, code="W1", name="Lager"
                    )

                with pytest.raises(CompanyNotFoundError):
                    await forening_service.create_member(db, company=company, full_name="Medlem")
        finally:
            await engine.dispose()

    asyncio.run(_exercise_closed_company())
