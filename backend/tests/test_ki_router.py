"""Front-page KI intent router: LLM routing, prefill validation, fallback, and boundaries."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.ki import chat_context
from myntos.domain.ki import router as ki_router
from tests.conftest import insert_mva_filing, register, write
from tests.test_cashflow_api import create_company
from tests.test_ki_levels import FREE_MODEL, Wire, _answer, install_wire

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGES_DIR = REPO_ROOT / "frontend" / "src" / "pages"


@pytest.fixture
def loynd_wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    return install_wire(monkeypatch)


def _page_exists(href: str) -> bool:
    """Confirm that an internal allowlisted href resolves to a real Astro page file."""
    path_only = href.split("#", 1)[0].split("?", 1)[0].strip("/")
    if not path_only:
        return (PAGES_DIR / "index.astro").is_file()
    return (PAGES_DIR / f"{path_only}.astro").is_file() or (
        PAGES_DIR / path_only / "index.astro"
    ).is_file()


def test_every_allowlisted_route_points_to_an_existing_page() -> None:
    seen_ids: set[str] = set()
    for route in ki_router.APP_ROUTES:
        assert route.id not in seen_ids, f"duplicate route id {route.id}"
        seen_ids.add(route.id)
        assert route.href.startswith("/") and not route.href.startswith("//")
        assert _page_exists(route.href), f"route {route.id} points to missing page {route.href}"


def test_router_sends_analysis_and_graphs_to_ki_chat(client: TestClient, loynd_wire: Wire) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Nordlys Analyse AS")

    loynd_wire.answers[FREE_MODEL] = _answer(json.dumps({"kind": "ki_chat"}))
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Vis en graf over inntekter og kostnader i år"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "ki_chat"
    assert body["href"] == "/ki/"
    assert body["ki_used"] is True
    assert body["prompt"] == "Vis en graf over inntekter og kostnader i år"


def test_router_routes_invoice_request_to_faktura_fyll(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Fjord Bygg AS")

    loynd_wire.answers[FREE_MODEL] = _answer(json.dumps({"kind": "faktura_fyll"}))
    prompt = "Send faktura til Solheim AS på 15 000 kr for rådgivning"
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": prompt},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "faktura_fyll"
    assert body["href"] == "/faktura/"
    assert body["prompt"] == prompt
    assert body["ki_used"] is True


def test_router_hydrates_tilbud_prefill_with_customer_match(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Fjord Design AS")
    created_party = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "kunde", "name": "Nordlys Drift AS", "orgnr": "910000012"},
    )
    assert created_party.status_code == 201
    party_id = created_party.json()["id"]

    # First LLM call classifies intent as tilbud_fyll; second drafts the quote lines.
    replies = iter(
        [
            _answer(json.dumps({"kind": "tilbud_fyll", "quote_kind": "tilbud"})),
            _answer(
                "kunde: Nordlys Drift AS\n"
                "adresse: \n"
                "referanse: Ola\n"
                "leveringsdato: \n"
                "leveringssted: \n"
                "forfall: \n"
                "Montering | 10 | HUR | 1200 | 1"
            ),
        ]
    )

    def scripted(body: dict[str, Any]) -> Any:
        return next(replies)(body)

    loynd_wire.answers[FREE_MODEL] = scripted
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={
            "text": "Lag et tilbud til Nordlys Drift AS på 10 timer montering à 1200 kr, ref Ola"
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "tilbud_fyll"
    assert body["href"] == "/tilbud/"
    tilbud = body["tilbud"]
    assert tilbud["quote_kind"] == "tilbud"
    assert tilbud["party_id"] == party_id
    assert tilbud["buyer_reference"] == "Ola"
    assert len(tilbud["lines"]) == 1
    assert tilbud["lines"][0]["description"] == "Montering"
    assert tilbud["lines"][0]["unit_price"] == "1200"


def test_router_validates_kontantstrom_prefill_and_non_vat_company(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    # Not VAT-registered: tax_code must come back as "0", never "1".
    company = create_company(
        client, org_id, orgnr="910000004", name="Liten Praksis ENK", vat_registered=False
    )
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "leverandor", "name": "Telenor Norge AS"},
    )
    assert supplier.status_code == 201
    supplier_id = supplier.json()["id"]

    loynd_wire.answers[FREE_MODEL] = _answer(
        json.dumps(
            {
                "kind": "kontantstrom_fyll",
                "kontantstrom": {
                    "direction": "ut",
                    "description": "Mobilabonnement mars",
                    "gross_amount": "499,00",
                    "occurred_on": "2026-03-14",
                    "counterparty_name": "Telenor",
                    "type_code": "telefon_internett",
                },
            }
        )
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Betalte 499 kr til Telenor for mobilabonnement 14. mars"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "kontantstrom_fyll"
    assert body["href"] == "/kontantstrom/"
    cf = body["kontantstrom"]
    assert cf["direction"] == "ut"
    assert cf["gross_amount"] == "499.00"
    assert cf["occurred_on"] == "2026-03-14"
    assert cf["party_id"] == supplier_id
    assert cf["type_code"] == "telefon_internett"
    assert cf["tax_code"] == "0"


def test_router_validates_manuelt_bilag_accounts_and_rejects_unknown_routes(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Konto Test AS")

    loynd_wire.answers[FREE_MODEL] = _answer(
        json.dumps(
            {
                "kind": "manuelt_bilag_fyll",
                "manuelt_bilag": {
                    "occurred_on": "2026-11-30",
                    "description": "Ompostering programvare",
                    "explanation": "Flytter 2 500 kr fra 6800 til 6810",
                    "lines": [
                        {
                            "account_number": "6810",
                            "description": "Programvare",
                            "debit": "2500",
                            "credit": "0",
                        },
                        {
                            "account_number": "6800",
                            "description": "Kontor",
                            "debit": "0",
                            "credit": "2500",
                        },
                        # Nonexistent account must be stripped silently.
                        {
                            "account_number": "9999",
                            "description": "Ukjent",
                            "debit": "100",
                            "credit": "0",
                        },
                    ],
                },
            }
        )
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Flytt 2 500 kr fra konto 6800 til 6810"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "manuelt_bilag_fyll"
    assert body["href"] == "/manuelt-bilag/"
    lines = body["manuelt_bilag"]["lines"]
    assert [line["account_number"] for line in lines] == ["6810", "6800"]
    assert lines[0]["debit"] == "2500.00"
    assert lines[1]["credit"] == "2500.00"

    # Model hallucinating an external URL / bogus route_id must never escape allowlist.
    loynd_wire.answers[FREE_MODEL] = _answer(
        json.dumps({"kind": "navigate", "route_id": "https://evil.example/steal"})
    )
    safe = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Jeg vil levere mva-melding"},
    )
    assert safe.status_code == 200
    safe_body = safe.json()
    assert safe_body["href"] == "/mva/"
    assert safe_body["kind"] == "navigate"


def test_router_deterministic_fallback_without_model_and_ki_disabled_refusal(
    client: TestClient,
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Fallback Drift AS")

    # Without Løynd configured, deterministic routing still handles core intents cleanly
    # in both Norwegian and English.
    cases = [
        ("Vis en graf over kostnadene i år", "ki_chat", "/ki/"),
        ("Show me a graph of our expenses this year", "ki_chat", "/ki/"),
        ("Send faktura til Nordlys AS på 10 000 kr for design", "faktura_fyll", "/faktura/"),
        ("Send an invoice to Nordlys AS for 10 000 kr", "faktura_fyll", "/faktura/"),
        ("Lag en ny faktura", "navigate", "/faktura/?ny=1"),
        ("Levere mva-melding", "navigate", "/mva/"),
        ("Flytt regnskapet fra Fiken", "navigate", "/tidligere-program/?fra=fiken"),
        (
            "Betalte 750 kr for lunsj og kontorrekvisita i dag",
            "kontantstrom_fyll",
            "/kontantstrom/",
        ),
        ("Flytt 1 500 kr fra konto 6800 til 6810", "manuelt_bilag_fyll", "/manuelt-bilag/"),
    ]
    for text, expected_kind, expected_href in cases:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/ki/ruter",
            json={"text": text},
        )
        assert res.status_code == 200, text
        body = res.json()
        assert body["kind"] == expected_kind, (text, body)
        assert body["href"] == expected_href, (text, body)
        assert body["ki_used"] is False

    # Switching KI off refuses routing with 409 ki_turned_off.
    off = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}",
        json={"ki_enabled": False},
    )
    assert off.status_code == 200
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Levere mva-melding"},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "ki_turned_off"


def test_router_answers_deadline_question_inline_with_mva_payment_status(
    client: TestClient, loynd_wire: Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking about deadlines answers inline with paid MVA status and a /frister/ link."""
    monkeypatch.setattr(chat_context, "today_oslo", lambda: date(2026, 12, 2))
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Frist Sjekk AS")

    # File term 5 (Sep-Oct 2026, due 10. desember 2026) and post payment on 2740.
    insert_mva_filing(
        client,
        company["id"],
        year=2026,
        index=5,
        status="mottatt",
        fastsatt="12500.00",
    )
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/manuelt-bilag",
        json={
            "occurred_on": "2026-11-25",
            "description": "Betalt mva termin 5",
            "explanation": "Betaling av mva til Skatteetaten",
            "lines": [
                {"account_number": "2740", "debit": "12500.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "12500.00"},
            ],
        },
    )
    assert paid.status_code == 201, paid.text

    seen_prompts: list[str] = []

    def capture_and_reply(body: dict[str, Any]) -> Any:
        messages = body.get("messages", [])
        seen_prompts.append(messages[0]["content"] if messages else "")
        return _answer(
            "Ja, neste frist er mva-melding for 5. termin 10. desember, som du allerede har "
            "levert og betalt. Det neste du må tenke på er aksjonærregisteroppgaven 31. januar. "
            "Se oversikten på [Frister](/frister/)."
        )(body)

    loynd_wire.answers[FREE_MODEL] = capture_and_reply

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Er det noen frister som kommer?"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["kind"] == "inline_answer"
    assert body["ki_used"] is True
    assert body["ki_level"] == "free"
    assert body["href"] == "/frister/"
    assert "10. desember" in body["answer"]
    assert any(link["href"] == "/frister/" for link in body["links"])
    # System prompt grounded the LLM with live MVA settlement status and the next unfiled deadline.
    assert seen_prompts and "levert og betalt" in seen_prompts[0]
    assert "Neste du må tenke på" in seen_prompts[0]

    # Imperative navigation still navigates straight to /frister/.
    loynd_wire.answers[FREE_MODEL] = _answer(
        json.dumps({"kind": "navigate", "route_id": "frister"})
    )
    nav = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Åpne frister"},
    )
    assert nav.status_code == 200
    assert nav.json()["kind"] == "navigate"
    assert nav.json()["href"] == "/frister/"


