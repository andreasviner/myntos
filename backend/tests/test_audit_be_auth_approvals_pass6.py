"""Pass-6 deep-audit regression tests for ``be-auth-approvals``.

Covers every TOCTOU and approval-card target fix from Pass 6:
- ``_snap_event`` (``snap_commerce_event_live``) snapshots parent
  ``CommerceConnection`` accounting configuration (``config_json``, ``status``)
  plus ``CommerceEvent.canonical_payload``, ``event_kind``, and ``needs_review``
  so post-hold connector account/VAT edits or re-sync payload mutations before
  ``POST /koblinger/hendelser/{event_id}/bokfor`` trigger HTTP 409
  ``approval_target_changed``.
- ``_snap_connected_account`` (``snap_connected_account_live``) snapshots the
  linked ``CompanyBankAccount`` (``effective_ledger_account``, ``account``) and
  parent ``BankConsent`` (``consent_id``, ``status``, ``external_consent_id``)
  so post-hold GL bank account or consent changes before
  ``POST /betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser``
  trigger HTTP 409 ``approval_target_changed``.
- The final five outbound ``key_send`` pull/prefill routes
  (``POST /skattemelding/hent-fjoraret``, ``POST /aksjonaer/prefill``,
  ``POST /amelding/avstemming/hent``, ``POST /amelding/import-a07/hent``, and
  ``POST /utvidet/toll/hent-fra-altinn``) render clear Norwegian Bokmål
  «Gjelder» target descriptions (without em dashes) and compute deterministic
  TOCTOU target fingerprints over the mutable company records they overwrite or
  reconcile against.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.identity.models import AgentApproval
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.models import CompanyBankAccount
from tests.conftest import write
from tests.test_agent_approvals import _approve, _books

THIS_YEAR = utc_now().year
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


# --- 1. Commerce event booking detects parent connection config & payload drift ---


def test_commerce_event_booking_fingerprint_detects_connection_config_and_payload_toctou(
    client: TestClient,
) -> None:
    """Mutating ``CommerceConnection.config_json`` or ``canonical_payload`` blocks booking."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="KoblingAgent")

    async def _seed_event(db: AsyncSession) -> tuple[int, int]:
        conn = CommerceConnection(
            company_id=cid,
            public_id=f"pub-p6-{cid}",
            provider="shopify",
            display_name="Nettbutikk Nord",
            status="active",
            auth_mode="api_key",
            config_json={
                "default_income_account": "3000",
                "default_payout_account": "1920",
                "use_clearing_account": False,
            },
        )
        db.add(conn)
        await db.flush()
        ev = CommerceEvent(
            company_id=cid,
            connection_id=conn.id,
            provider="shopify",
            external_event_id=f"ext-p6-{cid}-1",
            event_kind="settlement",
            event_date=date(THIS_YEAR, 3, 20),
            reference="PO-1001",
            description="Shopify utbetaling",
            currency="NOK",
            gross_sales=Decimal("1250.00"),
            refunds=Decimal("0.00"),
            fees=Decimal("25.00"),
            net_amount=Decimal("1225.00"),
            canonical_payload={
                "sale_lines": [
                    {
                        "description": "Varesalg",
                        "gross_amount": "1250.00",
                        "vat_rate_pct": "25",
                        "suggested_tax_code": "3",
                    }
                ]
            },
            status="pending",
            needs_review=False,
        )
        db.add(ev)
        await db.flush()
        return conn.id, ev.id

    conn_id, event_id = _run_db(client, _seed_event)

    held1 = client.post(
        f"/api/v1/companies/{cid}/koblinger/hendelser/{event_id}/bokfor",
        json={},
        headers=hdr,
    )
    assert held1.status_code == 202, held1.text
    approval_id_1 = int(held1.json()["approval_id"])

    # Case A: Mutate parent connection's accounting config (switch income/clearing account).
    async def _mutate_config(db: AsyncSession) -> None:
        conn = await db.get(CommerceConnection, conn_id)
        assert conn is not None
        conn.config_json = {
            "default_income_account": "3100",
            "default_payout_account": "1920",
            "use_clearing_account": True,
        }
        await db.flush()

    _run_db(client, _mutate_config)

    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id_1}")
    assert card1.status_code == 200, card1.text
    assert any("Advarsel:" in line for line in card1.json()["target"])

    refused1 = _approve(client, cid, approval_id_1)
    assert refused1.status_code == 409, refused1.text
    assert refused1.json()["code"] == "approval_target_changed"

    # Case B: Hold a fresh approval, then mutate canonical_payload while keeping totals equal.
    held2 = client.post(
        f"/api/v1/companies/{cid}/koblinger/hendelser/{event_id}/bokfor",
        json={},
        headers=hdr,
    )
    assert held2.status_code == 202, held2.text
    approval_id_2 = int(held2.json()["approval_id"])

    async def _mutate_payload(db: AsyncSession) -> None:
        ev = await db.get(CommerceEvent, event_id)
        assert ev is not None
        ev.canonical_payload = {
            "sale_lines": [
                {
                    "description": "Avgiftsfritt salg",
                    "gross_amount": "1250.00",
                    "vat_rate_pct": "0",
                    "suggested_tax_code": "5",
                }
            ]
        }
        await db.flush()

    _run_db(client, _mutate_payload)

    refused2 = _approve(client, cid, approval_id_2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"


# --- 2. PSD2 connected account sync detects GL bank account & consent drift ---


def test_connected_account_sync_fingerprint_detects_gl_account_and_consent_toctou(
    client: TestClient,
) -> None:
    """Mutating linked ``CompanyBankAccount.ledger_account_number`` or consent blocks sync."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="Psd2Agent")

    async def _seed_psd2_account(db: AsyncSession) -> tuple[int, int, int]:
        ba = CompanyBankAccount(
            company_id=cid,
            account="12345678903",
            label="Driftskonto",
            ledger_account_number="1920",
            is_primary=False,
        )
        db.add(ba)
        await db.flush()
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            bank_account_id=ba.id,
            external_consent_id=f"cons-p6-{cid}",
            bank_name="DNB",
            status=BankConsentStatus.AKTIV.value,
            valid_days=180,
        )
        db.add(consent)
        await db.flush()
        acct = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider="ztl",
            external_account_id=f"ext-acct-p6-{cid}",
            name="Driftskonto DNB",
            bban="12345678903",
            currency="NOK",
        )
        db.add(acct)
        await db.flush()
        return ba.id, consent.id, acct.id

    ba_id, consent_id, conn_acct_id = _run_db(client, _seed_psd2_account)

    held1 = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{conn_acct_id}/synkroniser",
        json={},
        headers=hdr,
    )
    assert held1.status_code == 202, held1.text
    approval_id_1 = int(held1.json()["approval_id"])

    # Case A: Change the linked CompanyBankAccount's GL ledger account from 1920 to 1921.
    async def _mutate_gl(db: AsyncSession) -> None:
        ba = await db.get(CompanyBankAccount, ba_id)
        assert ba is not None
        ba.ledger_account_number = "1921"
        await db.flush()

    _run_db(client, _mutate_gl)

    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id_1}")
    assert card1.status_code == 200, card1.text
    assert any("Advarsel:" in line for line in card1.json()["target"])

    refused1 = _approve(client, cid, approval_id_1)
    assert refused1.status_code == 409, refused1.text
    assert refused1.json()["code"] == "approval_target_changed"

    # Case B: Hold a fresh approval, then expire the parent consent.
    held2 = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{conn_acct_id}/synkroniser",
        json={},
        headers=hdr,
    )
    assert held2.status_code == 202, held2.text
    approval_id_2 = int(held2.json()["approval_id"])

    async def _mutate_consent(db: AsyncSession) -> None:
        consent = await db.get(BankConsent, consent_id)
        assert consent is not None
        consent.status = BankConsentStatus.UTLOPT.value
        await db.flush()

    _run_db(client, _mutate_consent)

    refused2 = _approve(client, cid, approval_id_2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"


# --- 3. Final 5 outbound key_send routes: targets & TOCTOU fingerprints -------


def test_remaining_outbound_key_send_routes_have_targets_and_detect_toctou(
    client: TestClient,
) -> None:
    """All 5 remaining outbound ``key_send`` pull routes show targets and detect DB drift."""
    books = _books(client)
    cid = int(books["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    hdr = _issue_write_ask_post_header(client, cid, name="SendPullAgent")

    # (a) POST /skattemelding/hent-fjoraret
    held_skatt = client.post(
        f"/api/v1/companies/{cid}/skattemelding/hent-fjoraret",
        json={"aar": THIS_YEAR},
        headers=hdr,
    )
    assert held_skatt.status_code == 202, held_skatt.text
    skatt_aid = int(held_skatt.json()["approval_id"])
    skatt_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{skatt_aid}").json()
    assert any(
        str(THIS_YEAR - 1) in line and str(THIS_YEAR) in line and "\u2014" not in line
        for line in skatt_card["target"]
    )
    # Agent edits SkattemeldingGrunnlag via key_write before human approves.
    edit_grunnlag = client.put(
        f"/api/v1/companies/{cid}/skattemelding/fjoraret",
        json={"aar": THIS_YEAR, "fremfoert_underskudd": "15000.00"},
        headers=hdr,
    )
    assert edit_grunnlag.status_code == 200, edit_grunnlag.text
    res_skatt = _approve(client, cid, skatt_aid)
    assert res_skatt.status_code == 409, res_skatt.text
    assert res_skatt.json()["code"] == "approval_target_changed"

    # (b) POST /aksjonaer/prefill
    held_ak = client.post(
        f"/api/v1/companies/{cid}/aksjonaer/prefill",
        json={"aar": THIS_YEAR},
        headers=hdr,
    )
    assert held_ak.status_code == 202, held_ak.text
    ak_aid = int(held_ak.json()["approval_id"])
    ak_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{ak_aid}").json()
    assert any(
        "RF-1086" in line and str(THIS_YEAR) in line and "\u2014" not in line
        for line in ak_card["target"]
    )
    # Agent creates a share class via key_write before human approves.
    add_sc = client.post(
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "opening_year": THIS_YEAR - 1,
            "opening_shares": 1000,
            "opening_par_value": "30.00",
            "opening_share_capital": "30000.00",
        },
        headers=hdr,
    )
    assert add_sc.status_code == 201, add_sc.text
    res_ak = _approve(client, cid, ak_aid)
    assert res_ak.status_code == 409, res_ak.text
    assert res_ak.json()["code"] == "approval_target_changed"

    # (c) POST /amelding/avstemming/hent
    held_a07_rec = client.post(
        f"/api/v1/companies/{cid}/amelding/avstemming/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6},
        headers=hdr,
    )
    assert held_a07_rec.status_code == 202, held_a07_rec.text
    a07_rec_aid = int(held_a07_rec.json()["approval_id"])
    a07_rec_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{a07_rec_aid}").json()
    assert any(
        "A07" in line and str(THIS_YEAR) in line and "1 til 6" in line and "\u2014" not in line
        for line in a07_rec_card["target"]
    )

    async def _seed_amelding_sub(db: AsyncSession) -> None:
        db.add(
            AmeldingSubmission(
                company_id=cid,
                year=THIS_YEAR,
                month=2,
                period=f"{THIS_YEAR}-02",
                status=AmeldingStatus.ANNET_PROGRAM.value,
                idempotency_key=f"p6-a07-{cid}-2",
                opplysningspliktig_orgnr=_ORGNR_A,
                virksomhet_orgnr=_ORGNR_A,
            )
        )
        await db.flush()

    _run_db(client, _seed_amelding_sub)
    res_a07_rec = _approve(client, cid, a07_rec_aid)
    assert res_a07_rec.status_code == 409, res_a07_rec.text
    assert res_a07_rec.json()["code"] == "approval_target_changed"

    # (d) POST /amelding/import-a07/hent
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": _ORGNR_A},
        ).status_code
        == 200
    )
    held_a07_imp = client.post(
        f"/api/v1/companies/{cid}/amelding/import-a07/hent",
        json={"year": THIS_YEAR, "month_from": 1, "month_to": 6, "dry_run": False},
        headers=hdr,
    )
    assert held_a07_imp.status_code == 202, held_a07_imp.text
    a07_imp_aid = int(held_a07_imp.json()["approval_id"])
    a07_imp_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{a07_imp_aid}").json()
    assert any(
        "A07-import" in line
        and "importerer ansatte og arbeidsforhold" in line
        and "\u2014" not in line
        for line in a07_imp_card["target"]
    )
    # Agent mutates PayrollSettings.underenhet_orgnr via key_write before human approves.
    assert (
        client.put(
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={"underenhet_orgnr": _ORGNR_B},
            headers=hdr,
        ).status_code
        == 200
    )
    res_a07_imp = _approve(client, cid, a07_imp_aid)
    assert res_a07_imp.status_code == 409, res_a07_imp.text
    assert res_a07_imp.json()["code"] == "approval_target_changed"

    # (e) POST /utvidet/toll/hent-fra-altinn (both explicit payload and empty body)
    held_toll = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        json={"year": THIS_YEAR, "dry_run": False},
        headers=hdr,
    )
    assert held_toll.status_code == 202, held_toll.text
    toll_aid = int(held_toll.json()["approval_id"])
    toll_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{toll_aid}").json()
    assert any(
        "Tolldeklarasjoner (TVINN)" in line
        and f"år {THIS_YEAR}" in line
        and "importerer nye deklarasjoner" in line
        and "\u2014" not in line
        for line in toll_card["target"]
    )
    held_toll_empty = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn",
        headers=hdr,
    )
    assert held_toll_empty.status_code == 202, held_toll_empty.text
    toll_empty_aid = int(held_toll_empty.json()["approval_id"])
    toll_empty_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{toll_empty_aid}").json()
    assert any(
        "Tolldeklarasjoner (TVINN)" in line and "forhåndsvisning" in line
        for line in toll_empty_card["target"]
    )

    # Confirm all 5 stored non-null 64-char SHA-256 fingerprints.
    async def _all_fps(db: AsyncSession) -> list[str | None]:
        rows = list(
            await db.scalars(
                select(AgentApproval).where(
                    AgentApproval.id.in_(
                        [skatt_aid, ak_aid, a07_rec_aid, a07_imp_aid, toll_aid, toll_empty_aid]
                    )
                )
            )
        )
        return [r.target_fingerprint for r in rows]

    fps = _run_db(client, _all_fps)
    assert len(fps) == 6
    assert all(fp is not None and len(fp) == 64 for fp in fps)

    # Agent creates a customs declaration via key_write before human approves toll pull.
    add_decl = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TVINN-2026-0001",
            "declaration_date": f"{THIS_YEAR}-03-10",
            "supplier_name": "Nordic Parts GmbH",
            "currency": "NOK",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
            "freight_duty_nok": "0.00",
        },
        headers=hdr,
    )
    assert add_decl.status_code == 201, add_decl.text
    res_toll = _approve(client, cid, toll_aid)
    assert res_toll.status_code == 409, res_toll.text
    assert res_toll.json()["code"] == "approval_target_changed"
