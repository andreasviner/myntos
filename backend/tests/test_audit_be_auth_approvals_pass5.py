"""Pass-5 deep-audit regression tests for ``be-auth-approvals``.

Covers every security and TOCTOU fix from Pass 5:
- ``approve()`` validates route openness, key scopes, and the caller's current
  role permissions BEFORE checking ``payload.files`` or computing live
  ``target_fingerprint`` values so demoted users (``viewer`` / ``ansatt``) and
  closed endpoints always receive HTTP 403 immediately and never leak target
  mutation state via HTTP 409 ``approval_target_changed``.
- ``_snap_card_transaction`` eager-loads the parent ``CorporateCard`` and
  hashes ``card_name``, ``liability_account``, and ``active`` so a post-hold
  ``PATCH /firmakort/kort/{card_id}`` (``key_write``) changing the GL liability
  account before ``POST /firmakort/transaksjoner/{tx_id}/bokfor`` triggers
  HTTP 409 ``approval_target_changed``.
- ``_snap_security`` hashes ``broker_account_number``, ``fritaksmetoden_eligible``,
  and ``country_code`` so a post-hold ``PATCH /verdipapirer/{security_id}``
  (``key_write``) changing the default broker/payment account before
  ``POST /verdipapirer/{security_id}/{kjop,salg,utbytte}`` triggers HTTP 409
  ``approval_target_changed``.
- ``snap_inntektsmelding_draft`` and ``snap_nav_lps_sync`` hash
  ``PayrollSettings.underenhet_orgnr`` (alongside ``company.orgnr``), and
  ``/godkjenning/`` renders Norwegian target descriptions for
  ``POST /fravaer/nav/{forespoersler,sykmeldinger}/hent`` so a post-hold
  ``PUT /lonn/innstillinger`` (``key_write``) mutating ``underenhet_orgnr``
  triggers HTTP 409 ``approval_target_changed``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
)
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus
from myntos.domain.lonn.models import Employee
from tests.conftest import PASSWORD, join_company, login_with_password, write
from tests.test_agent_approvals import _approve, _books

THIS_YEAR = utc_now().year
# Valid mod-11 Norwegian organisation numbers for PayrollSettings.underenhet_orgnr tests.
_ORGNR_A = "910000004"
_ORGNR_B = "974760673"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db[T](client: TestClient, coro_fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _sessions(client)

    async def _go() -> T:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _issue_write_ask_post_header(
    client: TestClient, company_id: int, *, name: str
) -> dict[str, str]:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": ["read", "write"], "approval_scopes": ["post"]},
    )
    assert made.status_code == 201, made.text
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def _issue_ask_write_post_header(
    client: TestClient, company_id: int, *, name: str
) -> dict[str, str]:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": ["read"], "approval_scopes": ["write", "post"]},
    )
    assert made.status_code == 201, made.text
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


# --- 1. Authorization runs BEFORE file & target_fingerprint checks -----------


def test_demoted_viewer_and_employee_get_403_before_fingerprint_or_file_checks(
    client: TestClient,
    database_url: str,
) -> None:
    """Demoted roles and closed routes must get 403 before 409 ``approval_target_changed``."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})

    # Create a customer and draft invoice with a real target_fingerprint.
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Nord AS", "orgnr": _ORGNR_B},
    )
    assert cust.status_code == 201, cust.text
    party_id = int(cust.json()["id"])

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party_id,
            "due_date": f"{THIS_YEAR}-12-15",
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    doc_id = int(draft.json()["id"])

    # Join Ola as member and hold two fingerprinted requests:
    # (a) POST /faktura/{doc_id}/utsted (post)
    # (b) PATCH /parties/{party_id} (write)
    join_company(client, cid, email="ola-p5@example.no", role="member")
    ola_hdr = _issue_ask_write_post_header(client, cid, name="Ola-P5")

    held_issue = client.post(
        f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted",
        headers=ola_hdr,
    )
    assert held_issue.status_code == 202, held_issue.text
    issue_approval_id = int(held_issue.json()["approval_id"])

    held_party = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Endret AS"},
        headers=ola_hdr,
    )
    assert held_party.status_code == 202, held_party.text
    party_approval_id = int(held_party.json()["approval_id"])

    # Confirm both stored non-null target fingerprints.
    async def _get_fps(db: AsyncSession) -> tuple[str | None, str | None]:
        a1 = await db.get(AgentApproval, issue_approval_id)
        a2 = await db.get(AgentApproval, party_approval_id)
        assert a1 is not None and a2 is not None
        return a1.target_fingerprint, a2.target_fingerprint

    fp1, fp2 = _run_db(client, _get_fps)
    assert fp1 is not None and len(fp1) == 64
    assert fp2 is not None and len(fp2) == 64

    # Owner mutates the draft invoice (causing fingerprint drift), then demotes Ola to viewer.
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    mutated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={
            "lines": [
                {
                    "description": "Endret etter opprettelse",
                    "quantity": "1",
                    "unit_price": "9999.00",
                    "tax_code": "0",
                }
            ]
        },
    )
    assert mutated.status_code == 200, mutated.text

    members = client.get(f"/api/v1/companies/{cid}/members").json()
    ola_uid = next(int(m["user_id"]) for m in members if m["email"] == "ola-p5@example.no")
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/members/{ola_uid}",
            json={"role": "viewer"},
        ).status_code
        == 200
    )

    # Demoted viewer must get 403 permission_denied, NOT 409 approval_target_changed (no oracle).
    assert login_with_password(client, "ola-p5@example.no", PASSWORD).status_code == 200
    r_viewer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{issue_approval_id}/godkjenn",
        json={"files": [99999]},
    )
    assert r_viewer.status_code == 403, r_viewer.text
    assert r_viewer.json()["code"] == "permission_denied"

    # Owner demotes Ola further to ansatt (lacks LEDGER_READ, still has AGENT_KEY_CREATE).
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/members/{ola_uid}",
            json={"role": "ansatt"},
        ).status_code
        == 200
    )

    # Demoted employee approving a fingerprinted books WRITE must get 403 permission_denied,
    # NOT 409 approval_target_changed (even though compute_target_fingerprint would return None).
    assert login_with_password(client, "ola-p5@example.no", PASSWORD).status_code == 200
    r_emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{party_approval_id}/godkjenn",
        json={"files": []},
    )
    assert r_emp.status_code == 403, r_emp.text
    assert r_emp.json()["code"] == "permission_denied"

    # Also verify a closed/unknown route fails with 403 not_for_agent_keys before 409 drift.
    assert login_with_password(client, "kari@example.no", PASSWORD).status_code == 200
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/members/{ola_uid}",
            json={"role": "member"},
        ).status_code
        == 200
    )
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_approval SET method = 'PATCH', path = :p WHERE id = :id"),
                {"p": f"/api/v1/companies/{cid}", "id": party_approval_id},
            )
    finally:
        engine.dispose()

    assert login_with_password(client, "ola-p5@example.no", PASSWORD).status_code == 200
    r_closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{party_approval_id}/godkjenn",
        json={"files": []},
    )
    assert r_closed.status_code == 403, r_closed.text
    assert r_closed.json()["code"] == "not_for_agent_keys"

    async def _check_pending(db: AsyncSession) -> list[AgentApprovalStatus]:
        rows = [
            await db.get(AgentApproval, issue_approval_id),
            await db.get(AgentApproval, party_approval_id),
        ]
        return [r.status for r in rows if r is not None]

    assert _run_db(client, _check_pending) == [
        AgentApprovalStatus.PENDING,
        AgentApprovalStatus.PENDING,
    ]


