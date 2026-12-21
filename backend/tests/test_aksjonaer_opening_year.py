"""Regression tests for ShareClass.opening_year interactions with historical events.

Covers the production bug where a share class carrying ``opening_year`` (for example
``2025`` from automatic Brønnøysund setup in 2026, or left behind after a ``PATCH``
with ``"opening_year": null`` without ``clear_opening_year: true``) silently hid
earlier events such as a 2021 ``stiftelse`` after ``POST /aksjonaer/hendelser``
returned HTTP 201.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.aksjonaer import compute
from myntos.aksjonaer.models import ShareClass
from myntos.integrations import brreg
from tests.conftest import agent_header, register, write

ORGNR = "910000004"
HOLDER_ORGNR_1 = "910000012"
HOLDER_ORGNR_2 = "910000020"
TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"


def _as_company(client: TestClient, *, name: str = "Stiftet 2021 AS") -> dict[str, Any]:
    session = register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": name,
            "first_financial_year": 2021,
            "vat_registered": False,
            "organisation_form": "AS",
            "email": "post@stiftet2021.example",
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _stub_brreg(
    monkeypatch: pytest.MonkeyPatch,
    *,
    established_on: str,
    capital_amount: str = "30000.00",
    capital_shares: int = 3000,
) -> None:
    async def fake_lookup(target: str) -> brreg.RegisteredUnit:
        return brreg.RegisteredUnit(
            orgnr=target,
            name="Stiftet 2021 AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Storgata 1",
            postal_code="0155",
            city="OSLO",
            registered_in_vat_register=False,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
            established_on=established_on,
            capital=brreg.Capital(amount=capital_amount, currency="NOK", shares=capital_shares),
        )

    async def fake_roles(target: str, *, parent_orgnr: str | None = None) -> list[brreg.Role]:
        return []

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", fake_roles)


def _create_three_founders(client: TestClient, cid: int) -> tuple[int, int, int]:
    h1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={"kind": "person", "name": "Stifter En", "national_id": TENOR_FNR_1},
    )
    assert h1.status_code == 201, h1.text
    h2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={"kind": "person", "name": "Stifter To", "national_id": TENOR_FNR_2},
    )
    assert h2.status_code == 201, h2.text
    h3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
        json={"kind": "selskap", "name": "Holding Tre AS", "orgnr": HOLDER_ORGNR_1},
    )
    assert h3.status_code == 201, h3.text
    return int(h1.json()["id"]), int(h2.json()["id"]), int(h3.json()["id"])


def test_2021_stiftelse_is_visible_after_2026_brreg_setup_and_approval_replay(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exact reproduction of bug #35: 2026 Brreg setup + approved 2021 stiftelse."""
    company = _as_company(client)
    cid = company["id"]
    _stub_brreg(
        monkeypatch, established_on="2021-05-10", capital_amount="30000.00", capital_shares=3000
    )

    # Opening /aksjonaer/ in 2026 auto-creates class 01 with opening_year=2025.
    reg_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2026, "opprett_aksjeklasse": True},
    )
    assert reg_res.status_code == 200, reg_res.text
    sc = reg_res.json()["share_class"]
    assert sc["opening_year"] == 2025
    assert sc["opening_shares"] == 3000
    sc_id = int(sc["id"])

    # Before recording the 2021 stiftelse, viewing 2021 must NOT fabricate 2025's 3000 shares.
    before_2021 = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2021}).json()
    assert before_2021["classes"][0]["opening"]["shares"] == 0
    assert before_2021["classes"][0]["closing"]["shares"] == 0
    assert before_2021["events"] == []

    h1_id, h2_id, h3_id = _create_three_founders(client, cid)

    # An agent key with approval on write submits the 2021 stiftelse with 3 mottakere.
    key_hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
    held = client.post(
        f"/api/v1/companies/{cid}/aksjonaer/hendelser",
        headers=key_hdr,
        json={
            "share_class_id": sc_id,
            "event_type": "stiftelse",
            "subtype": "N",
            "event_date": "2021-05-10",
            "total_shares": 3000,
            "par_value_after": "10.00",
            "total_amount": "30000.00",
            "lines": [
                {"shareholder_id": h1_id, "role": "mottaker", "shares": 1000, "amount": "10000.00"},
                {"shareholder_id": h2_id, "role": "mottaker", "shares": 1000, "amount": "10000.00"},
                {"shareholder_id": h3_id, "role": "mottaker", "shares": 1000, "amount": "10000.00"},
            ],
        },
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 201

    # GET /aksjonaer?aar=2021 must immediately show the stiftelse event and all 3000 shares.
    year_2021 = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2021}).json()
    assert not year_2021["blocked"]
    assert len(year_2021["events"]) == 1
    assert year_2021["events"][0]["event_type"] == "stiftelse"
    assert year_2021["events"][0]["subtype"] == "N"
    assert len(year_2021["events"][0]["lines"]) == 3
    c2021 = year_2021["classes"][0]
    assert c2021["opening"]["shares"] == 0
    assert c2021["closing"]["shares"] == 3000
    assert c2021["closing"]["share_capital"] == "30000.00"
    assert {h["shareholder_id"]: h["closing_shares"] for h in c2021["shareholders"]} == {
        h1_id: 1000,
        h2_id: 1000,
        h3_id: 1000,
    }

    # Carry-forward through 2022..2026 must preserve all three founders seamlessly.
    for follow_year in (2022, 2025, 2026):
        ov = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": follow_year}).json()
        assert not ov["blocked"], f"year {follow_year} blocked: {ov['classes'][0]['findings']}"
        cls_y = ov["classes"][0]
        assert cls_y["opening"]["shares"] == 3000
        assert cls_y["closing"]["shares"] == 3000
        assert {h["shareholder_id"]: h["closing_shares"] for h in cls_y["shareholders"]} == {
            h1_id: 1000,
            h2_id: 1000,
            h3_id: 1000,
        }


