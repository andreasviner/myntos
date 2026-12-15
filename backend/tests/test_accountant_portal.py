"""Accountant & auditor access: revisor role, /api/v1/klienter, and Altinn myclients."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.v1 import skatt as skatt_endpoints
from myntos.auth.idporten.client import GovernmentLogin
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import get_session
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.klienter import service as klienter_service
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.integrations.altinn import client_delegations as delegations_module
from myntos.integrations.altinn import tokens as tokens_module
from myntos.integrations.altinn.client_delegations import (
    SCOPE as MYCLIENTS_SCOPE,
)
from myntos.integrations.altinn.client_delegations import (
    fetch_my_clients,
    parse_delegated_clients,
)
from myntos.integrations.altinn.tokens import AltinnAuthError
from tests.conftest import (
    PASSWORD,
    agent_header,
    join_company,
    register,
    verify_latest_email,
    write,
)


def _run_db(client: TestClient, fn: Callable[[Any], Awaitable[None]]) -> None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _go() -> None:
        sessions = override()
        session = await sessions.__anext__()
        await fn(session)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(_go)


KEY = Fernet.generate_key().decode()
PID = "08866995401"  # Synthetic test fødselsnummer.
ORGNR_A = "910000004"
ORGNR_B = "910000012"
ORGNR_C = "910000020"
ORGNR_D = "910000039"
ORGNR_E = "910000047"


def _create_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str,
    name: str,
    organisation_form: str = "AS",
    vat_registered: bool = True,
    first_financial_year: int = 2026,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": organisation_form,
            "vat_registered": vat_registered,
            "first_financial_year": first_financial_year,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _sign_in_password(client: TestClient, email: str, password: str = PASSWORD) -> None:
    resp = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text


# --- 1. Dedicated read-only revisor role -------------------------------------------


def test_revisor_can_be_invited_and_read_audit_surfaces_but_never_write_or_mint_keys(
    client: TestClient,
) -> None:
    owner = register(client, email="eier@firma.no", full_name="Kari Eier")
    org_id = owner["memberships"][0]["organization_id"]
    company = _create_company(client, org_id, orgnr=ORGNR_A, name="Nordlys AS")
    cid = company["id"]

    # Seed bank account, customer, issued invoice, cashflow voucher, period lock,
    # pending invitation, and enable agent keys on the company so every read and
    # write surface is exercised.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            json={"account": "15062033158", "label": "Driftskonto"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={"address_line": "Storgata 1", "postal_code": "0155", "city": "Oslo"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2026-02-12",
                "gross_amount": "1250.00",
                "description": "Konsulenttimer februar",
                "payment_method": "bank",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": 2026, "maaned": 1, "notat": "Avstemt januar"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    # Pending invitation whose email and token must never appear to revisor.
    pending_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "skjult-invitert@firma.no", "role": "member"},
    )
    assert pending_inv.status_code == 201, pending_inv.text
    secret_token = pending_inv.json()["invite_url"].split("token=")[1]

    # Invite and join a revisor.
    revisor_session = join_company(
        client,
        cid,
        email="revisor@revisjon.no",
        full_name="Per Revisor",
        role="revisor",
    )
    revisor_user_id = revisor_session["user"]["id"]

    # Read routes that MUST return 200 for revisor.
    read_paths = [
        f"/api/v1/companies/{cid}",
        f"/api/v1/companies/{cid}/members",
        f"/api/v1/companies/{cid}/cashflow",
        f"/api/v1/companies/{cid}/bilag?aar=2026",
        f"/api/v1/companies/{cid}/regnskap",
        f"/api/v1/companies/{cid}/regnskap/saldobalanse?aar=2026",
        f"/api/v1/companies/{cid}/saft/kontroll?aar=2026",
        f"/api/v1/companies/{cid}/saft/fil?aar=2026",
        f"/api/v1/companies/{cid}/eksport/komplett",
        f"/api/v1/companies/{cid}/eksport/paragraf-7-5",
        f"/api/v1/companies/{cid}/periodelas?aar=2026",
        f"/api/v1/companies/{cid}/hendelseslogg",
        f"/api/v1/companies/{cid}/hendelseslogg/csv",
        f"/api/v1/companies/{cid}/frister",
        f"/api/v1/companies/{cid}/mva?aar=2026",
        f"/api/v1/companies/{cid}/aksjonaer?aar=2026",
        f"/api/v1/companies/{cid}/faktura",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
    ]
    for path in read_paths:
        resp = client.get(path)
        assert resp.status_code == 200, (
            f"expected 200 on {path}, got {resp.status_code}: {resp.text}"
        )

    # Verify audit log does NOT expose pending invitations or private tokens.
    audit_body = client.get(f"/api/v1/companies/{cid}/hendelseslogg").text
    assert "skjult-invitert@firma.no" not in audit_body
    assert secret_token not in audit_body

    # Write, manage, approve, unmasked XML, and agent-key routes MUST return 403.
    forbidden_calls: list[tuple[str, str, dict[str, Any] | None]] = [
        (
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            {
                "type_code": "salg_hoy_sats",
                "occurred_on": "2026-02-15",
                "gross_amount": "500.00",
                "description": "Skal feile",
                "payment_method": "bank",
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            {"aar": 2026, "maaned": 2},
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}",
            {"name": "Endret Navn AS"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/invitations",
            {"email": "annen@firma.no", "role": "viewer"},
        ),
        (
            "GET",
            f"/api/v1/companies/{cid}/invitations",
            None,
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/members/{revisor_user_id}",
            {"role": "admin"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/agent-keys",
            {"name": "Revisor sin nøkkel", "scopes": ["read"]},
        ),
        (
            "GET",
            f"/api/v1/companies/{cid}/aksjonaer/xml?aar=2026",
            None,
        ),
    ]
    for method, path, body in forbidden_calls:
        resp = client.get(path) if method == "GET" else write(client, method, path, json=body)
        assert resp.status_code == 403, f"expected 403 on {method} {path}, got {resp.status_code}"
        assert resp.json()["code"] == "permission_denied", (method, path, resp.json())


def test_admin_can_assign_revisor_and_demotion_to_revisor_blocks_existing_agent_key(
    client: TestClient,
) -> None:
    owner = register(client, email="eier2@firma.no", full_name="Kari Eier")
    org_id = owner["memberships"][0]["organization_id"]
    cid = _create_company(client, org_id, orgnr=ORGNR_A, name="Alfa AS")["id"]
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True}
        ).status_code
        == 200
    )

    # Admin joins, then invites a member who mints a read-only agent key.
    join_company(client, cid, email="admin@firma.no", full_name="Anne Admin", role="admin")
    member = join_company(
        client, cid, email="medlem@firma.no", full_name="Mats Medlem", role="member"
    )
    member_id = member["user"]["id"]

    # Member creates an agent key and exchanges it.
    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Medlem-agent", "scopes": ["read"]},
    )
    assert issued.status_code == 201, issued.text
    exchanged = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": issued.json()["connection_key"]},
    )
    assert exchanged.status_code == 200, exchanged.text
    access_token = exchanged.json()["access_token"]
    refresh_token = exchanged.json()["refresh_token"]

    # Access token works before role change.
    assert (
        client.get(
            f"/api/v1/companies/{cid}/cashflow",
            headers={"Authorization": f"Bearer {access_token}"},
        ).status_code
        == 200
    )

    # Admin demotes member to revisor.
    _sign_in_password(client, "admin@firma.no")
    changed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/members/{member_id}",
        json={"role": "revisor"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["role"] == "revisor"

    # Existing access token immediately stops working, and refresh is refused.
    client.cookies.clear()
    blocked = client.get(
        f"/api/v1/companies/{cid}/cashflow",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert blocked.status_code == 401
    refreshed = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": refresh_token},
    )
    assert refreshed.status_code == 400
    assert refreshed.json()["code"] == "agent_key_stopped"


# --- 2. Multi-client overview (GET /api/v1/klienter) -------------------------------


def test_klienter_requires_human_session_and_rejects_agent_keys(client: TestClient) -> None:
    assert client.get("/api/v1/klienter").status_code == 401

    owner = register(client, email="agenttest@firma.no")
    org_id = owner["memberships"][0]["organization_id"]
    cid = _create_company(client, org_id, orgnr=ORGNR_A, name="Agentklient AS")["id"]
    hdr = agent_header(client, cid, scopes=("read",))

    client.cookies.clear()
    resp = client.get("/api/v1/klienter", headers=hdr)
    assert resp.status_code == 403
    assert resp.json()["code"] == "not_for_agent_keys"


def test_klienter_overview_aggregates_metrics_and_enforces_strict_isolation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pin "today" so deadline, overdue invoice, and locked_through assertions are deterministic.
    monkeypatch.setattr(klienter_service, "today_in_norway", lambda: date(2026, 6, 15))

    # Stranger owns a company that must NEVER appear in our accountant's list.
    stranger = register(client, email="fremmed@annet.no", full_name="Fremmed Eier")
    stranger_org = stranger["memberships"][0]["organization_id"]
    stranger_company = _create_company(
        client, stranger_org, orgnr=ORGNR_D, name="Hemmelig Fremmed AS"
    )
    # Also create a company where the accountant will be invited as revisor.
    audited_company = _create_company(
        client, stranger_org, orgnr=ORGNR_C, name="Revidert Klient ENK", organisation_form="ENK"
    )

    # Accountant owns two companies (one active, one closed) and is revisor on audited_company.
    acc = register(client, email="regnskap@byra.no", full_name="Rita Regnskapsfører")
    acc_org = acc["memberships"][0]["organization_id"]
    active_company = _create_company(client, acc_org, orgnr=ORGNR_A, name="Fjord Bygg AS")
    closed_company = _create_company(client, acc_org, orgnr=ORGNR_B, name="Avsluttet Selskap AS")
    cid = active_company["id"]
    closed_cid = closed_company["id"]
    audited_cid = audited_company["id"]

    # Invite accountant as revisor on audited_company (using stranger session).
    _sign_in_password(client, "fremmed@annet.no")
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{audited_cid}/invitations",
        json={"email": "regnskap@byra.no", "role": "revisor"},
    )
    assert inv.status_code == 201, inv.text
    token = inv.json()["invite_url"].split("token=")[1]
    _sign_in_password(client, "regnskap@byra.no")
    verify_latest_email(client, email="regnskap@byra.no")
    assert (
        write(client, "POST", "/api/v1/auth/invitations/accept", json={"token": token}).status_code
        == 200
    )

    # Configure active_company with bank account, address, parties, invoices, and locks.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            json={"account": "15062033158", "label": "Driftskonto"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={
                "address_line": "Kaien 4",
                "postal_code": "5003",
                "city": "Bergen",
                "in_foretaksregisteret": True,
            },
        ).status_code
        == 200
    )
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde AS",
            "orgnr": ORGNR_E,
            "address_line": "Kundeveien 1",
            "postal_code": "0101",
            "city": "Oslo",
        },
    )
    assert cust.status_code == 201, cust.text
    cust_id = cust.json()["id"]

    supp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Leverandør AS",
            "orgnr": ORGNR_E,
        },
    )
    assert supp.status_code == 201, supp.text
    supp_id = supp.json()["id"]

    # Issue 2 customer invoices: 1 overdue (due 2026-05-01), 1 not yet due (due 2026-07-01),
    # and 1 paid invoice that must NOT count as open.
    latest_issued_date = ""
    for issue_date, due_date, pay in (
        ("2026-04-15", "2026-05-01", False),
        ("2026-06-01", "2026-07-01", False),
        ("2026-04-20", "2026-05-05", True),
    ):
        draft = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json={
                "party_id": cust_id,
                "issue_date": issue_date,
                "delivery_date": issue_date,
                "delivery_place": "Oslo",
                "due_date": due_date,
                "lines": [
                    {
                        "description": "Tjeneste",
                        "quantity": "1",
                        "unit_price": "1000.00",
                        "tax_code": "3",
                    }
                ],
            },
        )
        assert draft.status_code == 201, draft.text
        doc_id = draft.json()["id"]
        issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
        assert issued.status_code == 201, issued.text
        latest_issued_date = max(latest_issued_date, issued.json()["issue_date"])
        if pay:
            paid = write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{doc_id}/innbetalinger",
                json={"paid_on": "2026-05-04", "amount": "1250.00", "payment_method": "bank"},
            )
            assert paid.status_code == 201, paid.text

    # Book 1 overdue unpaid supplier invoice (due 2026-05-20) and 1 paid supplier invoice.
    for inv_no, due_date, pay_it in (
        ("LEV-1", "2026-05-20", False),
        ("LEV-2", "2026-05-25", True),
    ):
        si = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            json={
                "party_id": supp_id,
                "invoice_number": inv_no,
                "invoice_date": "2026-05-05",
                "due_date": due_date,
                "lines": [
                    {
                        "type_code": "kontorrekvisita",
                        "gross_amount": "500.00",
                        "description": "Kontorutstyr",
                    }
                ],
            },
        )
        assert si.status_code == 201, si.text
        if pay_it:
            sp = write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/leverandorfakturaer/{si.json()['id']}/betalinger",
                json={"paid_on": "2026-05-20", "amount": "500.00", "payment_method": "bank"},
            )
            assert sp.status_code == 201, sp.text

    # Book a VAT-liable sale in April (2. termin, due 2026-06-10) so 2. termin is
    # genuinely overdue on 2026-06-15, while empty 0 kr 1. termin is not flagged.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2026-04-15",
                "gross_amount": "1250.00",
                "description": "Kontantsalg april",
                "payment_method": "bank",
            },
        ).status_code
        == 201
    )

    # Lock Jan-Mar 2026 on active_company.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-til",
            json={"aar": 2026, "til_og_med_maaned": 3},
        ).status_code
        == 200
    )

    # Seed verified_at, approved systembruker, incoming Peppol + email docs (ny + bokfort),
    # and mark closed_company closed_at directly in DB.
    now = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)

    async def _seed(db: Any) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.verified_at = now
        closed = await db.get(Company, closed_cid)
        assert closed is not None
        closed.closed_at = now
        db.add(
            CompanySystemUser(
                company_id=cid,
                system_id="938193045_myntos",
                external_ref="ref-1",
                altinn_request_id="req-accepted-1",
                status="accepted",
                resources=["skd_aksjonaerregisteroppgave"],
                access_packages=[],
                approved_at=now,
            )
        )
        # 2 unbooked Peppol docs + 1 already booked (must not count).
        for idx, status_val in (
            (1, IncomingStatus.NY),
            (2, IncomingStatus.NY),
            (3, IncomingStatus.BOKFORT),
        ):
            db.add(
                PeppolIncomingDocument(
                    company_id=cid,
                    transmission_id=f"tx-{idx}",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number=f"EHF-{idx}",
                    status=status_val,
                    seller_name="Selger AS",
                    seller_peppol_id="0192:915933149",
                    net_amount=Decimal("80.00"),
                    vat_amount=Decimal("20.00"),
                    gross_amount=Decimal("100.00"),
                    currency="NOK",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="a" * 64,
                    received_at=now,
                )
            )
        # 1 unbooked email doc + 1 dismissed (must not count).
        for idx, mail_status in ((1, MailDocumentStatus.NY), (2, MailDocumentStatus.AVVIST)):
            db.add(
                IncomingMailDocument(
                    company_id=cid,
                    message_id=f"msg-{idx}",
                    attachment_index=0,
                    sender_email="faktura@selger.no",
                    envelope_from="faktura@selger.no",
                    recipient_address="fjord@myntos.no",
                    subject="Faktura",
                    filename=f"f{idx}.pdf",
                    content_type="application/pdf",
                    byte_size=1234,
                    sha256="b" * 64,
                    storage_key=f"k/{cid}/{idx}",
                    status=mail_status,
                    received_at=now,
                )
            )

    _run_db(client, _seed)

    # Call GET /api/v1/klienter as accountant.
    resp = client.get("/api/v1/klienter")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["today"] == "2026-06-15"

    ids = [row["company_id"] for row in payload["clients"]]
    assert cid in ids
    assert audited_cid in ids
    assert stranger_company["id"] not in ids
    assert closed_cid not in ids

    by_id = {row["company_id"]: row for row in payload["clients"]}
    active_row = by_id[cid]
    assert active_row["name"] == "Fjord Bygg AS"
    assert active_row["orgnr"] == ORGNR_A
    assert active_row["organisation_form"] == "AS"
    assert active_row["role"] == "owner"
    assert active_row["verified"] is True
    assert active_row["system_user_approved"] is True
    # 2026-06-15: 2. termin (due 2026-06-10) has issued VAT invoices and is overdue;
    # 1. termin (Jan-Feb) has 0 kr / no VAT lines so it is not flagged as overdue.
    assert active_row["overdue_deadlines_count"] == 1
    assert active_row["next_deadline"]["overdue"] is True
    assert active_row["next_deadline"]["due_date"] == "2026-06-10"
    assert active_row["next_deadline"]["kind"] == "mva_melding"
    # 2 ny Peppol + 1 ny email = 3.
    assert active_row["unbooked_incoming_count"] == 3
    # 2 open customer invoices (1 overdue), 1 open supplier invoice (1 overdue).
    assert active_row["open_receivables_count"] == 2
    assert active_row["overdue_receivables_count"] == 1
    assert active_row["open_payables_count"] == 1
    assert active_row["overdue_payables_count"] == 1
    assert active_row["last_voucher_date"] == latest_issued_date
    assert active_row["locked_through"] == "2026-03"

    audited_row = by_id[audited_cid]
    assert audited_row["role"] == "revisor"
    assert audited_row["verified"] is False
    assert audited_row["system_user_approved"] is False
    assert audited_row["unbooked_incoming_count"] == 0
    assert audited_row["locked_through"] is None

    summary = payload["summary"]
    assert summary["company_count"] == 2
    assert summary["unbooked_incoming_total"] == 3
    assert summary["unverified_companies_count"] == 1
    assert summary["open_receivables_total"] == 2
    assert summary["overdue_receivables_total"] == 1
    assert summary["open_payables_total"] == 1
    assert summary["overdue_payables_total"] == 1

    # Search filter (?sok=) narrows clients and summary consistently.
    filtered = client.get("/api/v1/klienter?sok=Revidert").json()
    assert [r["company_id"] for r in filtered["clients"]] == [audited_cid]
    assert filtered["summary"]["company_count"] == 1

    by_spaced_orgnr = client.get("/api/v1/klienter?sok=910 000 004").json()
    assert [r["company_id"] for r in by_spaced_orgnr["clients"]] == [cid]


# --- 3. Altinn client delegations (myclients.read) ---------------------------------


def test_parse_delegated_clients_handles_nested_flat_dedup_and_drops_persons() -> None:
    entries: list[dict[str, Any]] = [
        # Nested Altinn 3 MyClientDto
        {
            "client": {
                "id": "uuid-1",
                "name": "Nordlys AS",
                "organizationIdentifier": "910 000 004",
                "unitType": "AS",
                "isDeleted": False,
            },
            "provider": {
                "name": "Regnskapskontor AS",
                "organizationIdentifier": "910000039",
            },
            "access": [
                {
                    "role": {"code": "REGN", "name": "Regnskapsfører"},
                    "packages": [
                        {"urn": "urn:altinn:accesspackage:regnskapsforer-med-signeringsrettighet"}
                    ],
                }
            ],
        },
        # Duplicate orgnr with an additional package (must merge, not duplicate)
        {
            "clientOrgNo": "910000004",
            "clientName": "Nordlys AS",
            "authorizedAccessPackages": ["merverdiavgift"],
            "authorizedRoles": ["REGN", "REVI"],
        },
        # Flat ClientDto
        {
            "clientOrganizationNumber": "910000012",
            "clientOrganizationName": "Flat Klient ENK",
            "unitType": "ENK",
            "providerName": "Byrå AS",
            "providerOrgNo": "910000020",
            "accessPackages": ["skatt-naering"],
        },
        # Deleted client (must be dropped)
        {
            "client": {
                "name": "Slettet AS",
                "organizationIdentifier": "910000047",
                "isDeleted": True,
            }
        },
        # Personal client with fødselsnummer and no orgnr (must be dropped)
        {
            "client": {
                "name": "Privat Person",
                "personIdentifier": PID,
                "organizationIdentifier": "",
            }
        },
    ]
    parsed = parse_delegated_clients(entries)
    assert [c.orgnr for c in parsed] == ["910000004", "910000012"]
    assert parsed[0].name == "Nordlys AS"
    assert parsed[0].provider_name == "Regnskapskontor AS"
    assert parsed[0].provider_orgnr == "910000039"
    assert parsed[0].access_packages == (
        "urn:altinn:accesspackage:regnskapsforer-med-signeringsrettighet",
        "merverdiavgift",
    )
    assert parsed[0].roles == ("REGN", "REVI")
    assert parsed[1].unit_type == "ENK"
    assert parsed[1].provider_name == "Byrå AS"


def test_fetch_my_clients_follows_same_origin_pagination_and_blocks_foreign_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "page=2" not in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [{"clientOrgNo": ORGNR_A, "clientName": "Side En AS"}],
                    "links": {
                        "next": (
                            "/accessmanagement/api/v1/enduser/clientdelegations/my/clients?page=2"
                        )
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [{"clientOrgNo": ORGNR_B, "clientName": "Side To AS"}],
                # Cross-origin link must be ignored so the bearer token is never forwarded away.
                "links": {"next": "https://evil.example/steal-token"},
            },
        )

    monkeypatch.setattr(
        delegations_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    clients = asyncio.run(fetch_my_clients("altinn-token"))
    assert [c.orgnr for c in clients] == [ORGNR_A, ORGNR_B]
    assert len(calls) == 2
    assert all("evil.example" not in u for u in calls)


def test_fetch_my_clients_raises_auth_error_naming_scope_on_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        delegations_module,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(403, text=""))
        ),
    )
    with pytest.raises(AltinnAuthError) as exc:
        asyncio.run(fetch_my_clients("altinn-token"))
    assert MYCLIENTS_SCOPE in str(exc.value)


class _StubIdPorten:
    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        del nonce, code_challenge, ui_locales, scope
        return f"https://test.idporten.no/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        return GovernmentLogin(
            access_token="government-token",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr="idporten-loa-high",
            subject="subject-klient",
            refresh_token=None,
        )


class _StubAltinnClients:
    def __init__(self) -> None:
        self.status = httpx.codes.OK
        self.altinn_token = jwt.encode(
            {"exp": int((utc_now() + timedelta(minutes=5)).timestamp())}, "x" * 32
        )
        self.tokens: list[str | None] = []
        self.payload: Any = {
            "data": [
                {
                    "client": {
                        "name": "Allerede I Myntos AS",
                        "organizationIdentifier": ORGNR_A,
                        "unitType": "AS",
                        "isDeleted": False,
                    },
                    "provider": {"name": "Byrå AS", "organizationIdentifier": ORGNR_D},
                    "access": [
                        {
                            "role": {"code": "REGN"},
                            "packages": [{"urn": "urn:altinn:accesspackage:merverdiavgift"}],
                        }
                    ],
                },
                {
                    "client": {
                        "name": "Andres Selskap AS",
                        "organizationIdentifier": ORGNR_B,
                        "unitType": "AS",
                        "isDeleted": False,
                    },
                    "access": [{"packages": [{"urn": "urn:altinn:accesspackage:skatt-naering"}]}],
                },
                {
                    "client": {
                        "name": "Privat Person",
                        "personIdentifier": PID,
                        "organizationIdentifier": "",
                    }
                },
            ]
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        self.tokens.append(auth.removeprefix("Bearer ") if auth else None)
        if "/authentication/api/v1/exchange/" in request.url.path:
            return httpx.Response(200, text=f'"{self.altinn_token}"')
        if request.url.path == "/accessmanagement/api/v1/enduser/clientdelegations/my/clients":
            if self.status != httpx.codes.OK:
                return httpx.Response(self.status, text="")
            return httpx.Response(200, json=self.payload)
        raise AssertionError(f"unexpected {request.method} {request.url}")


@pytest.fixture
def altinn_clients(monkeypatch: pytest.MonkeyPatch) -> Iterator[_StubAltinnClients]:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", KEY)
    monkeypatch.setenv(
        "IDPORTEN_SCOPES",
        f"altinn:accessmanagement/authorizedparties {MYCLIENTS_SCOPE}",
    )
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_endpoints, "get_client", _StubIdPorten)
    monkeypatch.setattr(skatt_endpoints, "is_configured", lambda *a, **k: True)
    stub = _StubAltinnClients()
    monkeypatch.setattr(
        delegations_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(stub)),
    )
    monkeypatch.setattr(
        tokens_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(stub)),
    )
    yield stub
    get_settings.cache_clear()


def _complete_idporten(client: TestClient) -> None:
    start = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
    assert start.status_code == 303, start.text
    state = str(start.headers["location"]).split("state=")[1]
    cb = client.get(
        f"/api/v1/skatt/idporten/callback?code=ok&state={state}",
        follow_redirects=False,
    )
    assert cb.status_code == 303, cb.text


def test_altinn_klienter_auth_and_error_states(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Unauthenticated -> 401
    assert client.get("/api/v1/skatt/altinn/klienter").status_code == 401

    # 2. Unconfigured ID-porten -> 503
    owner = register(client, email="unconf@firma.no")
    org_id = owner["memberships"][0]["organization_id"]
    cid = _create_company(client, org_id, orgnr=ORGNR_A, name="Test AS")["id"]
    assert client.get("/api/v1/skatt/altinn/klienter").status_code == 503

    # 3. Agent key -> 403 not_for_agent_keys
    hdr = agent_header(client, cid, scopes=("read",))
    client.cookies.clear()
    agent_resp = client.get("/api/v1/skatt/altinn/klienter", headers=hdr)
    assert agent_resp.status_code == 403
    assert agent_resp.json()["code"] == "not_for_agent_keys"


def test_altinn_klienter_requires_idporten_login_and_reports_missing_scope(
    client: TestClient,
    altinn_clients: _StubAltinnClients,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(client, email="scope@firma.no")

    # Without ID-porten login -> 409
    no_login = client.get("/api/v1/skatt/altinn/klienter")
    assert no_login.status_code == 409
    assert "ID-porten" in no_login.json()["detail"]

    _complete_idporten(client)

    # Deployment configured without myclients.read -> 502 client_delegations_scope_missing
    monkeypatch.setenv("IDPORTEN_SCOPES", "altinn:accessmanagement/authorizedparties")
    get_settings.cache_clear()
    missing_cfg = client.get("/api/v1/skatt/altinn/klienter")
    assert missing_cfg.status_code == 502
    assert missing_cfg.json()["code"] == "client_delegations_scope_missing"
    assert MYCLIENTS_SCOPE in missing_cfg.json()["detail"]

    # Deployment has scope configured, but Altinn still refuses (403) -> same structured code
    monkeypatch.setenv(
        "IDPORTEN_SCOPES",
        f"altinn:accessmanagement/authorizedparties {MYCLIENTS_SCOPE}",
    )
    get_settings.cache_clear()
    altinn_clients.status = httpx.codes.FORBIDDEN
    altinn_403 = client.get("/api/v1/skatt/altinn/klienter")
    assert altinn_403.status_code == 502
    assert altinn_403.json()["code"] == "client_delegations_scope_missing"
    assert MYCLIENTS_SCOPE in altinn_403.json()["detail"]


def test_altinn_klienter_matches_only_caller_memberships_and_preserves_idporten_login(
    client: TestClient, altinn_clients: _StubAltinnClients
) -> None:
    # Another user owns ORGNR_B in Myntos; that must NEVER mark already_in_myntos for our user.
    other = register(client, email="annen-bruker@firma.no")
    _create_company(
        client,
        other["memberships"][0]["organization_id"],
        orgnr=ORGNR_B,
        name="Andres Selskap AS",
    )

    # Our accountant owns ORGNR_A in Myntos.
    acc = register(client, email="regnskapsforer@firma.no")
    my_company = _create_company(
        client,
        acc["memberships"][0]["organization_id"],
        orgnr=ORGNR_A,
        name="Allerede I Myntos AS",
    )
    _complete_idporten(client)

    resp = client.get("/api/v1/skatt/altinn/klienter")
    assert resp.status_code == 200, resp.text
    # Personal client fødselsnummer must never reach the browser.
    assert PID not in resp.text
    assert "Privat Person" not in resp.text

    items = resp.json()
    assert len(items) == 2

    first, second = items
    assert first["orgnr"] == ORGNR_A
    assert first["already_in_myntos"] is True
    assert first["company_id"] == my_company["id"]
    assert first["provider_name"] == "Byrå AS"
    assert first["roles"] == ["REGN"]
    assert first["access_packages"] == ["urn:altinn:accesspackage:merverdiavgift"]

    assert second["orgnr"] == ORGNR_B
    assert second["already_in_myntos"] is False
    assert second["company_id"] is None
    assert second["access_packages"] == ["urn:altinn:accesspackage:skatt-naering"]

    # Person's ID-porten token was exchanged and the government login was NOT spent.
    assert altinn_clients.tokens == ["government-token", altinn_clients.altinn_token]
    assert client.get("/api/v1/skatt/status").json()["logged_in"] is True
    assert client.get("/api/v1/skatt/altinn/klienter").status_code == 200