# --- 2. Corporate card transaction fingerprint includes parent CorporateCard -


def test_card_transaction_fingerprint_detects_parent_card_liability_account_edit(
    client: TestClient,
) -> None:
    """Mutating ``CorporateCard.liability_account`` via ``key_write`` invalidates tx booking."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="CardAgent")

    # Create a second liability account 2386 so PATCH can switch liability_account cleanly.
    add_liab = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "2386", "description": "Kredittkortgjeld 2"},
    )
    assert add_liab.status_code in (200, 201, 409), add_liab.text

    created_card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Eurocard Drift",
            "last_four": "4321",
            "holder_name": "Kari Nordmann",
            "liability_account": "2385",
        },
    )
    assert created_card.status_code == 201, created_card.text
    card_id = int(created_card.json()["id"])

    async def _seed_tx(db: AsyncSession) -> int:
        tx = CardTransaction(
            company_id=cid,
            card_id=card_id,
            tx_date=date(THIS_YEAR, 3, 15),
            merchant="Kontorrekvisita AS",
            description="Papir og toner",
            amount=Decimal("625.00"),
            currency="NOK",
            dedup_hash=f"p5-card-tx-{cid}-{card_id}",
            status=CardTxStatus.UAVSTEMT.value,
        )
        db.add(tx)
        await db.flush()
        return tx.id

    tx_id = _run_db(client, _seed_tx)

    held = client.post(
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_id}/bokfor",
        json={"expense_account": "6800", "tax_code": "0"},
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    # Agent with direct write scope mutates parent card's liability_account before human approves!
    patched = client.patch(
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}",
        json={"liability_account": "2386", "card_name": "Endret Kortnavn"},
        headers=hdr,
    )
    assert patched.status_code == 200, patched.text

    # Human card shows drift warning and approval is refused with 409 approval_target_changed.
    shown = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert shown.status_code == 200, shown.text
    assert any("Advarsel:" in line for line in shown.json()["target"])

    refused = _approve(client, cid, approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"


# --- 3. OwnedSecurity fingerprint includes broker_account_number & tax flags -


def test_security_fingerprint_detects_broker_account_and_fritaksmetoden_edits(
    client: TestClient,
) -> None:
    """Mutating ``OwnedSecurity.broker_account_number`` or tax flag invalidates ``/kjop``."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="SecAgent")

    # Add broker cash account 1960 so PATCH can switch broker_account_number cleanly.
    add_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1960", "description": "Meglerkonto"},
    )
    assert add_acct.status_code in (200, 201, 409), add_acct.text

    created_sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Equinor ASA",
            "country_code": "NO",
            "account_code": "1350",
            "broker_account_number": "1920",
            "fritaksmetoden_eligible": True,
        },
    )
    assert created_sec.status_code == 201, created_sec.text
    sec_id = int(created_sec.json()["id"])

    # Hold a purchase without explicit payment_account (defaults to sec.broker_account_number).
    held_buy = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-04-10",
            "quantity": "10",
            "gross_amount": "2500.00",
        },
        headers=hdr,
    )
    assert held_buy.status_code == 202, held_buy.text
    buy_approval_id = int(held_buy.json()["approval_id"])

    # Agent mutates broker_account_number via direct key_write before human approval.
    patched = client.patch(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
        json={"broker_account_number": "1960"},
        headers=hdr,
    )
    assert patched.status_code == 200, patched.text

    refused = _approve(client, cid, buy_approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # Also verify toggling fritaksmetoden_eligible alone flips the fingerprint.
    held_buy2 = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-04-11",
            "quantity": "5",
            "gross_amount": "1250.00",
        },
        headers=hdr,
    )
    assert held_buy2.status_code == 202, held_buy2.text
    buy_approval_id2 = int(held_buy2.json()["approval_id"])

    patched2 = client.patch(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
        json={"fritaksmetoden_eligible": False},
        headers=hdr,
    )
    assert patched2.status_code == 200, patched2.text

    refused2 = _approve(client, cid, buy_approval_id2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"


# --- 4. NAV Inntektsmelding & LPS sync detect underenhet_orgnr TOCTOU --------


def test_nav_inntektsmelding_and_lps_sync_detect_underenhet_orgnr_toctou(
    client: TestClient,
) -> None:
    """Mutating ``PayrollSettings.underenhet_orgnr`` via ``key_write`` invalidates NAV sends."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="NavAgent")

    # Configure initial underenhet_orgnr via payroll settings.
    init_settings = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={"underenhet_orgnr": _ORGNR_A},
    )
    assert init_settings.status_code == 200, init_settings.text

    # Seed an employee and an InntektsmeldingDraft directly in DB.
    async def _seed_draft(db: AsyncSession) -> int:
        emp = Employee(
            company_id=cid,
            full_name="Per Ansatt",
            fnr_encrypted=b"enc-dummy",
            fnr_hmac="hmac-p5-nav-1",
            fnr_masked="010190 *****",
        )
        db.add(emp)
        await db.flush()
        draft = InntektsmeldingDraft(
            company_id=cid,
            employee_id=emp.id,
            ytelse=InntektsmeldingYtelse.SYKEPENGER.value,
            first_absence_day=date(THIS_YEAR, 2, 1),
            calculated_monthly_income=Decimal("50000.00"),
            status=InntektsmeldingStatus.KLAR.value,
            nav_forespoersel_id="11111111-1111-4111-8111-111111111111",
            contact_name="Kari Nordmann",
            contact_phone="99887766",
        )
        db.add(draft)
        await db.flush()
        return draft.id

    draft_id = _run_db(client, _seed_draft)

    # Hold all three NAV LPS outbound routes.
    held_send = client.post(
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
        headers=hdr,
    )
    assert held_send.status_code == 202, held_send.text
    send_approval_id = int(held_send.json()["approval_id"])

    held_foresp = client.post(
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/hent",
        json={"api_families": ["sykepenger"], "fom": f"{THIS_YEAR}-01-01"},
        headers=hdr,
    )
    assert held_foresp.status_code == 202, held_foresp.text
    foresp_approval_id = int(held_foresp.json()["approval_id"])

    held_sykm = client.post(
        f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/hent",
        headers=hdr,
    )
    assert held_sykm.status_code == 202, held_sykm.text
    sykm_approval_id = int(held_sykm.json()["approval_id"])

    # Verify Norwegian target descriptions render effective underenhet_orgnr without em dashes.
    foresp_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{foresp_approval_id}").json()
    assert any(_ORGNR_A in line and "\u2014" not in line for line in foresp_card["target"])
    assert any("sykepenger" in line for line in foresp_card["target"])

    sykm_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{sykm_approval_id}").json()
    assert any(_ORGNR_A in line and "\u2014" not in line for line in sykm_card["target"])

    # Agent mutates underenhet_orgnr via direct key_write (PUT /lonn/innstillinger).
    mutated = client.put(
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={"underenhet_orgnr": _ORGNR_B},
        headers=hdr,
    )
    assert mutated.status_code == 200, mutated.text

    # Every waiting NAV approval must now be blocked with 409 approval_target_changed.
    for aid in (send_approval_id, foresp_approval_id, sykm_approval_id):
        res = _approve(client, cid, aid)
        assert res.status_code == 409, f"approval {aid}: {res.text}"
        assert res.json()["code"] == "approval_target_changed"