def test_patch_share_class_with_null_opening_year_and_isin_clears_them(client: TestClient) -> None:
    """Explicit null on PATCH clears opening_year/isin without needing clear_* flags."""
    company = _as_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "isin": "NO0010000001",
            "opening_year": 2025,
            "opening_shares": 3000,
            "opening_par_value": "10.00",
            "opening_share_capital": "30000.00",
            "opening_paid_in_capital": "30000.00",
        },
    )
    assert created.status_code == 201, created.text
    sc_id = int(created.json()["id"])

    # Omitting opening_year and isin leaves both intact.
    rename = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser/{sc_id}",
        json={"name": "Ordinære A-aksjer"},
    )
    assert rename.status_code == 200, rename.text
    assert rename.json()["opening_year"] == 2025
    assert rename.json()["isin"] == "NO0010000001"

    # Passing explicit null clears both without requiring clear_opening_year/clear_isin.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser/{sc_id}",
        json={
            "opening_year": None,
            "isin": None,
            "opening_shares": 0,
            "opening_par_value": "0",
            "opening_share_capital": "0.00",
            "opening_paid_in_capital": "0.00",
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["opening_year"] is None
    assert cleared.json()["isin"] is None
    assert cleared.json()["opening_shares"] == 0


def test_stale_empty_opening_year_never_hides_earlier_stiftelse(client: TestClient) -> None:
    """A share class with opening_year=2021 (or 2025) and zero balances still shows 2021 events."""
    company = _as_company(client)
    cid = company["id"]

    sc_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "opening_year": 2021,
            "opening_shares": 0,
            "opening_par_value": "0",
            "opening_share_capital": "0.00",
            "opening_paid_in_capital": "0.00",
        },
    )
    assert sc_res.status_code == 201, sc_res.text
    sc_id = int(sc_res.json()["id"])
    h1_id, h2_id, h3_id = _create_three_founders(client, cid)

    ev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hendelser",
        json={
            "share_class_id": sc_id,
            "event_type": "stiftelse",
            "subtype": "N",
            "event_date": "2021-03-01",
            "total_shares": 300,
            "par_value_after": "100",
            "total_amount": "30000.00",
            "lines": [
                {"shareholder_id": h1_id, "role": "mottaker", "shares": 100, "amount": "10000.00"},
                {"shareholder_id": h2_id, "role": "mottaker", "shares": 100, "amount": "10000.00"},
                {"shareholder_id": h3_id, "role": "mottaker", "shares": 100, "amount": "10000.00"},
            ],
        },
    )
    assert ev_res.status_code == 201, ev_res.text

    ov_2021 = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2021}).json()
    assert not ov_2021["blocked"]
    assert len(ov_2021["events"]) == 1
    assert ov_2021["classes"][0]["opening_year"] is None
    assert ov_2021["classes"][0]["closing"]["shares"] == 300

    ov_2026 = client.get(f"/api/v1/companies/{cid}/aksjonaer", params={"aar": 2026}).json()
    assert not ov_2026["blocked"]
    assert ov_2026["classes"][0]["opening"]["shares"] == 300
    assert ov_2026["classes"][0]["closing"]["shares"] == 300


