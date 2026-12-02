"""Anonymous, PII-redacted AI question log: schema, redaction, centralized logging, and /drift/."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.operator import new_key
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.ki_questions import service as ki_question_service
from myntos.domain.ki_questions.models import KiQuestionLog, KiQuestionSurface
from myntos.domain.ki_questions.redact import redact_question, sanitize_route_href
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company
from tests.test_ki_levels import FREE_MODEL, Wire, _answer, install_wire
from tests.test_server_errors import _in_database

KI_QUESTIONS_URL = "/api/v1/drift/ki-sporsmal"


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def loynd_wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    return install_wire(monkeypatch)


def _as_op(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_the_table_has_no_column_that_could_name_anybody() -> None:
    """Every column on ki_question_log is listed here so adding company_id/user_id fails loudly."""
    table = KiQuestionLog.__table__
    assert set(table.columns.keys()) == {
        "id",
        "surface",
        "question",
        "outcome",
        "route_href",
        "ki_level",
        "ki_used",
        "language",
        "redacted",
        "created_at",
    }
    assert list(table.foreign_keys) == []


def test_redaction_strips_pii_and_amounts_while_keeping_accounting_intent() -> None:
    raw = (
        "Hei, jeg heter Kari Nordmann i Fjord Bygg AS. Send faktura til Solheim Drift AS "
        "(orgnr 912 345 678, NO912345678MVA) på 15 000,50 kr for konto 6800. "
        "Kontakt ola@solheim.no, tlf +47 912 34 567, bankkonto 1234.56.78901, "
        "IBAN NO9386011117947, fnr 01029012345, se https://solheim.no/faktura?id=99."
    )
    res = redact_question(
        raw,
        company_name="Fjord Bygg AS",
        user_name="Kari Nordmann",
        party_names=["Solheim Drift AS"],
    )
    assert res.redacted is True
    for secret in (
        "Kari Nordmann",
        "Fjord Bygg",
        "Solheim Drift",
        "912 345 678",
        "NO912345678MVA",
        "15 000,50",
        "ola@solheim.no",
        "912 34 567",
        "1234.56.78901",
        "NO9386011117947",
        "01029012345",
        "https://solheim.no",
    ):
        assert secret not in res.text, (secret, res.text)
    assert "[selskap]" in res.text
    assert "[navn]" in res.text
    assert "[motpart]" in res.text
    assert "[beløp]" in res.text
    assert "[epost]" in res.text
    assert "[kontonr]" in res.text
    assert "[lenke]" in res.text
    # 4-digit NS 4102 account numbers remain intact so the operator sees accounting intent.
    assert "6800" in res.text


def test_redaction_preserves_general_legal_form_phrases_and_dates() -> None:
    q = (
        "Kan jeg levere skattemelding for AS før 10. desember 2026 "
        "og sjekke konto 2740 på /frister/?"
    )
    res = redact_question(q, company_name="Nordlys Verksted AS", user_name="Per Hansen")
    assert res.redacted is False
    assert res.text == q

    unknown_company = "Send faktura til Ukjent Rørlegger AS på 2 500 kr"
    res2 = redact_question(unknown_company, company_name="Nordlys Verksted AS")
    assert res2.redacted is True
    assert "Ukjent Rørlegger AS" not in res2.text
    assert "[selskap]" in res2.text
    assert "[beløp]" in res2.text


def test_sanitize_route_href_allowlists_static_internal_paths_only() -> None:
    assert sanitize_route_href("/frister/") == "/frister/"
    assert sanitize_route_href("/tidligere-program/?fra=fiken") == "/tidligere-program/?fra=fiken"
    assert sanitize_route_href("/organisasjon/#selskap") == "/organisasjon/#selskap"
    assert sanitize_route_href("/companies/42/faktura/") is None
    assert sanitize_route_href("https://evil.example/") is None
    assert sanitize_route_href("//evil.example/") is None
    assert sanitize_route_href(None) is None


def test_centralized_kirequest_logging_captures_surfaces_and_exposes_only_to_operator(
    client: TestClient, loynd_wire: Wire, operator_key: str
) -> None:
    session = register(client, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Nordlys Regnskap AS")
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "kunde", "name": "Solheim Konsult AS", "orgnr": "910000012"},
    )
    assert party.status_code == 201

    # 1. Frontpage inline answer (direct question)
    loynd_wire.answers[FREE_MODEL] = _answer(
        "Neste frist er mva 10. desember. Se mer på [Frister](/frister/)."
    )
    r_front = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Er det noen frister for Nordlys Regnskap AS som kommer?"},
    )
    assert r_front.status_code == 200
    assert r_front.json()["kind"] == "inline_answer"

    # 2. KI chat + Help drawer (same chat route, distinguished by surface)
    thread_res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/samtaler",
        json={"title": "Test"},
    )
    assert thread_res.status_code == 201
    thread_id = thread_res.json()["id"]

    loynd_wire.answers[FREE_MODEL] = _answer("Konto 6800 brukes til kontorrekvisita.")
    r_chat = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/samtaler/{thread_id}/meldinger",
        json={
            "content": "Hvor fører Kari Nordmann faktura fra Solheim Konsult AS på 4 500 kr?",
            "surface": "chat",
        },
    )
    assert r_chat.status_code == 200

    r_help = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/samtaler/{thread_id}/meldinger",
        json={
            "content": "Hvordan bokfører jeg purregebyr?",
            "surface": "help",
            "current_page": "/faktura/",
        },
    )
    assert r_help.status_code == 200

    # 3. Faktura drafting (passes through KiRequest in faktura.py)
    loynd_wire.answers[FREE_MODEL] = _answer(
        "kunde: Solheim Konsult AS\n"
        "adresse: \n"
        "referanse: \n"
        "leveringsdato: \n"
        "leveringssted: \n"
        "forfall: \n"
        "Rådgivning | 5 | HUR | 1200 | 3"
    )
    r_faktura = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/forslag",
        json={"text": "Fakturer Solheim Konsult AS 6 000 kr for rådgivning til ola@solheim.no"},
    )
    assert r_faktura.status_code == 200

    # Session cookies and agent keys must NOT read /api/v1/drift/ki-sporsmal.
    assert client.get(KI_QUESTIONS_URL).status_code == 401
    assert (
        client.get(KI_QUESTIONS_URL, headers=agent_header(client, company["id"])).status_code == 401
    )

    # Operator reads all 4 redacted entries with counts & filters.
    op_res = client.get(KI_QUESTIONS_URL, headers=_as_op(operator_key))
    assert op_res.status_code == 200, op_res.text
    view = op_res.json()
    assert view["total_7d"] == 4
    assert view["total_30d"] == 4
    assert view["by_surface"] == {"frontpage": 1, "chat": 1, "help": 1, "faktura": 1}

    by_surface = {item["surface"]: item for item in view["items"]}
    assert set(by_surface) == {"frontpage", "chat", "help", "faktura"}

    # Confirm zero PII leaked into stored questions.
    serialized = json.dumps(view)
    for secret in ("Nordlys Regnskap", "Kari Nordmann", "Solheim Konsult", "ola@solheim.no"):
        assert secret not in serialized

    assert by_surface["frontpage"]["outcome"] == "inline_answer"
    assert by_surface["frontpage"]["route_href"] == "/frister/"
    assert by_surface["frontpage"]["redacted"] is True
    assert "[selskap]" in by_surface["frontpage"]["question"]

    assert by_surface["chat"]["outcome"] == "answered"
    assert by_surface["chat"]["redacted"] is True
    assert "[navn]" in by_surface["chat"]["question"]
    assert "[motpart]" in by_surface["chat"]["question"]
    assert "[beløp]" in by_surface["chat"]["question"]

    assert by_surface["help"]["outcome"] == "answered"
    assert by_surface["help"]["route_href"] == "/faktura/"
    assert by_surface["help"]["redacted"] is False

    assert by_surface["faktura"]["outcome"] == "draft"
    assert by_surface["faktura"]["redacted"] is True
    assert "[epost]" in by_surface["faktura"]["question"]

    # Filtering by surface and search term narrows items while preserving 7d/30d totals.
    filtered = client.get(
        KI_QUESTIONS_URL,
        params={"surface": "help", "q": "purregebyr"},
        headers=_as_op(operator_key),
    )
    assert filtered.status_code == 200
    f_body = filtered.json()
    assert f_body["total_30d"] == 4
    assert len(f_body["items"]) == 1
    assert f_body["items"][0]["surface"] == "help"


def test_frontpage_deterministic_fallback_is_also_logged(
    client: TestClient, operator_key: str
) -> None:
    """Even without an LLM, front-page prompts are logged centrally with ki_used=False."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Uten Modell AS")

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Er det noen frister som kommer?"},
    )
    assert res.status_code == 200
    assert res.json()["kind"] == "inline_answer"
    assert res.json()["ki_used"] is False

    op_res = client.get(KI_QUESTIONS_URL, headers=_as_op(operator_key))
    assert op_res.status_code == 200
    [item] = op_res.json()["items"]
    assert item["surface"] == "frontpage"
    assert item["outcome"] == "inline_answer"
    assert item["ki_used"] is False
    assert item["ki_level"] is None
    assert item["route_href"] == "/frister/"


