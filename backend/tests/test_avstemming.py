"""Comprehensive tests for Tier 3 #39, #41, and #43:

- #39 Free counterparty register & VAT warnings (Enhetsregisteret + MVA-registeret)
- #41 Guided forskuddsskatt (AS 2540 / ENK 2060) & skatteoppgjør preview/booking
- #43 6-area period & year-end reconciliation center + auditor documentation ZIP
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.amelding import service as amelding_service
from myntos.core.config import get_settings
from myntos.domain.parter import warnings as party_warnings
from myntos.domain.skatt import krav as krav_domain
from myntos.domain.skatt.krav import PILOT_MERKNAD, KravOversikt
from myntos.integrations import brreg
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.integrations.skatteetaten.krav import KravItem
from tests.conftest import insert_system_user, join_company, register, write

FIXTURES_BANK = Path(__file__).parent / "fixtures" / "bank"
CAMT_MARCH = (FIXTURES_BANK / "camt053_v02_mars.xml").read_bytes()
BANK_ACCOUNT = "15062033158"
YEAR = 2026
TENOR_FNR = "26829398612"


@pytest.fixture(autouse=True)
def _clean_register_warning_cache() -> Iterator[None]:
    party_warnings.clear_cache()
    yield
    party_warnings.clear_cache()


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _create_company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Avstemming AS",
    organisation_form: str = "AS",
    vat_registered: bool = True,
    first_financial_year: int = YEAR,
    bank_account: str = BANK_ACCOUNT,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session = session or register(client)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "organisation_form": organisation_form,
            "first_financial_year": first_financial_year,
            "vat_registered": vat_registered,
            "in_foretaksregisteret": organisation_form == "AS",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "bank_account": bank_account,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _make_unit(
    orgnr: str,
    *,
    name: str = "Eksempel AS",
    organisation_form: str = "AS",
    registered_in_vat_register: bool = True,
    bankrupt: bool = False,
    under_liquidation: bool = False,
    under_forced_liquidation: bool = False,
    deleted_on: str | None = None,
) -> brreg.RegisteredUnit:
    return brreg.RegisteredUnit(
        orgnr=orgnr,
        name=name,
        organisation_form=organisation_form,
        organisation_form_description=None,
        address_line="Storgata 1",
        postal_code="0150",
        city="OSLO",
        registered_in_vat_register=registered_in_vat_register,
        registered_in_foretaksregisteret=True,
        bankrupt=bankrupt,
        under_liquidation=under_liquidation,
        under_forced_liquidation=under_forced_liquidation,
        deleted_on=deleted_on,
    )


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str = "leverandor",
    name: str = "Leverandør AS",
    orgnr: str | None = "923609016",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": party_type,
            "name": name,
            "orgnr": orgnr,
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _post_manual(
    client: TestClient,
    company_id: int,
    *,
    entry_date: str,
    description: str,
    reason: str,
    lines: list[dict[str, Any]],
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": entry_date,
            "description": description,
            "explanation": reason,
            "lines": lines,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _check_by_code(report: dict[str, Any], code: str) -> dict[str, Any]:
    return cast(dict[str, Any], next(item for item in report["checks"] if item["code"] == code))


# ---------------------------------------------------------------------------
# Part A: Tier 3 #39 Counterparty register & VAT warnings
# ---------------------------------------------------------------------------


def test_register_warnings_flags_konkurs_avvikling_slettet_and_non_vat_supplier(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_company(client)
    cid = int(company["id"])

    units: dict[str, brreg.RegisteredUnit | Exception] = {
        "923609016": _make_unit("923609016", name="KONKURS AS", bankrupt=True),
        "984851006": _make_unit("984851006", name="TVANG AS", under_forced_liquidation=True),
        "914778271": _make_unit("914778271", name="AVVIKLING AS", under_liquidation=True),
        "974760673": brreg.UnitDeletedError("974760673"),
        "986252932": _make_unit("986252932", name="SLETTET 200 AS", deleted_on="2025-11-01"),
        "971526920": _make_unit(
            "971526920", name="IKKE MVA LEVERANDOR AS", registered_in_vat_register=False
        ),
        "912001059": brreg.UnitNotFoundError("912001059"),
    }

    async def fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        target = units[orgnr]
        if isinstance(target, Exception):
            raise target
        return target

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)

    # 1. Konkurs -> critical with exact required Bokmål message.
    r_konkurs = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "923 609 016"},
    )
    assert r_konkurs.status_code == 200, r_konkurs.text
    d_konkurs = r_konkurs.json()
    assert d_konkurs["company_id"] == cid
    assert d_konkurs["checked"] is True
    assert d_konkurs["bankrupt"] is True
    assert d_konkurs["register_status"] == "advarsel"
    assert any(
        w["code"] == "konkurs"
        and w["severity"] == "kritisk"
        and "Selskapet er under konkursbehandling i Brønnøysundregistrene" in w["message"]
        for w in d_konkurs["warnings"]
    )

    # 2. Under tvangsavvikling -> high.
    r_tvang = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "984851006"},
    )
    assert r_tvang.status_code == 200
    assert any(
        w["code"] == "under_tvangsavvikling" and w["severity"] == "hoy"
        for w in r_tvang.json()["warnings"]
    )

    # 3. Under avvikling -> high.
    r_avv = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "914778271"},
    )
    assert r_avv.status_code == 200
    assert any(
        w["code"] == "under_avvikling" and w["severity"] == "hoy" for w in r_avv.json()["warnings"]
    )

    # 4. Slettet (410 UnitDeletedError) -> critical.
    r_del = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "974760673"},
    )
    assert r_del.status_code == 200
    assert r_del.json()["register_status"] == "slettet"
    assert any(
        w["code"] == "slettet" and w["severity"] == "kritisk" for w in r_del.json()["warnings"]
    )

    # 5. Slettet (200 with deleted_on) -> critical.
    r_del2 = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "986252932"},
    )
    assert r_del2.status_code == 200
    assert r_del2.json()["register_status"] == "slettet"
    assert r_del2.json()["deleted_on"] == "2025-11-01"

    # 6. Supplier not in MVA register: clean when med_mva=false, high warning when med_mva=true.
    r_no_mva_flag = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "971526920", "med_mva": "false"},
    )
    assert r_no_mva_flag.status_code == 200
    assert r_no_mva_flag.json()["warnings"] == []
    assert r_no_mva_flag.json()["register_status"] == "ok"

    r_with_mva = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "971526920", "med_mva": "true"},
    )
    assert r_with_mva.status_code == 200
    assert any(
        w["code"] == "ikke_mva_registrert"
        and w["severity"] == "hoy"
        and "merverdiavgiftsloven § 8-1" in w["message"]
        for w in r_with_mva.json()["warnings"]
    )

    # 7. Not found -> ikke_funnet warning.
    r_missing = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "912001059"},
    )
    assert r_missing.status_code == 200
    assert r_missing.json()["register_status"] == "ikke_funnet"
    assert any(w["code"] == "ikke_funnet" for w in r_missing.json()["warnings"])


def test_register_warnings_batch_auto_detects_vat_supplier_and_degrades_gracefully(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client)
    company = _create_company(client, session=session)
    cid = int(company["id"])

    # Sibling company to verify cross-company party isolation.
    sibling = _create_company(client, orgnr="910000012", name="Andre AS", session=session)
    sibling_party = _create_party(client, int(sibling["id"]), name="Hemmelig AS", orgnr="923609016")

    supplier = _create_party(
        client, cid, party_type="leverandor", name="Ureg Leverandør AS", orgnr="971526920"
    )
    private_customer = _create_party(client, cid, party_type="kunde", name="Ola Privat", orgnr=None)

    # Post an input-VAT cashflow expense naming `supplier` so batch check detects VAT automatically.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-02-10",
            "gross_amount": "1250.00",
            "description": "Kontorutstyr med mva",
            "party_id": supplier["id"],
        },
    )
    assert cf.status_code == 201, cf.text

    # Default conftest fixture makes brreg unreachable -> graceful HTTP 200 degradation!
    outage = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier["id"]},
    )
    assert outage.status_code == 200, outage.text
    assert outage.json()["checked"] is False
    assert outage.json()["register_status"] == "utilgjengelig"
    assert outage.json()["warnings"] == []

    # Cross-company party_pk returns 404.
    cross = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": sibling_party["id"]},
    )
    assert cross.status_code == 404

    # Now mock Brreg returning non-VAT-registered supplier -> auto-flagged in batch check!
    async def fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        return _make_unit(orgnr, name="UREG LEVERANDOR AS", registered_in_vat_register=False)

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)

    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        json={
            "party_ids": [supplier["id"], private_customer["id"], sibling_party["id"]],
            "med_mva": False,
        },
    )
    assert batch.status_code == 200, batch.text
    data = batch.json()
    assert data["company_id"] == cid
    # Sibling party silently excluded; only 2 company parties returned.
    assert len(data["results"]) == 2
    assert data["checked_count"] == 1
    assert data["warning_count"] == 1
    assert data["unavailable_count"] == 0

    by_pk = {item["party_pk"]: item for item in data["results"]}
    assert any(w["code"] == "ikke_mva_registrert" for w in by_pk[supplier["id"]]["warnings"])
    assert by_pk[private_customer["id"]]["register_status"] == "mangler_orgnr"
    assert by_pk[private_customer["id"]]["warnings"] == []

    # Batch size > 50 rejected with 422.
    too_many = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        json={"party_ids": list(range(1, 52)), "med_mva": False},
    )
    assert too_many.status_code == 422

    # Missing both orgnr and party_pk -> 422.
    neither = client.get(f"/api/v1/companies/{cid}/parter/registerkontroll")
    assert neither.status_code == 422


# ---------------------------------------------------------------------------
# Part B: Tier 3 #41 Guided Forskuddsskatt & Skatteoppgjør Booking
# ---------------------------------------------------------------------------


def test_forskuddsskatt_as_and_enk_plus_period_lock(client: TestClient) -> None:
    session = register(client)
    as_co = _create_company(
        client, orgnr="910000004", name="Skatt AS", organisation_form="AS", session=session
    )
    enk_co = _create_company(
        client, orgnr="910000012", name="Skatt ENK", organisation_form="ENK", session=session
    )
    as_id = int(as_co["id"])
    enk_id = int(enk_co["id"])

    # 1. AS preview creates zero vouchers and returns 200.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{as_id}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR,
            "payment_date": f"{YEAR}-02-15",
            "amount": "25000.00",
            "term": 1,
            "preview_only": True,
        },
    )
    assert preview.status_code == 200, preview.text
    p_data = preview.json()
    assert p_data["preview_only"] is True
    assert p_data["voucher_id"] is None
    assert p_data["is_enk"] is False
    assert p_data["postable"] is True
    assert [
        (line["account_number"], line["debit"], line["credit"]) for line in p_data["lines"]
    ] == [
        ("2540", "25000.00", "0.00"),
        ("1920", "0.00", "25000.00"),
    ]

    # 2. AS booking creates immutable BILAG voucher and auto-creates 2540 with valid SAF-T mapping.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{as_id}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR,
            "payment_date": f"{YEAR}-02-15",
            "amount": "25000.00",
            "term": 1,
            "preview_only": False,
        },
    )
    assert booked.status_code == 201, booked.text
    b_data = booked.json()
    assert b_data["voucher_id"] is not None
    assert b_data["journal_id"] == "BILAG"
    assert b_data["voucher_type"] == "forskuddsskatt"
    assert b_data["total_debit"] == "25000.00"
    assert b_data["total_credit"] == "25000.00"

    # Verify 2540 now appears in tax_balances on /avstemming.
    rec = client.get(
        f"/api/v1/companies/{as_id}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-01"},
    )
    assert rec.status_code == 200, rec.text
    assert rec.json()["tax_balances"]["account_2540_advance_tax"] == "25000.00"

    # 3. ENK books Dr 2060 / Cr 1920 with honest private-cost explanation.
    enk_booked = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_id}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR,
            "payment_date": f"{YEAR}-03-15",
            "amount": "15000.00",
            "term": 1,
        },
    )
    assert enk_booked.status_code == 201, enk_booked.text
    eb = enk_booked.json()
    assert eb["is_enk"] is True
    assert "privat" in eb["explanation"].lower()
    assert [(line["account_number"], line["debit"], line["credit"]) for line in eb["lines"]] == [
        ("2060", "15000.00", "0.00"),
        ("1920", "0.00", "15000.00"),
    ]

    # 4. Locking February blocks new forskuddsskatt dated in February (409 period_locked).
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{as_id}/periodelas/laas",
        json={"aar": YEAR, "maaned": 2, "notat": "Låst etter avstemming"},
    )
    assert lock.status_code == 200, lock.text

    blocked_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{as_id}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR,
            "payment_date": f"{YEAR}-02-20",
            "amount": "5000.00",
            "preview_only": True,
        },
    )
    assert blocked_preview.status_code == 200
    assert blocked_preview.json()["postable"] is False
    assert blocked_preview.json()["blocking_reason"] is not None

    blocked_post = write(
        client,
        "POST",
        f"/api/v1/companies/{as_id}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR,
            "payment_date": f"{YEAR}-02-20",
            "amount": "5000.00",
        },
    )
    assert blocked_post.status_code == 409
    assert blocked_post.json()["code"] == "period_locked"


def test_skatteoppgjor_restskatt_refund_interest_and_year_end_closing_compat(
    client: TestClient,
) -> None:
    session = register(client)
    as_co = _create_company(
        client, orgnr="910000004", name="Oppgjør AS", organisation_form="AS", session=session
    )
    cid = int(as_co["id"])

    # Seed prior-year tax provision of 40 000 on 2500 via opening balance,
    # and 30 000 forskuddsskatt on 2540.
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "year": YEAR,
            "lines": [
                {"account_number": "1920", "debit": "100000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "60000.00"},
                {"account_number": "2500", "debit": "0.00", "credit": "40000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text

    adv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR - 1,
            "payment_date": f"{YEAR}-02-15",
            "amount": "30000.00",
            "term": 1,
        },
    )
    assert adv.status_code == 201, adv.text

    # Case 1: Restskatt! Assessed tax 44 000 (4 000 under-provision -> Dr 8300),
    # rentetillegg -450.55 (non-deductible -> Dr 8150).
    # Net restskatt = 44 000 - 30 000 + 450.55 = 14 450.55 on 2500 (no bank).
    # Delta on 2500: was 40 000 Cr -> becomes 14 450.55 Cr (Dr 2500 25 549.45).
    # Balanced: Dr 2500 + Dr 8300 + Dr 8150 == 30 000.00 == Cr 2540.
    prev_rest = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-15",
            "assessed_tax": "44000.00",
            "interest_amount": "-450.55",
            "settlement_direction": "restskatt",
            "book_bank_settlement": False,
        },
    )
    assert prev_rest.status_code == 200, prev_rest.text
    pr = prev_rest.json()
    assert pr["preview_only"] is True
    assert pr["provision_booked"] == "40000.00"
    assert pr["advance_tax_paid"] == "30000.00"
    assert pr["tax_correction"] == "4000.00"
    assert pr["net_payable"] == "14450.55"
    assert pr["settlement_direction"] == "restskatt"
    assert pr["total_debit"] == pr["total_credit"] == "30000.00"
    assert any("ikke fradragsberettiget" in note.lower() for note in pr["notes"])

    # Wrong direction guard marks preview non-postable and refuses booking with 422.
    bad_dir_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-15",
            "assessed_tax": "44000.00",
            "interest_amount": "-450.55",
            "settlement_direction": "tilgode",
        },
    )
    assert bad_dir_prev.status_code == 200
    assert bad_dir_prev.json()["postable"] is False
    assert bad_dir_prev.json()["blocking_reason"] is not None

    bad_dir_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-15",
            "assessed_tax": "44000.00",
            "interest_amount": "-450.55",
            "settlement_direction": "tilgode",
        },
    )
    assert bad_dir_book.status_code == 422
    assert bad_dir_book.json()["code"] == "invalid_tax_booking"

    # Book the restskatt settlement.
    booked_rest = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-15",
            "assessed_tax": "44000.00",
            "interest_amount": "-450.55",
            "settlement_direction": "restskatt",
            "book_bank_settlement": False,
        },
    )
    assert booked_rest.status_code == 201, booked_rest.text
    assert booked_rest.json()["voucher_type"] == "skatteoppgjor"

    # Verify ledger balances after booking: 2540 == 0.00, 2500 == 14 450.55.
    rec_after = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-10-31"},
    ).json()
    assert rec_after["tax_balances"]["account_2540_advance_tax"] == "0.00"
    assert rec_after["tax_balances"]["account_2500_provision"] == "14450.55"
    assert rec_after["tax_balances"]["net_payable"] == "14450.55"

    # Verify year-end closing (arsavslutning) is NOT blocked by the BILAG 8300 adjustment!
    closing_plan = client.get(f"/api/v1/companies/{cid}/arsavslutning", params={"aar": YEAR})
    assert closing_plan.status_code == 200, closing_plan.text
    blocking_codes = [f["code"] for f in closing_plan.json()["findings"] if f["severity"] == "feil"]
    assert "allerede_disponert" not in blocking_codes

    # Case 2: Refund (tilgode) + over-provision + tax-free 8050 + bank settlement.
    co2 = _create_company(
        client, orgnr="910000012", name="Tilgode AS", organisation_form="AS", session=session
    )
    cid2 = int(co2["id"])
    ib2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/inngaende-balanse",
        json={
            "year": YEAR,
            "lines": [
                {"account_number": "1920", "debit": "100000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "50000.00"},
                {"account_number": "2500", "debit": "0.00", "credit": "50000.00"},
            ],
        },
    )
    assert ib2.status_code == 201, ib2.text

    adv2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/avstemming/forskuddsskatt",
        json={
            "income_year": YEAR - 1,
            "payment_date": f"{YEAR}-02-15",
            "amount": "45000.00",
        },
    )
    assert adv2.status_code == 201, adv2.text

    # Assessed tax 38 000 (over-provision 12 000 -> Cr 8300), interest +320.25 -> Cr 8050.
    # Refund = 45 000 - 38 000 + 320.25 = 7 320.25 -> Dr 1920 Bank.
    # Balanced: Dr 2500 (50000) + Dr 1920 (7320.25) == Cr 2540 + Cr 8300 + Cr 8050.
    refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/avstemming/skatteoppgjor",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-20",
            "assessed_tax": "38000.00",
            "interest_amount": "320.25",
            "settlement_direction": "tilgode",
            "book_bank_settlement": True,
        },
    )
    assert refund.status_code == 201, refund.text
    rf = refund.json()
    assert rf["settlement_direction"] == "tilgode"
    assert rf["tax_correction"] == "-12000.00"
    assert rf["net_payable"] == "-7320.25"
    assert rf["total_debit"] == rf["total_credit"] == "57320.25"
    assert any("skattefri" in note.lower() for note in rf["notes"])
    assert any(
        line["account_number"] == "1920" and line["debit"] == "7320.25" for line in rf["lines"]
    )
    assert any(
        line["account_number"] == "8050" and line["credit"] == "320.25" for line in rf["lines"]
    )

    rec2 = client.get(
        f"/api/v1/companies/{cid2}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-10-31"},
    ).json()
    assert rec2["tax_balances"]["account_2500_provision"] == "0.00"
    assert rec2["tax_balances"]["account_2540_advance_tax"] == "0.00"
    assert rec2["tax_balances"]["net_payable"] == "0.00"

    # Case 3: ENK skatteoppgjør requires book_bank_settlement=True and uses 2060/1920.
    enk = _create_company(
        client, orgnr="910000020", name="Oppgjør ENK", organisation_form="ENK", session=session
    )
    enk_id = int(enk["id"])
    enk_no_bank_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_id}/avstemming/skatteoppgjor/forhandsvis",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-20",
            "assessed_tax": "10000.00",
            "book_bank_settlement": False,
        },
    )
    assert enk_no_bank_prev.status_code == 200
    assert enk_no_bank_prev.json()["postable"] is False

    enk_no_bank_book = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_id}/avstemming/skatteoppgjor",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-20",
            "assessed_tax": "10000.00",
            "book_bank_settlement": False,
        },
    )
    assert enk_no_bank_book.status_code == 422
    assert enk_no_bank_book.json()["code"] == "invalid_tax_booking"

    enk_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_id}/avstemming/skatteoppgjor",
        json={
            "income_year": YEAR - 1,
            "settlement_date": f"{YEAR}-10-20",
            "assessed_tax": "10000.00",
            "advance_tax_paid": "6000.00",
            "book_bank_settlement": True,
        },
    )
    assert enk_bank.status_code == 201, enk_bank.text
    assert [
        (line["account_number"], line["debit"], line["credit"]) for line in enk_bank.json()["lines"]
    ] == [
        ("2060", "4000.00", "0.00"),
        ("1920", "0.00", "4000.00"),
    ]


# ---------------------------------------------------------------------------
# Part C: Tier 3 #43 6-Area Reconciliation Center + Auditor ZIP Export
# ---------------------------------------------------------------------------


def test_reconciliation_checks_bank_subledgers_vat_and_auditor_zip(client: TestClient) -> None:
    company = _create_company(client, vat_registered=True)
    cid = int(company["id"])

    # Invalid cutoff date outside requested year -> 422.
    bad_date = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR - 1}-12-31"},
    )
    assert bad_date.status_code == 422
    assert bad_date.json()["code"] == "invalid_reconciliation_period"

    # Initial clean company: bank missing statement (mangler_grunnlag), payroll ikke_relevant,
    # kunder/leverandører avstemt.
    initial = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
    )
    assert initial.status_code == 200, initial.text
    r0 = initial.json()
    assert r0["company_id"] == cid
    assert len(r0["checks"]) == 6
    assert _check_by_code(r0, "bank")["status"] == "mangler_grunnlag"
    assert _check_by_code(r0, "kundereskontro")["status"] == "avstemt"
    assert _check_by_code(r0, "leverandorreskontro")["status"] == "avstemt"
    assert _check_by_code(r0, "lonn")["status"] == "ikke_relevant"

    # Import March camt.053 (opening 10 000, closing 21 201, 3 lines) -> bank avvik.
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert imp.status_code == 201, imp.text

    # Add customer + sales invoice (1500 balanced) and supplier + bill (2400 balanced).
    customer = _create_party(client, cid, party_type="kunde", name="Kunde AS", orgnr="923609016")
    supplier = _create_party(client, cid, party_type="leverandor", name="Lev AS", orgnr="984851006")

    draft_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer["id"],
            "issue_date": f"{YEAR}-03-10",
            "due_date": f"{YEAR}-03-24",
            "delivery_date": f"{YEAR}-03-10",
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "10",
                    "unit": "timer",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_inv.status_code == 201, draft_inv.text
    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_inv.json()['id']}/utsted",
        json={"issue_date": f"{YEAR}-03-10"},
    )
    assert issued.status_code == 201, issued.text

    supp_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LEV-101",
            "invoice_date": f"{YEAR}-03-12",
            "due_date": f"{YEAR}-03-26",
            "type_code": "kontorrekvisita",
            "gross_amount": "2500.00",
            "description": "Kontormateriell",
        },
    )
    assert supp_inv.status_code == 201, supp_inv.text

    # Sales invoices are issued on today's date (bokføringsforskriften § 5-1),
    # so evaluate the reconciliation as of year-end to include all posted items.
    as_of_end = f"{YEAR}-12-31"
    r1 = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": as_of_end},
    ).json()
    assert _check_by_code(r1, "bank")["status"] == "avvik"
    assert _check_by_code(r1, "kundereskontro")["status"] == "avstemt"
    assert _check_by_code(r1, "kundereskontro")["gl_balance"] == "12500.00"
    assert _check_by_code(r1, "leverandorreskontro")["status"] == "avstemt"
    assert _check_by_code(r1, "leverandorreskontro")["gl_balance"] == "2500.00"
    # Post a February sale so term 1 (ended before year-end) has unfiled VAT -> avvik!
    cf_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-02-15",
            "gross_amount": "5000.00",
            "description": "Februar-salg med mva",
        },
    )
    assert cf_feb.status_code == 201, cf_feb.text

    # Introduce an unallocated manual posting directly onto 1500 (no party) -> kundereskontro avvik!
    _post_manual(
        client,
        cid,
        entry_date=f"{YEAR}-03-20",
        description="Uspesifisert føring på 1500",
        reason="Test av reskontroavvik",
        lines=[
            {"account_number": "1500", "debit": "500.00", "credit": "0.00"},
            {"account_number": "1920", "debit": "0.00", "credit": "500.00"},
        ],
    )

    r2 = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": as_of_end},
    ).json()
    assert _check_by_code(r2, "kundereskontro")["status"] == "avvik"
    assert _check_by_code(r2, "kundereskontro")["difference"] == "500.00"
    assert _check_by_code(r2, "mva")["status"] == "avvik"
    assert r2["summary"]["avvik_antall"] >= 3

    # Download Auditor Documentation ZIP and verify PDF, CSVs, and SHA-256 manifest.
    zip_resp = client.get(
        f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip",
        params={"aar": YEAR, "dato": as_of_end},
    )
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = set(zf.namelist())
        pdf_name = f"avstemming-sammendrag-{YEAR}.pdf"
        expected_files = {
            pdf_name,
            "avstemming-oversikt.csv",
            "bank-avvik.csv",
            "kunder-apne.csv",
            "leverandorer-apne.csv",
            "skatt-og-mva.csv",
            "manifest.json",
        }
        assert names == expected_files

        # Validate PDF magic header, trailer, and extractable text with pypdf.
        pdf_bytes = zf.read(pdf_name)
        assert pdf_bytes.startswith(b"%PDF-1.4")
        assert pdf_bytes.rstrip().endswith(b"%%EOF")
        reader = PdfReader(io.BytesIO(pdf_bytes))
        assert len(reader.pages) >= 1
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        assert "Avstemming AS" in extracted
        assert "Kundereskontro" in extracted

        # Validate CSVs have UTF-8 BOM and semicolon delimiter for Norwegian Excel.
        for csv_name in (
            "avstemming-oversikt.csv",
            "bank-avvik.csv",
            "kunder-apne.csv",
            "leverandorer-apne.csv",
            "skatt-og-mva.csv",
        ):
            raw_csv = zf.read(csv_name)
            assert raw_csv.startswith(b"\xef\xbb\xbf"), f"{csv_name} missing UTF-8 BOM"
            text_csv = raw_csv.decode("utf-8-sig")
            assert ";" in text_csv

        # Verify manifest.json SHA-256 checksums match actual bytes of every file.
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["company_id"] == cid
        assert manifest["year"] == YEAR
        assert manifest["as_of"] == as_of_end
        assert len(manifest["files"]) == 6
        for entry in manifest["files"]:
            actual_bytes = zf.read(entry["filename"])
            assert entry["byte_size"] == len(actual_bytes)
            assert entry["sha256"] == hashlib.sha256(actual_bytes).hexdigest()


def test_reconciliation_bank_balanced_when_gl_matches_statement(client: TestClient) -> None:
    company = _create_company(client, vat_registered=False)
    cid = int(company["id"])

    # Opening balance 10 000 kr on 1920 matching CAMT_MARCH opening_balance.
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "year": YEAR,
            "lines": [
                {"account_number": "1920", "debit": "10000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "10000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text

    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert imp.status_code == 201, imp.text

    # Book every imported bank line via the bank posting path so all 3 lines match
    # and GL 1920 equals the statement closing balance (21 201.00 kr).
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": "uavstemt"}).json()
    assert len(lines) == 3
    for line in lines:
        type_code = "salg_hoy_sats" if line["direction"] == "inn" else "kontorrekvisita"
        post = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/bilag",
            json={"type_code": type_code, "description": line["remittance"] or "Bankpost"},
        )
        assert post.status_code == 201, post.text

    rec = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
    ).json()
    bank_check = _check_by_code(rec, "bank")
    assert bank_check["status"] == "avstemt"
    assert bank_check["gl_balance"] == "21201.00"
    assert bank_check["reference_balance"] == "21201.00"
    assert bank_check["difference"] == "0.00"
    # Non-VAT-registered company with zero VAT lines -> mva is ikke_relevant.
    assert _check_by_code(rec, "mva")["status"] == "ikke_relevant"


def test_reconciliation_payroll_feriepenger_and_opt_in_skatteetaten(
    client: TestClient,
    payroll_pii_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del payroll_pii_key
    company = _create_company(client, orgnr="910000012", name="Lønn Avstemming AS")
    cid = int(company["id"])

    # Configure payroll underenhet, employee, and post March payroll run.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": "910000020"},
        ).status_code
        == 200
    )
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Lønn", "fnr": TENOR_FNR, "employee_number": "1"},
    ).json()
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp['id']}/skattekort",
            json={"skattekort_type": "prosentkort", "year": YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp['id']}/arbeidsforhold",
            json={
                "start_date": f"{YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1120105",
            },
        ).status_code
        == 201
    )
    draft_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": YEAR, "month": 3, "payday": f"{YEAR}-03-25"},
    )
    assert draft_run.status_code == 201, draft_run.text
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/{draft_run.json()['id']}/bokfor",
        ).status_code
        == 200
    )

    # Before A-melding is accepted: lonn check flags avvik (reported 0 != ledger 50 000).
    rec_unfiled = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
    ).json()
    assert _check_by_code(rec_unfiled, "lonn")["status"] == "avvik"

    # Submit and confirm A03 for March using stubbed Skatteetaten client -> lonn becomes avstemt!
    insert_system_user(
        client,
        cid,
        resources=(
            systemregister.AMELDING_RESOURCE,
            systemregister.AMELDING_AVSTEMMING_RESOURCE,
        ),
    )
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()

    class _StubToken:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "stub-token"

    def _transport(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                201, json={"forsendelsesId": "fors-1", "dialogId": "dlg-1", "status": "MOTTATT"}
            )
        return httpx.Response(
            200,
            json={
                "status": "GODKJENT",
                "meldinger": [],
                "betalingsinformasjon": {
                    "kontonummer": "76940524802",
                    "forskuddstrekkKid": "111",
                    "arbeidsgiveravgiftKid": "222",
                },
            },
        )

    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _StubToken)
    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda _s=None: httpx.AsyncClient(transport=httpx.MockTransport(_transport)),
    )

    send = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": YEAR, "month": 3},
    )
    assert send.status_code == 201, send.text
    poll = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/innsendinger/{send.json()['id']}/oppdater",
    )
    assert poll.status_code == 200, poll.text

    rec_balanced = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
    ).json()
    lonn_ok = _check_by_code(rec_balanced, "lonn")
    assert lonn_ok["status"] == "avstemt", lonn_ok
    # 12.0 % default feriepenger on 50 000 = 6 000.00 kr reconciled on 2940!
    assert any(
        m["label"] == "2940 Skyldige feriepenger (hovedbok)" and m["amount"] == "6000.00"
        for m in lonn_ok["metrics"]
    )

    # Manual drift on 2940 -> lonn check catches feriepenger discrepancy!
    _post_manual(
        client,
        cid,
        entry_date=f"{YEAR}-03-28",
        description="Feilføring på 2940",
        reason="Test av feriepengeavvik",
        lines=[
            {"account_number": "2940", "debit": "0.00", "credit": "100.00"},
            {"account_number": "5000", "debit": "100.00", "credit": "0.00"},
        ],
    )
    rec_drift = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
    ).json()
    assert _check_by_code(rec_drift, "lonn")["status"] == "avvik"

    # Opt-in Skatteetaten Krav og betalinger: mock overdue claim -> skatt check flags avvik!
    async def fake_krav_overdue(
        _db: Any,
        *,
        company: Any,
        today: date | None = None,
        fra_dato: date | None = None,
        til_dato: date | None = None,
    ) -> KravOversikt:
        del company
        end = til_dato or today or date(YEAR, 3, 31)
        start = fra_dato or date(YEAR, 1, 1)
        return KravOversikt(
            tilgjengelig=True,
            status="ok",
            status_melding=None,
            pilot_merknad=PILOT_MERKNAD,
            systembruker_godkjent=True,
            fra_dato=start,
            til_dato=end,
            hentet_tidspunkt=None,
            sum_utestaaende=Decimal("12000.00"),
            sum_forfalt=Decimal("12000.00"),
            sum_renter=Decimal("0.00"),
            sum_tilgode=Decimal("0.00"),
            sum_innbetalinger=Decimal("0.00"),
            sum_utbetalinger=Decimal("0.00"),
            netto_saldo=Decimal("12000.00"),
            krav=(
                KravItem(
                    krav_id="K-1",
                    kravtype="Forskuddsskatt",
                    beskrivelse="Forskuddsskatt 1. termin",
                    periode=f"{YEAR}",
                    opprinnelig_belop=Decimal("12000.00"),
                    gjenstaaende_belop=Decimal("12000.00"),
                    renter_belop=Decimal("0.00"),
                    gebyr_belop=Decimal("0.00"),
                    forfallsdato=date(YEAR, 2, 15),
                    kid="123456789",
                    kontonummer="76940524802",
                    status="forfalt",
                ),
            ),
            betalinger=(),
            tilgode=(),
        )

    monkeypatch.setattr(krav_domain, "fetch_for_company", fake_krav_overdue)
    rec_skatt = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": f"{YEAR}-03-31", "fra_skatteetaten": "true"},
    ).json()
    assert rec_skatt["skatteetaten"] is not None
    assert rec_skatt["skatteetaten"]["tilgjengelig"] is True
    assert rec_skatt["skatteetaten"]["sum_forfalt"] == "12000.00"
    assert _check_by_code(rec_skatt, "skatt")["status"] == "avvik"


def test_revisor_and_viewer_permissions_on_avstemming_and_registerkontroll(
    client: TestClient,
) -> None:
    company = _create_company(client)
    cid = int(company["id"])
    party = _create_party(client, cid, name="Testpart AS", orgnr="923609016")

    for role, email in (("revisor", "revisor@example.no"), ("viewer", "leser@example.no")):
        # Sign back in as owner before inviting second role.
        if role == "viewer":
            write(client, "POST", "/api/v1/auth/logout")
            login = write(
                client,
                "POST",
                "/api/v1/auth/login",
                json={"email": "kari@example.no", "password": "korrekt-hest-batteri-stift"},
            )
            assert login.status_code == 200, login.text

        join_company(client, cid, email=email, role=role, full_name=f"Bruker {role}")

        # Allowed read/preview/ZIP/registerkontroll operations:
        assert (
            client.get(f"/api/v1/companies/{cid}/avstemming", params={"aar": YEAR}).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip", params={"aar": YEAR}
            ).status_code
            == 200
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/avstemming/skatteoppgjor/forhandsvis",
                json={
                    "income_year": YEAR - 1,
                    "settlement_date": f"{YEAR}-10-15",
                    "assessed_tax": "10000.00",
                },
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/companies/{cid}/parter/registerkontroll",
                params={"party_pk": party["id"]},
            ).status_code
            == 200
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/parter/registerkontroll",
                json={"party_ids": [party["id"]]},
            ).status_code
            == 200
        )

        # Forbidden write operations -> 403 permission_denied:
        forbid_fs = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avstemming/forskuddsskatt",
            json={
                "income_year": YEAR,
                "payment_date": f"{YEAR}-02-15",
                "amount": "10000.00",
            },
        )
        assert forbid_fs.status_code == 403
        assert forbid_fs.json()["code"] == "permission_denied"

        forbid_so = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
            json={
                "income_year": YEAR - 1,
                "settlement_date": f"{YEAR}-10-15",
                "assessed_tax": "10000.00",
            },
        )
        assert forbid_so.status_code == 403
        assert forbid_so.json()["code"] == "permission_denied"


def _camt_single_credit(
    account: str, opening: str, credit: str, closing: str, stmt_id: str
) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        f"<GrpHdr><MsgId>{stmt_id}</MsgId><CreDtTm>{YEAR}-04-01T06:00:00+02:00</CreDtTm></GrpHdr>"
        f"<Stmt><Id>{stmt_id}</Id><CreDtTm>{YEAR}-04-01T06:00:00+02:00</CreDtTm>"
        f"<FrToDt><FrDtTm>{YEAR}-03-01T00:00:00+01:00</FrDtTm>"
        f"<ToDtTm>{YEAR}-03-31T23:59:59+02:00</ToDtTm></FrToDt>"
        f"<Acct><Id><Othr><Id>{account}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        f"<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="NOK">{opening}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{YEAR}-03-01</Dt></Dt></Bal>"
        f"<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="NOK">{closing}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{YEAR}-03-31</Dt></Dt></Bal>"
        f'<Ntry><NtryRef>1</NtryRef><Amt Ccy="NOK">{credit}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Sts>BOOK</Sts><BookgDt><Dt>{YEAR}-03-10</Dt></BookgDt>"
        f"<ValDt><Dt>{YEAR}-03-10</Dt></ValDt><AcctSvcrRef>SPARE-1921-001</AcctSvcrRef>"
        "<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RCDT</Cd>"
        "<SubFmlyCd>DMCT</SubFmlyCd></Fmly></Domn></BkTxCd>"
        "<NtryDtls><TxDtls><RmtInf><Ustrd>Rente 1921</Ustrd></RmtInf></TxDtls></NtryDtls>"
        "</Ntry></Stmt></BkToCstmrStmt></Document>"
    ).encode()


def test_reconciliation_bank_multi_account_1920_and_1921_balanced_and_discrepancies(
    client: TestClient,
) -> None:
    """Reconciliation totals 1920 + 1921 cleanly and catches per-account/offsetting diffs."""
    cid = int(_create_company(client, vat_registered=False)["id"])
    second_acct = "98765432103"

    ba_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": second_acct, "label": "Sparekonto"},
    )
    assert ba_resp.status_code == 201, ba_resp.text
    second_ba_id = next(
        row["id"] for row in ba_resp.json()["bank_accounts"] if row["account"] == second_acct
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/kontoplan",
            params={"aar": YEAR},
            json={"number": "1921", "description": "Sparekonto bank"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/betalinger/bankkonto/{second_ba_id}/hovedbokskonto",
            json={"ledger_account_number": "1921"},
        ).status_code
        == 200
    )

    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "year": YEAR,
            "lines": [
                {"account_number": "1920", "debit": "10000.00", "credit": "0.00"},
                {"account_number": "1921", "debit": "5000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "15000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text

    camt_1921 = _camt_single_credit(second_acct, "5000.00", "1000.00", "6000.00", "2026-03-1921")
    for fname, payload in (("mars-1920.xml", CAMT_MARCH), ("mars-1921.xml", camt_1921)):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/kontoutskrifter",
            files={"file": (fname, payload, "application/xml")},
        )
        assert resp.status_code == 201, resp.text

    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": "uavstemt"}).json()
    assert len(lines) == 4
    for line in lines:
        type_code = "salg_hoy_sats" if line["direction"] == "inn" else "kontorrekvisita"
        post = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/bilag",
            json={"type_code": type_code, "description": line["remittance"] or "Bankpost"},
        )
        assert post.status_code == 201, post.text

    def _bank_check() -> dict[str, Any]:
        rec = client.get(
            f"/api/v1/companies/{cid}/avstemming",
            params={"aar": YEAR, "dato": f"{YEAR}-03-31"},
        ).json()
        return _check_by_code(rec, "bank")

    bank_ok = _bank_check()
    assert bank_ok["status"] == "avstemt", bank_ok
    assert bank_ok["accounts"] == ["1920", "1921"]
    assert (bank_ok["gl_balance"], bank_ok["reference_balance"], bank_ok["difference"]) == (
        "27201.00",
        "27201.00",
        "0.00",
    )

    # +500.00 discrepancy on 1921 alone -> avvik flagging 1921.
    _post_manual(
        client,
        cid,
        entry_date=f"{YEAR}-03-30",
        description="Ekstra føring på 1921",
        reason="Test av avvik på 1921",
        lines=[
            {"account_number": "1921", "debit": "500.00", "credit": "0.00"},
            {"account_number": "2000", "debit": "0.00", "credit": "500.00"},
        ],
    )
    bank_1921 = _bank_check()
    assert bank_1921["status"] == "avvik"
    assert bank_1921["difference"] == "500.00"
    assert any("1921" in issue for issue in bank_1921["issues"])

    # Offsetting -500.00 on 1920 -> net total diff is 0.00, yet per-account diff flags both!
    _post_manual(
        client,
        cid,
        entry_date=f"{YEAR}-03-30",
        description="Motregnende feilføring på 1920",
        reason="Test av motregnende avvik",
        lines=[
            {"account_number": "2000", "debit": "500.00", "credit": "0.00"},
            {"account_number": "1920", "debit": "0.00", "credit": "500.00"},
        ],
    )
    bank_offset = _bank_check()
    assert bank_offset["status"] == "avvik", bank_offset
    assert bank_offset["difference"] == "0.00"
    assert any("1920" in issue for issue in bank_offset["issues"])
    assert any("1921" in issue for issue in bank_offset["issues"])
