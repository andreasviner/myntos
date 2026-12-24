"""Regression tests for invoicing, recurring schedules, Peppol resilience, and quote portal.

Covers:
- Redating an invoice preserves time-entry and project-outlay links on the replacement invoice.
- Reversing a prepaid incoming EHF supplier bill reverses automatic/FIFO prepayment offsets.
- Peppol uncertain sends (RemoteProtocolError, ReadError, WriteError, timeouts, 502/503/504),
  DB connection release before Ademico upload, sweep/refresh skipping uncertain rows, manual
  settlement via POST .../peppol/sendinger/{transmission_id}/avklar, and queue error isolation.
- Recurring invoice anchor_day (31st -> 28th/29th -> 31st) and skipped overdue period reporting
  plus catch_up_missed one-step catch-up.
- Reverse-charge sales invoice auto-seeding VAT code 51 with TaxRate.valid_from.
- Partial credit note per-VAT-code net and VAT validation.
- Reversing a customer payment after one or more invoice date changes (endre-dato).
- Europe/Oslo calendar date usage around New Year midnight in invoice numbering.
- Public quote acceptance strictly requiring a matching expected_fingerprint.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import clock as clock_mod
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.ledger.models import Company, TaxCode, TaxRate
from myntos.domain.peppol.models import PeppolRegistration, PeppolTransmission
from myntos.integrations import ademico, peppol_smp, peppol_sync
from tests.conftest import insert_incoming_ehf, write
from tests.test_faktura_api import CUSTOMER_ORGNR, create_draft, issue, signed_in_company
from tests.test_peppol import (
    AdemicoStandIn,
    issued_invoice,
    send,
    stand_in,
)

__all__ = ["stand_in"]

THIS_YEAR = clock_mod.oslo_today().year
TODAY = clock_mod.oslo_today()

_SAMPLE_PREPAID_EHF = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"'
    b' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
    b' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
    b"<cbc:ID>EHF-PREPAID-1</cbc:ID>"
    b"<cbc:IssueDate>__ISSUE_DATE__</cbc:IssueDate>"
    b"<cbc:DueDate>__DUE_DATE__</cbc:DueDate>"
    b"<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
    b"<cac:AccountingSupplierParty><cac:Party>"
    b'<cbc:EndpointID schemeID="0192">915933149</cbc:EndpointID>'
    b"<cac:PartyLegalEntity>"
    b"<cbc:RegistrationName>Forskudd Leverandor AS</cbc:RegistrationName>"
    b'<cbc:CompanyID schemeID="0192">915933149</cbc:CompanyID>'
    b"</cac:PartyLegalEntity>"
    b"</cac:Party></cac:AccountingSupplierParty>"
    b'<cac:TaxTotal><cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    b"<cac:TaxSubtotal>"
    b'<cbc:TaxableAmount currencyID="NOK">1000.00</cbc:TaxableAmount>'
    b'<cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    b"<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
    b"</cac:TaxSubtotal></cac:TaxTotal>"
    b"<cac:LegalMonetaryTotal>"
    b'<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    b'<cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>'
    b'<cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>'
    b'<cbc:PrepaidAmount currencyID="NOK">500.00</cbc:PrepaidAmount>'
    b'<cbc:PayableAmount currencyID="NOK">750.00</cbc:PayableAmount>'
    b"</cac:LegalMonetaryTotal>"
    b"<cac:InvoiceLine><cbc:ID>1</cbc:ID>"
    b'<cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>'
    b'<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    b"<cac:Item><cbc:Name>Kontorutstyr</cbc:Name>"
    b"<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>"
    b'<cac:Price><cbc:PriceAmount currencyID="NOK">1000.00</cbc:PriceAmount></cac:Price>'
    b"</cac:InvoiceLine></Invoice>"
)


def _trial_balance(client: TestClient, cid: int, year: int) -> dict[str, Decimal]:
    resp = client.get(f"/api/v1/companies/{cid}/regnskap/saldobalanse", params={"aar": year})
    assert resp.status_code == 200, resp.text
    return {row["account_number"]: Decimal(row["closing_balance"]) for row in resp.json()["rows"]}


def _create_party(
    client: TestClient,
    cid: int,
    *,
    name: str,
    party_type: str = "kunde",
    orgnr: str | None = "915933149",
    is_business: bool = True,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "party_type": party_type,
        "name": name,
        "address_line": "Storgata 1",
        "postal_code": "0150",
        "city": "Oslo",
        "is_business": is_business,
    }
    if orgnr is not None:
        body["orgnr"] = orgnr
    res = write(client, "POST", f"/api/v1/companies/{cid}/parties", json=body)
    assert res.status_code == 201, res.text
    data: dict[str, Any] = res.json()
    return data


# --- #4: Redating an invoice transfers billed hours to replacement ----------------------


def test_redating_invoice_moves_time_entries_to_replacement_and_blocks_double_billing(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    customer = _create_party(client, cid, name="Timekunde AS", orgnr=None, is_business=False)

    project = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "name": "Rådgivning",
            "party_id": customer["id"],
            "default_hourly_rate": "1200.00",
        },
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    entry_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": project_id,
            "worked_on": date(THIS_YEAR, 1, 10).isoformat(),
            "hours": "5.00",
            "activity": "Arkitektur",
            "billable": True,
        },
    )
    assert entry_res.status_code == 201, entry_res.text
    entry_id = entry_res.json()["id"]

    draft_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/fakturer",
        json={"group_by": "aktivitet"},
    )
    assert draft_res.status_code == 201, draft_res.text
    draft_id = draft_res.json()["document_id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_id}",
        json={"delivery_date": date(THIS_YEAR, 1, 10).isoformat(), "delivery_place": "Oslo"},
    )
    assert patched.status_code == 200, patched.text
    orig_resp = issue(client, cid, draft_id)
    assert orig_resp.status_code == 201, orig_resp.text
    orig = orig_resp.json()

    target_date = date(THIS_YEAR, 1, 20)
    if target_date.isoformat() == orig["issue_date"]:
        target_date = date(THIS_YEAR, 1, 15)

    redated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{orig['id']}/endre-dato",
        json={"issue_date": target_date.isoformat()},
    )
    assert redated.status_code == 201, redated.text
    repl_id = redated.json()["replacement"]["id"]

    # The billed time entry is now attached to the replacement invoice, never unbilled.
    entries = client.get(f"/api/v1/companies/{cid}/timer/registreringer").json()
    entry = next(row for row in entries if row["id"] == entry_id)
    assert entry["invoiced_document_id"] == repl_id

    # Editing the billed entry is refused, and re-billing the project finds zero unbilled hours.
    edit_attempt = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{entry_id}",
        json={"hours": "6.00"},
    )
    assert edit_attempt.status_code == 409
    assert edit_attempt.json()["code"] == "entry_already_invoiced"

    rebill_attempt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/fakturer",
        json={"group_by": "aktivitet"},
    )
    assert rebill_attempt.status_code == 409
    assert rebill_attempt.json()["code"] == "nothing_to_invoice"

    # Crediting the replacement invoice in full DOES release the time entry for re-billing.
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{repl_id}/kreditnota",
        json={"note": "Avtalt annullering"},
    )
    assert cn.status_code == 201, cn.text
    entries_after = client.get(f"/api/v1/companies/{cid}/timer/registreringer").json()
    entry_after = next(row for row in entries_after if row["id"] == entry_id)
    assert entry_after["invoiced_document_id"] is None


# --- #8: Prepaid incoming EHF booked onto 2400 can be reversed cleanly ------------------


def test_prepaid_incoming_ehf_supplier_invoice_reverses_with_direct_and_fifo_prepayment(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv_dt = TODAY
    due_dt = inv_dt + timedelta(days=14)
    raw_xml = _SAMPLE_PREPAID_EHF.replace(b"__ISSUE_DATE__", inv_dt.isoformat().encode()).replace(
        b"__DUE_DATE__", due_dt.isoformat().encode()
    )

    # Scenario A: direct automatic 1480/2400 prepaid offset (no pre-existing SupplierPrepayment).
    doc_id = insert_incoming_ehf(client, cid, raw_xml=raw_xml)
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert booked.status_code == 201, booked.text
    ap_id = booked.json()["supplier_invoice_id"]
    assert ap_id is not None

    reversed_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_id}/reversering",
    )
    assert reversed_res.status_code == 201, reversed_res.text
    assert reversed_res.json()["payment_state"] == "reversert"
    assert Decimal(reversed_res.json()["paid_amount"]) == Decimal("0.00")
    assert Decimal(reversed_res.json()["outstanding"]) == Decimal("0.00")

    tb_a = _trial_balance(client, cid, THIS_YEAR)
    assert tb_a.get("6800", Decimal("0")) == Decimal("0.00")
    assert tb_a.get("2710", Decimal("0")) == Decimal("0.00")
    assert tb_a.get("2400", Decimal("0")) == Decimal("0.00")
    assert tb_a.get("1480", Decimal("0")) == Decimal("0.00")

    # Scenario B: FIFO SupplierPrepayment (300 kr) + direct offset (200 kr) both unwind cleanly.
    suppliers = client.get(
        f"/api/v1/companies/{cid}/parties", params={"party_type": "leverandor"}
    ).json()
    supplier_id = suppliers[0]["id"]
    prep_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": supplier_id,
            "payment_date": inv_dt.isoformat(),
            "amount": "300.00",
            "reference": "FORSKUDD-1",
        },
    )
    assert prep_res.status_code == 201, prep_res.text
    prep_id = prep_res.json()["id"]

    xml_b = raw_xml.replace(b"EHF-PREPAID-1", b"EHF-PREPAID-2")
    doc_b = insert_incoming_ehf(client, cid, raw_xml=xml_b, transmission_id="in-prepaid-2")
    booked_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_b}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert booked_b.status_code == 201, booked_b.text
    ap_b_id = booked_b.json()["supplier_invoice_id"]

    # Confirm prepayment was consumed FIFO during booking.
    prep_mid = client.get(f"/api/v1/companies/{cid}/leverandorfaktura/forskudd").json()["items"]
    assert Decimal(next(p for p in prep_mid if p["id"] == prep_id)["remaining_amount"]) == Decimal(
        "0.00"
    )

    rev_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_b_id}/reversering",
    )
    assert rev_b.status_code == 201, rev_b.text
    assert rev_b.json()["payment_state"] == "reversert"

    # Prepayment balance is restored to 300 kr open, and 2400 is back to 0.
    prep_after = client.get(f"/api/v1/companies/{cid}/leverandorfaktura/forskudd").json()["items"]
    row_after = next(p for p in prep_after if p["id"] == prep_id)
    assert Decimal(row_after["remaining_amount"]) == Decimal("300.00")
    assert row_after["status"] == "apen"
    tb_b = _trial_balance(client, cid, THIS_YEAR)
    assert tb_b.get("2400", Decimal("0")) == Decimal("0.00")
    assert tb_b.get("1480", Decimal("0")) == Decimal("300.00")


# --- #20, #40, #9, #25: Peppol transport uncertainty, DB release, sync skip, avklar -----


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ConnectTimeout("connect timeout", request=req),
        lambda req: httpx.ConnectError("connection refused", request=req),
    ],
)
async def test_ubl_submission_connect_failures_are_unavailable_not_uncertain(
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
    exc_factory: Any,
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise exc_factory(request)

    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(fail)),
    )
    with pytest.raises(ademico.AdemicoUnavailableError):
        await ademico.send(xml="<Invoice/>", filename="f.xml")


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: (_ for _ in ()).throw(httpx.RemoteProtocolError("dropped", request=req)),
        lambda req: (_ for _ in ()).throw(httpx.ReadError("read failed", request=req)),
        lambda req: (_ for _ in ()).throw(httpx.WriteError("write failed", request=req)),
        lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("read timeout", request=req)),
        lambda req: (_ for _ in ()).throw(httpx.WriteTimeout("write timeout", request=req)),
        lambda req: (_ for _ in ()).throw(httpx.PoolTimeout("pool timeout", request=req)),
        lambda req: httpx.Response(502, text="Bad Gateway", request=req),
        lambda req: httpx.Response(503, text="Service Unavailable", request=req),
        lambda req: httpx.Response(504, text="Gateway Timeout", request=req),
    ],
)
async def test_ubl_submission_post_connect_errors_and_502_503_504_are_uncertain(
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
    handler: Any,
) -> None:
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(ademico.SendUncertainError) as exc_info:
        await ademico.send(xml="<Invoice/>", filename="f.xml")
    assert isinstance(exc_info.value, ademico.SendTimedOutError)


def _ready_peppol_company(client: TestClient) -> dict[str, Any]:
    company = signed_in_company(client)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _seed() -> None:
        async with sessions() as db:
            db.add(
                PeppolRegistration(
                    company_id=cid,
                    remote_company_id=f"le-{cid}",
                    orgnr=company["orgnr"],
                    verified_at=clock_mod.utc_now(),
                )
            )
            await db.commit()

    asyncio.run(_seed())
    return company


def test_peppol_send_commits_reservation_before_upload_handles_uncertain_and_avklar(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    company = _ready_peppol_company(client)
    cid = company["id"]
    inv1 = issued_invoice(client, cid)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    # 1. Verify reservation row is committed BEFORE ademico.send() runs (#40).
    observed_in_progress: list[tuple[str, str | None]] = []

    async def _send_observe_then_502(*, xml: str, filename: str) -> ademico.Sent:
        async with sessions() as check_db:
            row = await check_db.scalar(
                select(PeppolTransmission).where(PeppolTransmission.document_pk == inv1["id"])
            )
            assert row is not None
            observed_in_progress.append((row.remote_document_id, row.failure_category))
        raise ademico.SendUncertainError("HTTP 502 after upload", logged=True)

    monkeypatch.setattr(ademico, "send", _send_observe_then_502)
    uncertain_resp = send(client, cid, inv1["id"])
    assert uncertain_resp.status_code == 502
    assert uncertain_resp.json()["code"] == "send_uncertain"
    assert len(observed_in_progress) == 1
    assert observed_in_progress[0][0].startswith("sending-")
    assert observed_in_progress[0][1] == "send_in_progress"

    # Blind retry is blocked with 409 already_sent.
    blind_retry = send(client, cid, inv1["id"])
    assert blind_retry.status_code == 409
    assert blind_retry.json()["code"] == "already_sent"

    # 2. Manual refresh & background Peppol sweep must SKIP uncertain row and preserve warning (#9).
    delivery_calls: list[str] = []
    real_delivery = ademico.delivery

    async def _spy_delivery(tx_id: str) -> ademico.Delivery:
        delivery_calls.append(tx_id)
        return await real_delivery(tx_id)

    monkeypatch.setattr(ademico, "delivery", _spy_delivery)

    status_before = client.get(f"/api/v1/companies/{cid}/faktura/{inv1['id']}/forsendelse").json()
    assert status_before["status"] == "pending"
    assert status_before["failure_category"] == "send_uncertain"
    assert "spør kunden" in status_before["failure_message"].lower()
    tx_id = status_before["id"]
    assert delivery_calls == []

    # Backdate sent_at by 10 minutes so _sweep_pending would pick it up if not excluded.
    async def _backdate() -> None:
        async with sessions() as db:
            row = await db.scalar(select(PeppolTransmission).where(PeppolTransmission.id == tx_id))
            assert row is not None
            row.sent_at = clock_mod.utc_now() - timedelta(minutes=10)
            await db.commit()

    asyncio.run(_backdate())
    peppol_sync.reset_sync_throttle()
    asyncio.run(peppol_sync.sync_once(sessions))
    assert delivery_calls == []

    status_after_sweep = client.get(
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/forsendelse"
    ).json()
    assert status_after_sweep["failure_category"] == "send_uncertain"
    assert "spør kunden" in status_after_sweep["failure_message"].lower()

    # 3. Settle as "failed" via /avklar unlocks retrying the send.
    settled_fail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/sendinger/{tx_id}/avklar",
        json={"outcome": "failed", "note": "Kunden bekreftet at fakturaen ikke kom frem"},
    )
    assert settled_fail.status_code == 200, settled_fail.text
    assert settled_fail.json()["status"] == "failed"
    assert settled_fail.json()["failure_category"] == "manual_failed"
    assert "Kunden bekreftet" in settled_fail.json()["failure_message"]

    # Re-settling an already settled transmission fails with 409 transmission_not_uncertain.
    re_settle = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/sendinger/{tx_id}/avklar",
        json={"outcome": "delivered"},
    )
    assert re_settle.status_code == 409
    assert re_settle.json()["code"] == "transmission_not_uncertain"

    # Now sending succeeds cleanly with real stand-in!
    monkeypatch.undo()
    retry_ok = send(client, cid, inv1["id"])
    assert retry_ok.status_code == 201, retry_ok.text
    assert retry_ok.json()["status"] == "pending"
    assert retry_ok.json()["failure_category"] is None

    # Settling a normal non-uncertain pending transmission is refused (409).
    normal_tx_id = retry_ok.json()["id"]
    refused_normal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/sendinger/{normal_tx_id}/avklar",
        json={"outcome": "delivered"},
    )
    assert refused_normal.status_code == 409
    assert refused_normal.json()["code"] == "transmission_not_uncertain"

    # 4. Definitive ConnectError marks reservation FAILED so retry works immediately.
    inv2 = issued_invoice(client, cid)

    async def _connect_error(*, xml: str, filename: str) -> ademico.Sent:
        raise ademico.AdemicoUnavailableError("fikk ikke kontakt med tilgangspunktet", logged=True)

    monkeypatch.setattr(ademico, "send", _connect_error)
    unavail = send(client, cid, inv2["id"])
    assert unavail.status_code == 502
    assert unavail.json()["code"] == "access_point_unavailable"
    after_unavail = client.get(f"/api/v1/companies/{cid}/faktura/{inv2['id']}/forsendelse").json()
    assert after_unavail["status"] == "failed"

    monkeypatch.undo()
    assert send(client, cid, inv2["id"]).status_code == 201

    # 5. Another uncertain send settled as "delivered" clears warning & locks out re-send.
    inv3 = issued_invoice(client, cid)

    async def _drop_socket(*, xml: str, filename: str) -> ademico.Sent:
        raise ademico.SendUncertainError("dropped", logged=True)

    monkeypatch.setattr(ademico, "send", _drop_socket)
    assert send(client, cid, inv3["id"]).status_code == 502
    unc_tx3 = client.get(f"/api/v1/companies/{cid}/faktura/{inv3['id']}/forsendelse").json()["id"]
    settled_deliv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/sendinger/{unc_tx3}/avklar",
        json={"outcome": "delivered"},
    )
    assert settled_deliv.status_code == 200
    assert settled_deliv.json()["status"] == "delivered"
    assert settled_deliv.json()["failure_category"] is None
    assert settled_deliv.json()["failure_message"] is None


def test_peppol_drain_queue_isolates_unexpected_error_per_notification(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    company = _ready_peppol_company(client)
    cid = company["id"]
    inv = issued_invoice(client, cid)
    assert send(client, cid, inv["id"]).status_code == 201

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    consumed: list[int] = []
    notifications = [
        ademico.Notification(
            notification_id=101,
            event_type="DOCUMENT_SENT",
            transmission_id="tx-broken",
            sbdh_transmission_id=None,
            document_id=None,
            document_type="INVOICE",
            document_status="SENT",
            sender=None,
            receiver=None,
            received_at=None,
            notification_at=clock_mod.utc_now(),
        ),
        ademico.Notification(
            notification_id=102,
            event_type="DOCUMENT_SENT",
            transmission_id="tx-1",
            sbdh_transmission_id=None,
            document_id=None,
            document_type="INVOICE",
            document_status="SENT",
            sender=None,
            receiver=None,
            received_at=None,
            notification_at=clock_mod.utc_now(),
        ),
    ]

    async def _list_notifications(*, page: int = 0, page_size: int = 100) -> tuple[list[Any], int]:
        return (notifications, len(notifications)) if page == 0 else ([], 0)

    async def _consume(nid: int) -> None:
        consumed.append(nid)

    real_handle = peppol_sync._handle_queued

    async def _flaky_handle(sess: Any, item: ademico.Notification, tally: Any) -> bool:
        if item.notification_id == 101:
            raise RuntimeError("unexpected parser crash on tenant 1")
        return await real_handle(sess, item, tally)

    monkeypatch.setattr(ademico, "list_notifications", _list_notifications)
    monkeypatch.setattr(ademico, "consume_notification", _consume)
    monkeypatch.setattr(peppol_sync, "_handle_queued", _flaky_handle)

    peppol_sync.reset_sync_throttle()
    summary = asyncio.run(peppol_sync.sync_once(sessions))
    assert summary.skipped >= 1
    assert summary.deliveries_updated >= 1
    assert 102 in consumed
    assert 101 not in consumed

    # Company's valid delivery update on notification 102 was applied despite 101 crashing.
    tx = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/forsendelse").json()
    assert tx["status"] == "delivered"


# --- #10 & Part 7: Recurring anchor_day (31 -> 28 -> 31) and skipped overdue periods ----


def test_recurring_anchor_day_returns_to_31st_and_reports_or_catches_up_overdue_periods(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@selger.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    customer = _create_party(client, cid, name="Månedsslutt Kunde", orgnr=None, is_business=False)

    # 1. Anchor day on the 31st: Jan 31 -> Feb 28 -> Mar 31 -> Apr 30 -> May 31.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Månedsslutt abonnement",
            "interval": "maanedlig",
            "next_issue_date": "2026-01-31",
            "buyer_is_business": False,
            "automation_mode": "manuell",
            "lines": [
                {
                    "description": "Abonnement {periode}",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl = created.json()
    assert tpl["anchor_day"] == 31
    tpl_id = tpl["id"]

    prev = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/forhandsvis").json()
    assert [u["issue_date"] for u in prev["upcoming"]] == [
        "2026-01-31",
        "2026-02-28",
        "2026-03-31",
        "2026-04-30",
    ]

    expected_next = ["2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"]
    for nxt in expected_next:
        gen = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/generer")
        assert gen.status_code == 201, gen.text
        assert gen.json()["template"]["next_issue_date"] == nxt
        assert gen.json()["template"]["anchor_day"] == 31

    # Explicitly editing next_issue_date updates anchor_day.
    edited = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}",
        json={"next_issue_date": "2026-06-15"},
    )
    assert edited.status_code == 200
    assert edited.json()["anchor_day"] == 15

    # 2. Skipped overdue periods are recorded explicitly when catch_up_missed=False.
    stale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Forsinket mal",
            "interval": "maanedlig",
            "next_issue_date": f"{THIS_YEAR}-01-15",
            "buyer_is_business": False,
            "automation_mode": "auto_utkast",
            "active": True,
            "lines": [
                {
                    "description": "Drift {periode}",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    stale_id = stale["id"]

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]
    summary = asyncio.run(
        recurring_runner.sweep_due_automated(
            sessions, storage_factory, today=date(THIS_YEAR, 4, 20), catch_up_missed=False
        )
    )
    assert summary.drafts_created == 1
    assert summary.skipped_periods == 3

    hist = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{stale_id}/historikk").json()
    assert len(hist) == 1
    assert hist[0]["skipped_periods"] == [
        f"{THIS_YEAR}-02-15",
        f"{THIS_YEAR}-03-15",
        f"{THIS_YEAR}-04-15",
    ]
    assert f"{THIS_YEAR}-02-15" in (hist[0]["error_message"] or "")
    assert "Hoppet over forfalte perioder" in (hist[0]["delivery_summary"] or "")

    # 3. With catch_up_missed=True, automated sweep steps ONE period at a time with zero drops.
    catchup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Innhenting mal",
            "interval": "maanedlig",
            "next_issue_date": f"{THIS_YEAR}-01-15",
            "buyer_is_business": False,
            "automation_mode": "auto_utkast",
            "active": True,
            "lines": [
                {
                    "description": "Innhenting {periode}",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    catchup_id = catchup["id"]

    s1 = asyncio.run(
        recurring_runner.sweep_due_automated(
            sessions, storage_factory, today=date(THIS_YEAR, 4, 20), catch_up_missed=True
        )
    )
    assert s1.drafts_created == 1
    assert s1.skipped_periods == 0
    all_tpls = client.get(f"/api/v1/companies/{cid}/faste-fakturaer").json()
    assert next(t for t in all_tpls if t["id"] == catchup_id)["next_issue_date"] == (
        f"{THIS_YEAR}-02-15"
    )

    s2 = asyncio.run(
        recurring_runner.sweep_due_automated(
            sessions, storage_factory, today=date(THIS_YEAR, 4, 21), catch_up_missed=True
        )
    )
    assert s2.drafts_created == 1
    assert s2.skipped_periods == 0
    all_tpls2 = client.get(f"/api/v1/companies/{cid}/faste-fakturaer").json()
    assert next(t for t in all_tpls2 if t["id"] == catchup_id)["next_issue_date"] == (
        f"{THIS_YEAR}-03-15"
    )


# --- #12: Reverse-charge invoice succeeds when company lacks VAT code 51 ----------------


def test_reverse_charge_invoice_seeds_missing_vat_code_51_with_valid_from(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _delete_code_51() -> None:
        async with sessions() as db:
            row = await db.scalar(
                select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "51")
            )
            if row is not None:
                await db.execute(delete(TaxRate).where(TaxRate.tax_code_id == row.id))
                await db.delete(row)
                await db.commit()

    asyncio.run(_delete_code_51())

    draft = create_draft(
        client,
        cid,
        buyer_name="Gullhandel AS",
        buyer_orgnr="915933149",
        buyer_is_business=True,
        reverse_charge=True,
        lines=[
            {
                "description": "Omvendt avgiftsplikt tjeneste",
                "quantity": "1",
                "unit_price": "5000.00",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    inv = issued.json()
    assert Decimal(inv["vat_total"]) == Decimal("0.00")

    async def _verify_seeded_rate() -> date | None:
        async with sessions() as db:
            code_row = await db.scalar(
                select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "51")
            )
            assert code_row is not None
            rate_row = await db.scalar(select(TaxRate).where(TaxRate.tax_code_id == code_row.id))
            return rate_row.valid_from if rate_row is not None else None

    assert asyncio.run(_verify_seeded_rate()) == date(2000, 1, 1)


# --- #29: Partial credit note cannot credit more VAT than invoiced ----------------------


def test_partial_credit_note_enforces_per_vat_code_net_and_vat_caps(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        buyer_name="Blandet MVA Kunde",
        buyer_orgnr=None,
        buyer_is_business=False,
        lines=[
            {
                "description": "Avgiftspliktig konsulenttjeneste",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            },
            {
                "description": "Avgiftsfritt tillegg (kap. 6)",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "5",
            },
        ],
    )
    inv = issue(client, cid, draft["id"]).json()
    assert Decimal(inv["vat_total"]) == Decimal("250.00")
    assert Decimal(inv["gross_total"]) == Decimal("2250.00")

    # Trying to credit 450 kr VAT (gross 2250 <= 2250, but VAT 450 > 250) must be rejected!
    over_vat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "For mye mva",
                    "quantity": "1",
                    "unit_price": "1800.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert over_vat.status_code == 422
    assert over_vat.json()["code"] == "credit_exceeds_invoice"

    # Trying to credit under a VAT code (31 = 15 %) never present on the invoice is rejected!
    wrong_code = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Feil mva-kode",
                    "quantity": "1",
                    "unit_price": "200.00",
                    "tax_code": "31",
                }
            ]
        },
    )
    assert wrong_code.status_code == 422
    assert wrong_code.json()["code"] == "credit_exceeds_invoice"

    # First valid partial credit note: 600 net @ 25 % (150 VAT).
    cn1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Delkreditering 1",
                    "quantity": "1",
                    "unit_price": "600.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert cn1.status_code == 201, cn1.text

    # Second partial trying 500 net @ 25 % (125 VAT -> cumulative 275 > 250) is rejected!
    cn2_bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Overstiger rest mva",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert cn2_bad.status_code == 422
    assert cn2_bad.json()["code"] == "credit_exceeds_invoice"

    # Exact remaining amounts per VAT code succeed cleanly!
    cn2_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Rest 25 %",
                    "quantity": "1",
                    "unit_price": "400.00",
                    "tax_code": "3",
                },
                {
                    "description": "Rest 0 %",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "5",
                },
            ]
        },
    )
    assert cn2_ok.status_code == 201, cn2_ok.text
    after = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert after["payment_state"] == "kreditert"


# --- #32: Reversing a payment after redate (single & chained) keeps 1500/1920 balanced --


def test_reversing_payment_after_chained_redates_unwinds_reallocation_and_original_payment(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        buyer_name="Datoendring Kunde",
        buyer_orgnr=None,
        buyer_is_business=False,
        issue_date=date(THIS_YEAR, 1, 10).isoformat(),
        delivery_date=date(THIS_YEAR, 1, 10).isoformat(),
        due_date=date(THIS_YEAR, 1, 24).isoformat(),
    )
    f1 = issue(client, cid, draft["id"]).json()
    gross = Decimal(f1["gross_total"])

    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{f1['id']}/innbetalinger",
        json={"paid_on": date(THIS_YEAR, 1, 12).isoformat(), "amount": str(gross)},
    )
    assert pay.status_code == 201, pay.text

    # Chain two date changes: F1 -> F2 -> F3.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{f1['id']}/endre-dato",
        json={"issue_date": date(THIS_YEAR, 1, 15).isoformat()},
    )
    assert r1.status_code == 201, r1.text
    f2 = r1.json()["replacement"]

    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{f2['id']}/endre-dato",
        json={"issue_date": date(THIS_YEAR, 1, 20).isoformat()},
    )
    assert r2.status_code == 201, r2.text
    f3 = r2.json()["replacement"]
    assert f3["payment_state"] == "betalt"

    # Undo all payments directly on F3 -> unwinds both reallocations + original bank payment!
    unpaid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{f3['id']}/innbetalinger/reverser",
    )
    assert unpaid.status_code == 201, unpaid.text
    assert unpaid.json()["payment_state"] == "ubetalt"
    assert Decimal(unpaid.json()["outstanding"]) == gross
    assert unpaid.json()["payments"] == []

    # F1 and F2 stay cleanly kreditert with 0 paid and 0 outstanding.
    for old_id in (f1["id"], f2["id"]):
        old_doc = client.get(f"/api/v1/companies/{cid}/faktura/{old_id}").json()
        assert old_doc["payment_state"] == "kreditert"
        assert Decimal(old_doc["paid_amount"]) == Decimal("0.00")
        assert Decimal(old_doc["outstanding"]) == Decimal("0.00")

    # Trial balance: bank 1920 is 0, receivable 1500 equals exactly F3's gross!
    tb = _trial_balance(client, cid, THIS_YEAR)
    assert tb.get("1920", Decimal("0")) == Decimal("0.00")
    assert tb.get("1500", Decimal("0")) == gross


# --- #32: Oslo date around New Year midnight (23:30 UTC Dec 31 == 00:30 Oslo Jan 1) -----


def test_invoice_numbering_uses_oslo_date_at_new_year_midnight(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    # 2026-12-31 23:30 UTC == 2027-01-01 00:30 Europe/Oslo (CET = UTC+1).
    monkeypatch.setattr(clock_mod, "utc_now", lambda: datetime(2026, 12, 31, 23, 30, tzinfo=UTC))

    async def _peek() -> tuple[str, int]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            nxt = await faktura_service.peek_next_document_number(db, company=comp)
            series = await faktura_service.get_number_series(db, company=comp)
            return nxt, series.current_year

    nxt, current_year = asyncio.run(_peek())
    assert nxt.startswith("2027-")
    assert current_year == 2027


# --- Part 7 (#28): Public quote acceptance API strictly enforces expected_fingerprint ---


def test_public_quote_accept_api_requires_matching_expected_fingerprint(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": CUSTOMER_ORGNR,
            "issue_date": TODAY.isoformat(),
            "valid_until": (TODAY + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Leveranse",
                    "quantity": "1",
                    "unit_price": "10000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    link = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": q["id"]},
    ).json()
    token = link["token"]

    pub = client.get(f"/api/v1/vis-dokument/{token}").json()
    fp = pub["content_fingerprint"]
    assert isinstance(fp, str) and len(fp) == 64

    # Omitting expected_fingerprint on acceptance is rejected with 409!
    missing_fp = client.post(
        f"/api/v1/vis-dokument/{token}/svar",
        json={"action": "aksepter", "signer_name": "Kari Kjøper"},
    )
    assert missing_fp.status_code == 409
    assert missing_fp.json()["code"] == "quote_response_not_allowed"

    # Empty string expected_fingerprint is also rejected with 409!
    empty_fp = client.post(
        f"/api/v1/vis-dokument/{token}/svar",
        json={"action": "aksepter", "signer_name": "Kari Kjøper", "expected_fingerprint": "   "},
    )
    assert empty_fp.status_code == 409
    assert empty_fp.json()["code"] == "quote_response_not_allowed"

    # Wrong expected_fingerprint is rejected with 409!
    wrong_fp = client.post(
        f"/api/v1/vis-dokument/{token}/svar",
        json={"action": "aksepter", "signer_name": "Kari Kjøper", "expected_fingerprint": "0" * 64},
    )
    assert wrong_fp.status_code == 409
    assert wrong_fp.json()["code"] == "quote_response_not_allowed"

    # Matching expected_fingerprint succeeds!
    ok = client.post(
        f"/api/v1/vis-dokument/{token}/svar",
        json={"action": "aksepter", "signer_name": "Kari Kjøper", "expected_fingerprint": fp},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "akseptert"


# --- #40 recurring runner DB release during EHF upload ----------------------------------


def test_recurring_auto_send_ehf_commits_reservation_before_upload(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@selger.no",
            "recurring_default_channel": "ehf",
            "complete_recurring_setup": True,
        },
    )
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _seed_peppol() -> None:
        async with sessions() as db:
            db.add(
                PeppolRegistration(
                    company_id=cid,
                    remote_company_id="le-rec",
                    orgnr=company["orgnr"],
                    verified_at=clock_mod.utc_now(),
                )
            )
            await db.commit()

    asyncio.run(_seed_peppol())
    customer = _create_party(client, cid, name="EHF Abonnent AS", orgnr=CUSTOMER_ORGNR)
    tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "EHF Abonnement",
            "interval": "maanedlig",
            "next_issue_date": "2027-02-01",
            "automation_mode": "auto_send",
            "delivery_channel": "ehf",
            "lines": [
                {
                    "description": "Lisens {periode}",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()

    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _smp_yes(_orgnr: str, *, credit_note: bool = False) -> bool:
        return True

    seen_placeholder: list[str] = []

    async def _send_check_committed(*, xml: str, filename: str) -> ademico.Sent:
        async with sessions() as check_db:
            rows = list(
                await check_db.scalars(
                    select(PeppolTransmission).where(PeppolTransmission.company_id == cid)
                )
            )
            assert len(rows) == 1
            seen_placeholder.append(rows[0].remote_document_id)
            assert rows[0].failure_category == "send_in_progress"
        return ademico.Sent(id="tx-rec-ok", delivery=ademico.Delivery(status="pending"))

    monkeypatch.setattr(peppol_smp, "can_receive", _smp_yes)
    monkeypatch.setattr(ademico, "send", _send_check_committed)

    async def _run() -> str:
        from datetime import UTC, datetime

        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            res = await recurring_runner.execute_template(
                db,
                storage,
                company=comp,
                recurring_id=tpl["id"],
                now=datetime(2027, 2, 1, 8, 0, tzinfo=UTC),
                commit_before_delivery=True,
            )
            return res.run.status

    status_val = asyncio.run(_run())
    assert status_val == "sendt"
    assert len(seen_placeholder) == 1
    assert seen_placeholder[0].startswith("sending-")