def test_purge_removes_rows_older_than_30_days_and_keeps_recent(
    client: TestClient, database_url: str
) -> None:
    """Retention defaults to 30 days and daily purge removes older questions cleanly."""
    assert get_settings().ki_question_log_retention_days == 30

    async def seed_and_purge(db: AsyncSession) -> tuple[int, list[str]]:
        old_row = await ki_question_service.record(
            db,
            surface=KiQuestionSurface.FRONTPAGE,
            text="Gammelt spørsmål om frister?",
            outcome="inline_answer",
            ki_used=True,
        )
        new_row = await ki_question_service.record(
            db,
            surface=KiQuestionSurface.CHAT,
            text="Nytt spørsmål om mva?",
            outcome="answered",
            ki_used=True,
        )
        assert old_row is not None and new_row is not None
        await db.execute(
            update(KiQuestionLog)
            .where(KiQuestionLog.id == old_row.id)
            .values(created_at=utc_now() - timedelta(days=31))
        )
        await db.commit()

        deleted = await ki_question_service.purge(db, retention_days=30)
        await db.commit()
        summary = await ki_question_service.listing(db)
        return deleted, [item.question for item in summary.items]

    deleted_count, remaining = _in_database(database_url, seed_and_purge)
    assert deleted_count == 1
    assert remaining == ["Nytt spørsmål om mva?"]
