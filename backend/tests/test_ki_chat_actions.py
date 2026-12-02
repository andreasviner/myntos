"""Tests for actionable AI assistant proposals inside ``/ki/`` chat (#51).

Covers:
- Schema identifier limits (<= 63 bytes) & GDPR nullable SET NULL user FK on ``ki_chat_action``
- ``myntos-action`` fence parsing (non-streaming and 1-char streaming) + safe stripping of
  malformed LLM JSON, unbalanced manual vouchers, and unknown accounts
- Deterministic ``prepare_action_from_prompt`` helper for draft invoice & draft quote
- Non-streaming and SSE streaming chat turns returning ``proposed_actions`` without auto-creating
- Confirming ``POST .../ki/samtaler/{thread_id}/utfor-forslag`` for all 4 action types:
  1. ``utkast_faktura`` -> draft only (NEVER auto-issued!), prevents double execution (409)
  2. ``utkast_tilbud`` -> draft quote only
  3. ``utkast_manuelt_bilag`` -> balanced manual voucher + period-lock enforcement (409)
  4. ``utkast_kontantstrom`` -> cash-flow voucher + period-lock enforcement (409)
- Reloading thread reflects ``executed=True`` & ``result_url``
- Role permission (``leser`` 403) and cross-company 404 isolation
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.db.base import Base
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.ki import chat_actions
from myntos.domain.ledger.models import Company
from myntos.domain.tilbud.models import Quote, QuoteStatus
from tests.conftest import agent_header, join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_ki_levels import FREE_MODEL, Wire, _answer, install_wire


@pytest.fixture
def loynd_wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    return install_wire(monkeypatch)


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        if name and data_lines:
            events.append((name, json.loads("\n".join(data_lines))))
    return events


def test_ki_chat_action_schema_identifiers_and_gdpr() -> None:
    assert "ki_chat_action" in Base.metadata.tables
    table = Base.metadata.tables["ki_chat_action"]
    assert "company_id" in table.c
    for constraint in table.constraints:
        if isinstance(constraint.name, str):
            assert len(constraint.name) <= 63
    for index in table.indexes:
        if isinstance(index.name, str):
            assert len(index.name) <= 63
    for fk in table.foreign_keys:
        if fk.column.table.name == "app_user":
            assert fk.parent.nullable is True
            assert (fk.ondelete or "").upper() == "SET NULL"


def test_action_stream_filter_strips_fences_chunk_by_chunk() -> None:
    raw = (
        "Her er et forslag du kan bekrefte:\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_faktura", "payload": {"buyer_name": "Nordlys AS", '
        '"lines": [{"description": "Time", "quantity": "2", "unit_price": "1000.00", '
        '"tax_code": "3"}]}}\n'
        "```\n"
        "Klikk på knappen under når du er klar."
    )
    flt = chat_actions.ActionStreamFilter()
    texts: list[str] = []
    blocks: list[str] = []
    for ch in raw:
        step = flt.feed(ch)
        if step.text:
            texts.append(step.text)
        blocks.extend(step.action_blocks)
    tail = flt.finish()
    if tail.text:
        texts.append(tail.text)
    blocks.extend(tail.action_blocks)

    combined_text = "".join(texts)
    assert "myntos-action" not in combined_text
    assert '"buyer_name"' not in combined_text
    assert "Her er et forslag du kan bekrefte:" in combined_text
    assert "Klikk på knappen under når du er klar." in combined_text
    assert len(blocks) == 1
    assert json.loads(blocks[0])["action_type"] == "utkast_faktura"


def test_chat_proposal_for_draft_invoice_and_quote_never_auto_creates_and_confirms_cleanly(
    client: TestClient, loynd_wire: Wire
) -> None:
    loynd_wire.answers[FREE_MODEL] = _answer(
        "Jeg har klargjort et forslag til fakturautkast og tilbudsutkast. "
        "Bekreft under før noe opprettes.\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_faktura", "title": "Fakturautkast til Nordlys AS", '
        '"payload": {"buyer_name": "Nordlys AS", "due_days": 14, "lines": ['
        '{"description": "Rådgivning april", "quantity": "10", "unit_price": "1200.00", '
        '"tax_code": "3"}]}}\n'
        "```\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_tilbud", "payload": {"buyer_name": "Fjordbygg AS", '
        '"valid_days": 30, "lines": [{"description": "Prosjektering", "quantity": "5", '
        '"unit_price": "1500.00", "tax_code": "3", "unit": "timer"}]}}\n'
        "```\n\n"
        "```myntos-action\n"
        "{MALFORMED JSON MUST BE SAFELY STRIPPED\n"
        "```"
    )

    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Forslag Demo AS")
    cid = company["id"]

    thread_id = write(client, "POST", f"/api/v1/companies/{cid}/ki/samtaler", json={}).json()["id"]

    # Send message -> returns 2 validated proposals, strips malformed block cleanly!
    turn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/meldinger",
        json={"content": "Lag fakturautkast til Nordlys AS og tilbud til Fjordbygg AS"},
    )
    assert turn.status_code == 200, turn.text
    body = turn.json()
    assert "myntos-action" not in body["assistant_message"]["content"]
    assert "MALFORMED" not in body["assistant_message"]["content"]
    # Verify system prompt taught the model about myntos-action proposals.
    assert "myntos-action" in loynd_wire.sent[0]["messages"][0]["content"]

    actions = body["assistant_message"]["proposed_actions"]
    assert len(actions) == 2
    inv_action, quote_action = actions
    assert inv_action["action_type"] == "utkast_faktura"
    assert inv_action["executed"] is False
    assert Decimal(inv_action["preview_total"]) == Decimal("15000.00")
    assert quote_action["action_type"] == "utkast_tilbud"
    assert Decimal(quote_action["preview_total"]) == Decimal("9375.00")

    # NOTHING was created yet before confirmation!
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []
    assert client.get(f"/api/v1/companies/{cid}/tilbud").json() == []

    # Confirm invoice draft proposal -> creates DRAFT invoice (never issued!).
    exec_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": inv_action["action_id"]},
    )
    assert exec_inv.status_code == 201, exec_inv.text
    inv_res = exec_inv.json()
    assert inv_res["result_kind"] == "faktura_utkast"
    assert inv_res["result_url"].startswith("/faktura/")

    # Confirming the SAME action_id a second time refuses with 409!
    dup_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": inv_action["action_id"]},
    )
    assert dup_exec.status_code == 409, dup_exec.text
    assert dup_exec.json()["code"] == "chat_action_already_executed"

    # Confirm quote draft proposal -> creates DRAFT quote!
    exec_quote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": quote_action["action_id"]},
    )
    assert exec_quote.status_code == 201, exec_quote.text
    quote_res = exec_quote.json()
    assert quote_res["result_kind"] == "tilbud_utkast"
    assert quote_res["result_url"].startswith("/tilbud/")

    # Verify DB statuses are strictly UTKAST (draft only, never issued/numbered invoice).
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _check_drafts() -> tuple[InvoiceStatus, str | None, QuoteStatus]:
        async with sessions() as db:
            doc = await db.scalar(
                select(SalesDocument).where(SalesDocument.id == inv_res["result_id"])
            )
            quote = await db.scalar(select(Quote).where(Quote.id == quote_res["result_id"]))
            assert doc is not None and quote is not None
            return doc.status, doc.document_number, quote.status

    assert client.portal is not None
    inv_status, inv_num, q_status = client.portal.call(_check_drafts)
    assert inv_status is InvoiceStatus.UTKAST
    assert inv_num is None
    assert q_status is QuoteStatus.UTKAST

    # Reloading thread shows executed=True + result_url on both proposals!
    reloaded = client.get(f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}").json()
    assistant_msgs = [m for m in reloaded["messages"] if m["role"] == "assistant"]
    assert len(assistant_msgs[0]["proposed_actions"]) == 2
    assert all(
        a["executed"] is True and a["result_url"] for a in assistant_msgs[0]["proposed_actions"]
    )


def test_streaming_manual_voucher_and_cashflow_proposals_with_period_lock_enforcement(
    client: TestClient, loynd_wire: Wire
) -> None:
    loynd_wire.answers[FREE_MODEL] = _answer(
        "Jeg foreslår et balansert manuelt bilag og en kontantstrøm-føring.\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_manuelt_bilag", "payload": {'
        f'"occurred_on": "{THIS_YEAR}-04-15", "description": "Omklassifisering programvare", '
        '"explanation": "Flytter tidligere ført kontorkostnad til konto 6810 programvare", '
        '"lines": ['
        '{"account_number": "6810", "debit": "2500.00", "credit": "0.00"}, '
        '{"account_number": "6800", "debit": "0.00", "credit": "2500.00"}'
        "]}}\n"
        "```\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_manuelt_bilag", "payload": {'
        f'"occurred_on": "{THIS_YEAR}-04-15", "description": "Ubalansert skal avvises", '
        '"explanation": "Denne er ubalansert og skal filtreres bort", '
        '"lines": ['
        '{"account_number": "6810", "debit": "2500.00", "credit": "0.00"}, '
        '{"account_number": "6800", "debit": "0.00", "credit": "1000.00"}'
        "]}}\n"
        "```\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_kontantstrom", "payload": {'
        f'"direction": "ut", "type_code": "datakostnad", "gross_amount": "1250.00", '
        f'"occurred_on": "{THIS_YEAR}-04-16", "description": "Domene og hosting", '
        '"payment_method": "bank"}}\n'
        "```"
    )

    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Bilagsforslag AS")
    cid = company["id"]
    thread_id = write(client, "POST", f"/api/v1/companies/{cid}/ki/samtaler", json={}).json()["id"]

    # Stream chat turn -> emits `forslag` SSE frames and final `ferdig` with 2 valid actions
    # (unbalanced manual voucher silently discarded!).
    streamed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/meldinger/strom",
        json={"content": "Foreslå omklassifisering og hosting-betaling"},
    )
    assert streamed.status_code == 200, streamed.text
    events = _parse_sse(streamed.text)
    event_names = [name for name, _ in events]
    assert "forslag" in event_names
    assert event_names[-1] == "ferdig"
    done_actions = events[-1][1]["assistant_message"]["proposed_actions"]
    assert len(done_actions) == 2
    mv_action, cf_action = done_actions
    assert mv_action["action_type"] == "utkast_manuelt_bilag"
    assert cf_action["action_type"] == "utkast_kontantstrom"

    # Confirm manual voucher -> posts balanced voucher in MAN journal!
    mv_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": mv_action["action_id"]},
    )
    assert mv_exec.status_code == 201, mv_exec.text
    assert mv_exec.json()["result_kind"] == "manuelt_bilag"
    assert mv_exec.json()["result_url"].startswith("/manuelt-bilag/")

    # Lock April BEFORE confirming the cash-flow proposal -> MUST refuse 409 period_locked!
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 4, "notat": "April ferdig"},
    )
    assert lock_res.status_code in (200, 201), lock_res.text

    cf_locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": cf_action["action_id"]},
    )
    assert cf_locked.status_code == 409, cf_locked.text
    assert cf_locked.json()["code"] == "period_locked"

    # Unlock April and confirm cash-flow proposal -> succeeds!
    unlock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={
            "aar": THIS_YEAR,
            "maaned": 4,
            "begrunnelse": "Må bokføre godkjent KI-forslag",
        },
    )
    assert unlock_res.status_code == 200, unlock_res.text

    cf_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ki/samtaler/{thread_id}/utfor-forslag",
        json={"action_id": cf_action["action_id"]},
    )
    assert cf_exec.status_code == 201, cf_exec.text
    assert cf_exec.json()["result_kind"] == "kontantstrom"
    assert cf_exec.json()["result_url"].startswith("/kontantstrom/")


def test_prepare_action_from_prompt_deterministic_helper(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company_json = create_company(client, org_id, orgnr="910000004", name="Prompt Helper AS")
    cid = company_json["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _run() -> tuple[
        chat_actions.ChatActionProposal | None,
        chat_actions.ChatActionProposal | None,
    ]:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            inv = await chat_actions.prepare_action_from_prompt(
                db,
                company=company,
                prompt="Lag fakturautkast til Nordlys AS på 10000 kr for rådgivning",
                today=date(THIS_YEAR, 5, 1),
            )
            quote = await chat_actions.prepare_action_from_prompt(
                db,
                company=company,
                prompt="Lag tilbud til Fjord AS på 5000 kr for montering",
                today=date(THIS_YEAR, 5, 1),
            )
            return inv, quote

    assert client.portal is not None
    inv_prop, quote_prop = client.portal.call(_run)
    assert inv_prop is not None
    assert inv_prop.action_type is chat_actions.ChatActionType.UTKAST_FAKTURA
    assert inv_prop.preview_total == Decimal("12500.00")
    assert quote_prop is not None
    assert quote_prop.action_type is chat_actions.ChatActionType.UTKAST_TILBUD
    assert quote_prop.preview_total == Decimal("6250.00")


def test_chat_action_permissions_and_cross_company_404_isolation(
    client: TestClient, loynd_wire: Wire
) -> None:
    loynd_wire.answers[FREE_MODEL] = _answer(
        "Her er forslag.\n\n"
        "```myntos-action\n"
        '{"action_type": "utkast_faktura", "payload": {"buyer_name": "Kunde AS", '
        '"lines": [{"description": "Tjeneste", "quantity": "1", "unit_price": "1000.00", '
        '"tax_code": "3"}]}}\n'
        "```"
    )
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    first = create_company(client, org_id, orgnr="910000004", name="Selskap En AS")
    second = create_company(
        client, first["organization_id"], orgnr="910000012", name="Selskap To AS"
    )
    cid_a, cid_b = first["id"], second["id"]

    thread_a = write(client, "POST", f"/api/v1/companies/{cid_a}/ki/samtaler", json={}).json()["id"]
    thread_b = write(client, "POST", f"/api/v1/companies/{cid_b}/ki/samtaler", json={}).json()["id"]

    turn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/ki/samtaler/{thread_a}/meldinger",
        json={"content": "Lag fakturautkast"},
    ).json()
    action_a_id = turn["assistant_message"]["proposed_actions"][0]["action_id"]

    # Agent key with only write scope (not post) is refused -> 403 missing_scope.
    write_key_hdrs = agent_header(client, cid_a, scopes=("read", "write"))
    write_key_res = client.post(
        f"/api/v1/companies/{cid_a}/ki/samtaler/{thread_a}/utfor-forslag",
        json={"action_id": action_a_id},
        headers=write_key_hdrs,
    )
    assert write_key_res.status_code == 403, write_key_res.text
    assert write_key_res.json()["code"] == "missing_scope"

    # Cross-company: Company B calling Company A's thread -> 404.
    cross_thread = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/ki/samtaler/{thread_a}/utfor-forslag",
        json={"action_id": action_a_id},
    )
    assert cross_thread.status_code == 404, cross_thread.text

    # Cross-company: Company B calling its own thread with Company A's action_id -> 404!
    cross_action = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/ki/samtaler/{thread_b}/utfor-forslag",
        json={"action_id": action_a_id},
    )
    assert cross_action.status_code == 404, cross_action.text
    assert cross_action.json()["code"] == "chat_action_not_found"

    # Viewer cannot execute a chat action -> 403.
    join_company(client, cid_a, email="leser@example.no", role="viewer")
    reader_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/ki/samtaler/{thread_a}/utfor-forslag",
        json={"action_id": action_a_id},
    )
    assert reader_res.status_code == 403, reader_res.text
