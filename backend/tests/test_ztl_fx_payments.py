"""ZTL cross-border / FX payment and preflight validation tests."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from myntos.integrations import ztl_service
from tests.conftest import agent_header, register, write
from tests.test_ztl_partner_apis import (
    PartnerFakeZtlServer,
)
from tests.test_ztl_partner_apis import (
    partner_ztl as partner_ztl,
)
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    ORGNR_A,
    ORGNR_B,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
)
from tests.test_ztl_psd2 import (
    fake_ztl as fake_ztl,
)

OSLO = ZoneInfo("Europe/Oslo")


def test_fx_binding_terms_quote_expiry_refresh_fwd_cancel_and_weekend_rules(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Test #34: Weekend closure (Saturday 14:00 Oslo) blocks international FX with 422.
    sat_oslo = datetime(2026, 6, 13, 14, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: sat_oslo)
    weekend = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Berlin GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "creditor_street": "Friedrichstrasse 12",
                    "creditor_post_code": "10117",
                    "creditor_city": "Berlin",
                    "currency": "EUR",
                    "amount": "1000.00",
                    "due_date": "2026-06-15",
                    "message": "INV-900",
                }
            ],
        },
        headers=hdr,
    )
    assert weekend.status_code == 422
    assert "helg" in weekend.json()["detail"].lower()

    # Test #33 + #35 + #31: Fri 17:00 Oslo -> Friday notice + balance warning + mixed basket!
    fri_evening = datetime(2026, 6, 12, 17, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: fri_evening)
    fake_ztl.available_balance = "5000.00"
    fake_ztl.quote_ttl_seconds = -10  # already expired to test #30!

    mixed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "SPOT GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "creditor_street": "Friedrichstrasse 12",
                    "creditor_post_code": "10117",
                    "creditor_city": "Berlin",
                    "currency": "EUR",
                    "amount": "1000.00",
                    "due_date": "2026-06-12",
                    "message": "SPOT",
                },
                {
                    "creditor_name": "FWD GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "creditor_street": "Kurfuerstendamm 45",
                    "creditor_post_code": "10719",
                    "creditor_city": "Berlin",
                    "currency": "EUR",
                    "amount": "500.00",
                    "due_date": "2026-06-25",
                    "message": "FWD",
                },
                {
                    "creditor_name": "Norsk Lev AS",
                    "creditor_account": CREDITOR_NO,
                    "creditor_country": "NO",
                    "currency": "NOK",
                    "amount": "200.00",
                    "due_date": "2026-06-15",
                    "message": "DOM",
                },
            ],
        },
        headers=hdr,
    )
    assert mixed.status_code == 201, mixed.text
    mb = mixed.json()
    assert mb["succeeded_count"] == 3
    assert any("fredag" in w.lower() for w in mb["warnings"])
    assert any("disponibel saldo" in w.lower() for w in mb["warnings"])
    spot_row = next(i for i in mb["instructions"] if i["creditor_name"] == "SPOT GmbH")
    fwd_row = next(i for i in mb["instructions"] if i["creditor_name"] == "FWD GmbH")
    assert spot_row["is_forward"] is False
    assert fwd_row["is_forward"] is True

    # Test #30: Expired quote rejected with 409 -> refresh quote -> test #29 terms -> approve!
    expired = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [spot_row["id"]],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": True,
        },
        headers=hdr,
    )
    assert expired.status_code == 409

    fake_ztl.quote_ttl_seconds = 180
    refreshed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{spot_row['id']}/oppdater-kurs",
        json={
            "creditor_street": "Friedrichstrasse 12",
            "creditor_post_code": "10117",
            "creditor_city": "Berlin",
        },
        headers=hdr,
    )
    assert refreshed.status_code == 201, refreshed.text
    new_spot_id = refreshed.json()["id"]
    assert new_spot_id != spot_row["id"]

    # Test #29: Binding FX terms required before approval (422 if fx_terms_accepted=False).
    no_terms = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [new_spot_id],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": False,
        },
        headers=hdr,
    )
    assert no_terms.status_code == 422

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [new_spot_id],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": True,
        },
        headers=hdr,
    )
    assert approved.status_code == 200, approved.text

    # Test #32: Cancelling an initiated FWD requires confirm_fx_cancellation_fee=True (409 guard).
    fake_ztl.payment_statuses[fwd_row["external_payment_id"]] = {
        "status": "Scheduled",
        "statusReason": None,
    }
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}/oppdater",
        headers=hdr,
    )
    fwd_no_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}/avbryt",
        json={
            "callback_url": "https://myntos.no/betalinger/",
            "confirm_fx_cancellation_fee": False,
        },
        headers=hdr,
    )
    assert fwd_no_fee.status_code == 409

    fwd_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}/avbryt",
        json={
            "callback_url": "https://myntos.no/betalinger/",
            "confirm_fx_cancellation_fee": True,
        },
        headers=hdr,
    )
    assert fwd_ok.status_code == 200
    assert fwd_ok.json()["instruction"]["status"] == "Cancelled"


def test_fx_preflight_validation_route(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = register(client, "fxval@example.no")
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="ValutaVal A AS", session=session)
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="ValutaVal B AS", session=session)
    _, acct_id = _setup_ready_account(client, partner_ztl, company_id=comp_a["id"])

    wed_morning = datetime(2026, 6, 10, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_morning)

    payload = {
        "connected_account_id": acct_id,
        "item": {
            "creditor_name": "Example GmbH",
            "creditor_account": "DE89370400440532013000",
            "creditor_bic": "COBADEFFXXX",
            "creditor_country": "DE",
            "creditor_street": "Friedrichstrasse 12",
            "creditor_post_code": "10117",
            "creditor_city": "Berlin",
            "amount": "250.00",
            "currency": "EUR",
            "due_date": "2026-06-15",
            "message": "Invoice 2026-9",
        },
    }

    # Agent key holds for human approval on /godkjenning/ (key_send + psd2=True).
    headers = agent_header(
        client, comp_a["id"], scopes=["read", "write", "post"], psd2_read_allowed=True
    )
    held_res = client.post(
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
        headers=headers,
    )
    assert held_res.status_code == 202, held_res.text
    assert held_res.json()["code"] == "approval_pending"

    ok_res = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["valid"] is True
    assert ok_res.json()["errors"] == []

    partner_ztl.fx_validate_status = 422
    partner_ztl.fx_validate_body = [{"code": "IbanBicMismatch", "reason": "Mismatch"}]
    bad_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert bad_nb.status_code == 200
    assert bad_nb.json()["valid"] is False
    assert any("IBAN" in e and "BIC/SWIFT" in e for e in bad_nb.json()["errors"])

    bad_en = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
        headers={"Accept-Language": "en"},
    )
    assert bad_en.status_code == 200
    assert bad_en.json()["valid"] is False
    assert any(
        "IBAN" in e and "BIC/SWIFT" in e and "does not match" in e for e in bad_en.json()["errors"]
    )

    sat_oslo = datetime(2026, 6, 13, 14, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: sat_oslo)
    calls_before = len(partner_ztl.recorded_requests)
    wk_res = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert wk_res.status_code == 200
    assert wk_res.json()["valid"] is False
    assert wk_res.json()["errors"]
    assert len(partner_ztl.recorded_requests) == calls_before

    foreign_res = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/valuta/valider",
        json=payload,
    )
    assert foreign_res.status_code == 404