def test_hent_fra_register_before_founding_year_does_not_set_opening_balance(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fetching Brreg for a year prior to established_on must leave opening balances at 0."""
    company = _as_company(client)
    cid = company["id"]
    _stub_brreg(
        monkeypatch, established_on="2024-06-01", capital_amount="30000.00", capital_shares=300
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2023, "opprett_aksjeklasse": True},
    )
    assert res.status_code == 200, res.text
    sc = res.json()["share_class"]
    assert sc["opening_year"] is None
    assert sc["opening_shares"] == 0
    assert sc["opening_share_capital"] == "0.00"


def test_compute_year_prevents_double_counting_when_prefill_holdings_exist() -> None:
    """When 2025 opening_holdings exist alongside a 2021 stiftelse, 2026 does not double-count."""
    comp = SimpleNamespace(
        id=1, name="Prefill Og Historikk AS", orgnr=ORGNR, organisation_form="AS", email="a@b.no"
    )
    h1 = SimpleNamespace(
        id=1,
        kind="person",
        name="Eier En",
        national_id=TENOR_FNR_1,
        orgnr=None,
        foreign_id=None,
        country_code="NO",
        is_own_shares=False,
    )
    stiftelse_2021 = SimpleNamespace(
        id=10,
        event_type="stiftelse",
        subtype="N",
        event_date=date(2021, 4, 1),
        total_shares=1000,
        par_value_after=Decimal("30"),
        total_amount=Decimal("30000.00"),
        premium_amount=Decimal("0.00"),
        amount_per_share=None,
        details=None,
        lines=[
            SimpleNamespace(
                id=100,
                shareholder_id=1,
                role="mottaker",
                shares=1000,
                amount=Decimal("30000.00"),
                paid_in_premium=None,
                withholding_tax=None,
                withholding_tax_rate=None,
                withholding_tax_country=None,
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    sc: Any = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=1000,
        opening_par_value=Decimal("30"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1000)],
        events=[stiftelse_2021],
    )

    # 2021 replays from zero and displays the stiftelse event cleanly.
    y2021 = compute.compute_year(
        company=comp,  # type: ignore[arg-type]
        year=2021,
        share_classes=[sc],
        shareholders=[h1],  # type: ignore[list-item]
    )
    assert not y2021.blocked
    assert len(y2021.classes[0].year_events) == 1
    assert y2021.classes[0].opening.shares == 0
    assert y2021.classes[0].closing.shares == 1000

    # 2026 uses the 31.12.2025 snapshot and does NOT double-count 2021's stiftelse.
    y2026 = compute.compute_year(
        company=comp,  # type: ignore[arg-type]
        year=2026,
        share_classes=[sc],
        shareholders=[h1],  # type: ignore[list-item]
    )
    assert not y2026.blocked
    assert y2026.classes[0].opening.shares == 1000
    assert y2026.classes[0].closing.shares == 1000
    assert y2026.classes[0].year_events == ()


def test_compute_year_existing_stale_db_row_and_same_year_events() -> None:
    """Pre-existing DB rows with stale opening_year=2025 + 0 balances, and year==opening_year."""
    comp = SimpleNamespace(
        id=1, name="Stale Rad AS", orgnr=ORGNR, organisation_form="AS", email="a@b.no"
    )
    h1 = SimpleNamespace(
        id=1,
        kind="person",
        name="Eier En",
        national_id=TENOR_FNR_1,
        orgnr=None,
        foreign_id=None,
        country_code="NO",
        is_own_shares=False,
    )
    ev_line = SimpleNamespace(
        id=101,
        shareholder_id=1,
        role="mottaker",
        shares=1000,
        amount=Decimal("30000.00"),
        paid_in_premium=None,
        withholding_tax=None,
        withholding_tax_rate=None,
        withholding_tax_country=None,
        counterparty_national_id=None,
        counterparty_orgnr=None,
    )
    stiftelse_2021 = SimpleNamespace(
        id=11,
        event_type="stiftelse",
        subtype="N",
        event_date=date(2021, 2, 15),
        total_shares=1000,
        par_value_after=Decimal("30"),
        total_amount=Decimal("30000.00"),
        premium_amount=Decimal("0.00"),
        amount_per_share=None,
        details=None,
        lines=[ev_line],
    )
    stale_sc: Any = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=0,
        opening_par_value=Decimal("0"),
        opening_share_capital=Decimal("0.00"),
        opening_paid_in_capital=Decimal("0.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[],
        events=[stiftelse_2021],
    )
    assert not compute.has_opening_balance(stale_sc)
    y2021 = compute.compute_year(
        company=comp,  # type: ignore[arg-type]
        year=2021,
        share_classes=[stale_sc],
        shareholders=[h1],  # type: ignore[list-item]
    )
    assert len(y2021.classes[0].year_events) == 1
    assert y2021.classes[0].closing.shares == 1000

    # year == opening_year with a dividend (no stiftelse or prior events) shows it.
    div_2025 = SimpleNamespace(
        id=12,
        event_type="utbytte",
        subtype="Y",
        event_date=date(2025, 6, 1),
        total_shares=None,
        par_value_after=None,
        total_amount=Decimal("10000.00"),
        premium_amount=None,
        amount_per_share=Decimal("10"),
        details=None,
        lines=[
            SimpleNamespace(
                id=102,
                shareholder_id=1,
                role="mottaker",
                shares=1000,
                amount=Decimal("10000.00"),
                paid_in_premium=None,
                withholding_tax=None,
                withholding_tax_rate=None,
                withholding_tax_country=None,
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    same_year_sc: ShareClass | Any = SimpleNamespace(
        id=2,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=1000,
        opening_par_value=Decimal("30"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1000)],
        events=[div_2025],
    )
    y2025 = compute.compute_year(
        company=comp,  # type: ignore[arg-type]
        year=2025,
        share_classes=[same_year_sc],
        shareholders=[h1],  # type: ignore[list-item]
    )
    assert not y2025.blocked
    assert len(y2025.classes[0].year_events) == 1
    assert y2025.classes[0].shareholders[0].dividends_total == Decimal("10000.00")