def test_router_deterministic_deadline_answer_without_llm_shows_paid_mva_and_next_todo(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without Løynd configured, deadline questions still get an inline answer + /frister/ link."""
    monkeypatch.setattr(chat_context, "today_oslo", lambda: date(2026, 12, 2))
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Frist Offline AS")

    insert_mva_filing(
        client,
        company["id"],
        year=2026,
        index=5,
        status="mottatt",
        fastsatt="8000.00",
    )
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/manuelt-bilag",
        json={
            "occurred_on": "2026-11-28",
            "description": "Betalt mva termin 5",
            "explanation": "Betaling til Skatteetaten",
            "lines": [
                {"account_number": "2740", "debit": "8000.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "8000.00"},
            ],
        },
    )
    assert paid.status_code == 201, paid.text

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Er det noen frister som kommer?"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["kind"] == "inline_answer"
    assert body["ki_used"] is False
    assert body["href"] == "/frister/"
    assert "levert og betalt" in body["answer"]
    assert "10. desember" in body["answer"]
    assert "neste du bør tenke på" in body["answer"]
    assert "10. februar 2027" in body["answer"]
    assert "[Frister](/frister/)" in body["answer"]
    assert [link["href"] for link in body["links"]] == ["/frister/"]


def test_router_answers_invoice_question_inline_with_faktura_link(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Faktura Svar AS")

    loynd_wire.answers[FREE_MODEL] = _answer(
        "Du har ingen ubetalte fakturaer akkurat nå. Se alle på [Faktura](/faktura/)."
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter",
        json={"text": "Har jeg noen ubetalte fakturaer?"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "inline_answer"
    assert body["ki_used"] is True
    assert body["href"] == "/faktura/"
    assert any(link["href"] == "/faktura/" for link in body["links"])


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


def test_router_stream_general_deadline_skips_books_and_streams_thinking(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Frist Strøm AS")

    loynd_wire.answers[FREE_MODEL] = _answer(
        "Fristen for aksjonærregisteroppgaven (RF-1086) er 31. januar. "
        "Se mer på [Frister](/frister/).",
        reasoning="Generelt spørsmål om RF-1086-fristen: 31. januar.",
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter/strom",
        json={"text": "når er aksjonær oppgave fristen?", "level": "free"},
    )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    phases = [data["fase"] for name, data in events if name == "status"]
    assert phases == ["tenker"]
    assert "leser_regnskapet" not in phases

    thinking_text = "".join(data["tekst"] for name, data in events if name == "tenker")
    assert thinking_text == "Generelt spørsmål om RF-1086-fristen: 31. januar."
    delta_text = "".join(data["tekst"] for name, data in events if name == "delta")
    assert "31. januar" in delta_text

    done = next(data for name, data in events if name == "ferdig")
    assert done["kind"] == "inline_answer"
    assert done["reads_books"] is False
    assert done["thinking"] == "Generelt spørsmål om RF-1086-fristen: 31. januar."
    assert "31. januar" in done["answer"]

    system_msg = loynd_wire.sent[0]["messages"][0]["content"]
    assert "<regnskapsdata>" not in system_msg
    assert "<lovpalagte_frister>" in system_msg


def test_router_stream_books_question_emits_leser_regnskapet_then_tenker(
    client: TestClient, loynd_wire: Wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_context, "today_oslo", lambda: date(2026, 4, 2))
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Regnskap Strøm AS")

    loynd_wire.answers[FREE_MODEL] = _answer(
        "Neste frist er mva for termin 1 den 10. april. Se mer på [Frister](/frister/).",
        reasoning="Leser selskapets frister for april 2026.",
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter/strom",
        json={"text": "Er det noen frister som kommer?", "level": "free"},
    )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    phases = [data["fase"] for name, data in events if name == "status"]
    assert phases == ["leser_regnskapet", "tenker"]
    done = next(data for name, data in events if name == "ferdig")
    assert done["kind"] == "inline_answer"
    assert done["reads_books"] is True
    assert done["thinking"] == "Leser selskapets frister for april 2026."
    system_msg = loynd_wire.sent[0]["messages"][0]["content"]
    assert "<regnskapsdata>" in system_msg


def test_router_stream_non_inline_navigation_emits_ferdig(
    client: TestClient, loynd_wire: Wire
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Navigasjon Strøm AS")

    loynd_wire.answers[FREE_MODEL] = _answer(json.dumps({"kind": "navigate", "route": "mva"}))
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/ki/ruter/strom",
        json={"text": "Åpne mva-meldingen", "level": "free"},
    )
    assert res.status_code == 200, res.text
    events = _parse_sse(res.text)
    done = next(data for name, data in events if name == "ferdig")
    assert done["kind"] == "navigate"
    assert done["href"] == "/mva/"
    assert done["reads_books"] is False
