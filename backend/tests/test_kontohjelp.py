"""Tests for Kontohjelp ("Hvilken konto?"), Regnskapsordbok and route context help."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.kontohjelp import (
    GLOSSARY_BY_ID,
    GLOSSARY_TERMS,
    MAX_QUERY_LENGTH,
    ROUTE_HELP_BY_PATH,
    SCENARIOS,
    SCENARIOS_BY_ID,
    context_for_route,
    search_kontohjelp,
)
from myntos.domain.ledger.chart import EXTENDED_NS4102_ACCOUNTS, KNOWN_ACCOUNTS
from myntos.domain.server_errors.recorder import RECORDER
from myntos.saft import codes
from tests.conftest import PASSWORD, agent_header, join_company, register, write

REPO_ROOT = Path(__file__).resolve().parents[2]
HELP_DIR = REPO_ROOT / "docs" / "agents" / "help"
PAGES_DIR = REPO_ROOT / "frontend" / "src" / "pages"

ORGNR_AS = "910000012"
ORGNR_ENK = "915933149"


def _create_company(
    client: TestClient,
    session: dict[str, Any],
    *,
    orgnr: str,
    name: str,
    organisation_form: str = "AS",
    vat_registered: bool = False,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "organisation_form": organisation_form,
            "vat_registered": vat_registered,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Pure catalogue and invariant tests ----------------------------------------


def test_catalogue_size_and_uniqueness() -> None:
    assert len(SCENARIOS) >= 45
    assert len(SCENARIOS) == len(SCENARIOS_BY_ID)
    assert len(GLOSSARY_TERMS) >= 35
    assert len(GLOSSARY_TERMS) == len(GLOSSARY_BY_ID)


def test_every_scenario_account_exists_in_known_accounts() -> None:
    """Every recommended and alternative account must exist in chart.KNOWN_ACCOUNTS."""
    missing_recommended = [
        (s.id, s.recommended_account)
        for s in SCENARIOS
        if s.recommended_account not in KNOWN_ACCOUNTS
    ]
    missing_alternatives = [
        (s.id, alt)
        for s in SCENARIOS
        for alt in s.alternative_accounts
        if alt not in KNOWN_ACCOUNTS
    ]
    assert missing_recommended == []
    assert missing_alternatives == []


def test_every_extended_ns4102_account_has_valid_2026_saft_grouping() -> None:
    invalid = [
        (acc.number, acc.grouping_category, acc.grouping_code)
        for acc in EXTENDED_NS4102_ACCOUNTS
        if codes.is_valid_grouping(2026, acc.grouping_category, acc.grouping_code) is not True
    ]
    assert invalid == []


def test_every_route_help_article_and_app_path_exists() -> None:
    site_pages: set[str] = set()
    for page in PAGES_DIR.rglob("*.astro"):
        rel = page.relative_to(PAGES_DIR).with_suffix("")
        if any(part.startswith("[") for part in rel.parts):
            continue
        parts = [part for part in rel.parts if part != "index"]
        site_pages.add("/" + "".join(f"{part}/" for part in parts))

    missing_help_files = [
        (route, article.slug)
        for route, spec in ROUTE_HELP_BY_PATH.items()
        for article in spec.help_articles
        if not (HELP_DIR / f"{article.slug}.md").is_file()
    ]
    assert missing_help_files == []

    bad_app_paths = [(s.id, s.app_path) for s in SCENARIOS if s.app_path not in site_pages]
    bad_glossary_paths = [
        (g.id, g.related_path) for g in GLOSSARY_TERMS if g.related_path not in site_pages
    ]
    assert bad_app_paths == []
    assert bad_glossary_paths == []


# --- Search ranking, Norwegian folding and route context -----------------------


@pytest.mark.parametrize(
    ("query", "expected_top_id"),
    [
        ("overtidsmat", "overtidsmat"),
        ("programvare utland", "programvare-utland"),
        ("kundemiddag", "representasjon-kundemiddag"),
        ("kjorebok", "privat-bil-enk"),
        ("kjoerebok", "privat-bil-enk"),
        ("kjørebok", "privat-bil-enk"),
        ("stroem", "strom-oppvarming"),
        ("strom", "strom-oppvarming"),
        ("7770", "bankgebyr-kortgebyr"),
        ("tap pa fordring", "tap-pa-fordring"),
        ("mva oppgjor", "mva-oppgjor"),
        ("periodisering", "periodisering-forskudd"),
    ],
)
def test_search_ranking_for_norwegian_terms_ascii_fallbacks_and_account_numbers(
    query: str, expected_top_id: str
) -> None:
    result = search_kontohjelp(query)
    assert result.scenarios, f"No scenario matched {query!r}"
    assert result.scenarios[0].id == expected_top_id


def test_account_number_search_ranks_exact_account_first() -> None:
    result = search_kontohjelp("6810", category="konto")
    assert result.scenarios == ()
    assert result.glossary == ()
    assert result.accounts[0].number == "6810"


def test_glossary_search_matches_norwegian_and_ascii_terms() -> None:
    result = search_kontohjelp("aarsavslutning", category="ordbok")
    assert result.scenarios == ()
    assert result.accounts == ()
    assert any(term.id == "arsavslutning" for term in result.glossary)


def test_glossary_search_ranks_mva_threshold_entry_first() -> None:
    for query in ("mva-grensen", "mva grense", "registreringsgrense mva"):
        result = search_kontohjelp(query, category="ordbok")
        assert result.glossary, f"No glossary hit for {query!r}"
        assert result.glossary[0].id == "mva-grense"
        assert "50 000 kr" in result.glossary[0].short_definition
        assert "140 000 kr" in result.glossary[0].short_definition
        assert "250 000 kr" in result.glossary[0].short_definition


def test_as_vs_enk_filtering() -> None:
    enk_forskudd = search_kontohjelp("forskuddsskatt", organisation_form="ENK")
    assert [s.id for s in enk_forskudd.scenarios[:1]] == ["forskuddsskatt-enk"]
    assert all(s.applies_to in {"alle", "ENK"} for s in enk_forskudd.scenarios)

    as_forskudd = search_kontohjelp("forskuddsskatt", organisation_form="AS")
    assert [s.id for s in as_forskudd.scenarios[:1]] == ["forskuddsskatt-as"]
    assert all(s.applies_to in {"alle", "AS"} for s in as_forskudd.scenarios)

    as_hjemmekontor = search_kontohjelp("hjemmekontor", organisation_form="AS")
    assert [s.id for s in as_hjemmekontor.scenarios[:1]] == ["hjemmekontor-as"]


@pytest.mark.parametrize(
    ("route_path", "expected_matched", "expected_article_slug"),
    [
        ("/", "/", "overview/read-the-overview"),
        ("/kontantstrom", "/kontantstrom/", "payments/choose-what-a-payment-was-for"),
        ("/faktura/", "/faktura/", "invoices/issue-an-invoice"),
        ("/reise/?tab=utlegg", "/reise/", "travel/keep-a-kjorebok-for-enk"),
        ("/lonn/", "/lonn/", "payroll/run-monthly-payroll"),
        ("/mva/", "/mva/", "vat/send-the-vat-return"),
        (
            "/periodisering/",
            "/periodisering/",
            "opening-balance-and-year-end/spread-a-cost-or-income-over-months",
        ),
        ("/skattemelding/", "/skattemelding/", "tax-return/send-the-tax-return"),
        ("/kontohjelp/", "/kontohjelp/", "overview/use-kontohjelp-and-context-help"),
        ("/ukjent-underside/", "/", "overview/read-the-overview"),
    ],
)
def test_context_for_route_lookup(
    route_path: str, expected_matched: str, expected_article_slug: str
) -> None:
    bundle = context_for_route(route_path)
    assert bundle.matched_route == expected_matched
    assert bundle.page_title
    assert bundle.summary
    assert any(article.slug == expected_article_slug for article in bundle.help_articles)


# --- Public HTTP API -----------------------------------------------------------


def test_public_kontohjelp_endpoint_works_without_auth(client: TestClient) -> None:
    response = client.get(
        "/api/v1/kontohjelp",
        params={"q": "programvare utland", "side": "/kontantstrom/"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["company_id"] is None
    assert body["company_context"] is None
    assert body["scenarios"][0]["id"] == "programvare-utland"
    assert body["scenarios"][0]["recommended_account"] == "6810"
    assert body["route_context"]["matched_route"] == "/kontantstrom/"
    assert any(
        art["path"] == "/llms/help/payments/choose-what-a-payment-was-for.md"
        for art in body["route_context"]["help_articles"]
    )


def test_public_kontohjelp_supports_category_and_selskapsform_filters(client: TestClient) -> None:
    ordbok = client.get("/api/v1/kontohjelp", params={"q": "kreditnota", "kategori": "ordbok"})
    assert ordbok.status_code == 200
    data = ordbok.json()
    assert data["scenarios"] == []
    assert data["accounts"] == []
    assert data["glossary"][0]["id"] == "kreditnota"

    enk = client.get("/api/v1/kontohjelp", params={"q": "hjemmekontor", "selskapsform": "ENK"})
    assert enk.status_code == 200
    assert enk.json()["scenarios"][0]["id"] == "hjemmekontor-enk"


# --- Company-scoped HTTP API ---------------------------------------------------


def test_company_kontohjelp_enriches_custom_accounts_form_and_vat_status(
    client: TestClient,
) -> None:
    session = register(client)
    company = _create_company(
        client,
        session,
        orgnr=ORGNR_AS,
        name="Eksempel AS",
        organisation_form="AS",
        vat_registered=False,
    )

    # Add a custom account to the company's live kontoplan.
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/kontoplan",
        json={"number": "6825", "description": "Skyhosting for klienter"},
    )
    assert added.status_code == 201, added.text

    # Custom account appears in company-scoped search with is_custom=True.
    custom_res = client.get(
        f"/api/v1/companies/{company['id']}/kontohjelp",
        params={"q": "skyhosting", "kategori": "konto"},
    )
    assert custom_res.status_code == 200, custom_res.text
    custom_body = custom_res.json()
    assert custom_body["company_id"] == company["id"]
    assert custom_body["company_context"]["organisation_form"] == "AS"
    assert custom_body["company_context"]["vat_registered"] is False
    assert custom_body["accounts"][0]["number"] == "6825"
    assert custom_body["accounts"][0]["is_custom"] is True
    assert custom_body["accounts"][0]["in_company_chart"] is True

    # Unregistered AS gets vat_note_for_company and chart membership flags.
    saas_res = client.get(
        f"/api/v1/companies/{company['id']}/kontohjelp",
        params={"q": "programvare utland"},
    )
    assert saas_res.status_code == 200
    top = saas_res.json()["scenarios"][0]
    assert top["recommended_account"] == "6810"
    assert top["in_company_chart"] is True
    assert top["vat_note_for_company"] is not None

    # Non-seeded NS 4102 account (7360) is flagged as not yet in company chart.
    rep_res = client.get(
        f"/api/v1/companies/{company['id']}/kontohjelp",
        params={"q": "representasjon"},
    )
    assert rep_res.status_code == 200
    rep_top = rep_res.json()["scenarios"][0]
    assert rep_top["recommended_account"] == "7360"
    assert rep_top["in_company_chart"] is False


def test_company_kontohjelp_adapts_to_vat_registered_enk(client: TestClient) -> None:
    session = register(client)
    enk = _create_company(
        client,
        session,
        orgnr=ORGNR_ENK,
        name="Kari Nordmann ENK",
        organisation_form="ENK",
        vat_registered=True,
    )

    response = client.get(
        f"/api/v1/companies/{enk['id']}/kontohjelp",
        params={"q": "forskuddsskatt", "side": "/reise/"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["company_context"]["organisation_form"] == "ENK"
    assert body["company_context"]["vat_registered"] is True
    assert body["scenarios"][0]["id"] == "forskuddsskatt-enk"
    assert body["scenarios"][0]["vat_note_for_company"] is None
    # Route context scenarios on /reise/ are filtered for ENK (no AS-only diett/km-godtgjørelse).
    route_scenario_ids = {s["id"] for s in body["route_context"]["scenarios"]}
    assert "privat-bil-enk" in route_scenario_ids
    assert "diett-reisegodtgjorelse" not in route_scenario_ids


def test_company_kontohjelp_allows_revisor_viewer_and_agent_read_key(
    client: TestClient,
) -> None:
    session = register(client, "eier@example.no", full_name="Eier")
    company = _create_company(client, session, orgnr=ORGNR_AS, name="Tilgang AS")
    company_id = company["id"]

    # Read-only AI agent key can query company Kontohjelp.
    read_headers = agent_header(client, company_id, scopes=("read",))
    key_res = client.get(
        f"/api/v1/companies/{company_id}/kontohjelp",
        params={"q": "bankgebyr"},
        headers=read_headers,
    )
    assert key_res.status_code == 200, key_res.text
    assert key_res.json()["scenarios"][0]["recommended_account"] == "7770"

    # Revisor role has LEDGER_READ and can query company Kontohjelp.
    join_company(
        client, company_id, email="revisor@example.no", role="revisor", full_name="Revisor"
    )
    rev_res = client.get(
        f"/api/v1/companies/{company_id}/kontohjelp",
        params={"q": "7770"},
    )
    assert rev_res.status_code == 200, rev_res.text

    # Sign back in as owner to invite viewer, then test viewer access.
    write(client, "POST", "/api/v1/auth/logout")
    login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "eier@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    join_company(client, company_id, email="leser@example.no", role="viewer", full_name="Leser")
    viewer_res = client.get(
        f"/api/v1/companies/{company_id}/kontohjelp",
        params={"q": "overtidsmat"},
    )
    assert viewer_res.status_code == 200, viewer_res.text
    assert viewer_res.json()["scenarios"][0]["id"] == "overtidsmat"


def test_company_kontohjelp_requires_auth(client: TestClient) -> None:
    response = client.get("/api/v1/companies/1/kontohjelp")
    assert response.status_code == 401


def test_kontohjelp_handles_long_natural_language_questions_without_validation_error(
    client: TestClient,
) -> None:
    """Long natural-language help queries succeed with 200 and bound scoring work."""
    RECORDER.take()

    question = (
        "Hvordan bokfører jeg kjøp av programvare fra utlandet i et norsk AS når vi "
        "allerede er mva-registrert, og hvilken konto og mva-kode skal brukes for å få "
        "riktig omvendt avgiftsplikt på mva-meldingen?"
    )
    assert len(question) > 120

    public_res = client.get("/api/v1/kontohjelp", params={"q": question, "side": "/ki/"})
    assert public_res.status_code == 200, public_res.text
    public_body = public_res.json()
    assert public_body["query"] == question
    assert any(s["id"] == "programvare-utland" for s in public_body["scenarios"])

    # Queries beyond MAX_QUERY_LENGTH (up to the 4 000-char textarea limit) are
    # clamped cleanly inside search_kontohjelp instead of failing with HTTP 422.
    very_long = f"{question} " + ("ekstra ord " * 120)
    assert MAX_QUERY_LENGTH < len(very_long) <= 4000
    long_public = client.get("/api/v1/kontohjelp", params={"q": very_long})
    assert long_public.status_code == 200, long_public.text
    assert len(long_public.json()["query"]) <= MAX_QUERY_LENGTH
    assert RECORDER.take() == []

    session = register(client)
    company = _create_company(
        client,
        session,
        orgnr=ORGNR_AS,
        name="Sporsmal AS",
        organisation_form="AS",
        vat_registered=True,
    )
    RECORDER.take()  # Discard test-offline Brreg lookup logged during company creation.
    company_res = client.get(
        f"/api/v1/companies/{company['id']}/kontohjelp",
        params={"q": very_long, "side": "/ki/"},
    )
    assert company_res.status_code == 200, company_res.text
    assert len(company_res.json()["query"]) <= MAX_QUERY_LENGTH
    assert RECORDER.take() == []

    # True contract mismatches still return HTTP 422 and land in server errors.
    bad_category = client.get("/api/v1/kontohjelp", params={"kategori": "ugyldig"})
    assert bad_category.status_code == 422
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].exception == "fastapi.exceptions.RequestValidationError"

    absurd_query = client.get("/api/v1/kontohjelp", params={"q": "x" * 4001})
    assert absurd_query.status_code == 422
    recorded_long = RECORDER.take()
    assert len(recorded_long) == 1
    assert recorded_long[0].exception == "fastapi.exceptions.RequestValidationError"


def test_kontohjelp_english_and_cross_border_queries(client: TestClient) -> None:
    """English cross-border queries surface consultant, export, and reverse-charge guides."""
    uk_only = search_kontohjelp("UK")
    uk_scenario_ids = [s.id for s in uk_only.scenarios[:4]]
    assert "konsulent-utland" in uk_scenario_ids
    assert "eksport-utland" in uk_scenario_ids
    # 2-letter "UK" must not falsely prefix-match Norwegian "uker" inside feriepenger.
    assert all(g.id != "feriepenger" for g in uk_only.glossary)
    assert any(g.id == "omvendt-avgiftsplikt" for g in uk_only.glossary)

    freelance = search_kontohjelp("UK freelance consultants")
    assert freelance.scenarios[0].id == "konsulent-utland"
    assert freelance.scenarios[0].recommended_account == "6700"

    export_hits = search_kontohjelp("UK customers export GBP")
    assert export_hits.scenarios[0].id == "eksport-utland"
    assert export_hits.scenarios[0].recommended_account == "3120"

    rev_charge = search_kontohjelp("reverse charge VAT")
    assert any(s.id == "konsulent-utland" for s in rev_charge.scenarios[:3])
    assert any(s.id == "programvare-utland" for s in rev_charge.scenarios[:3])
    assert rev_charge.glossary[0].id == "omvendt-avgiftsplikt"

    # Public API endpoint exposes the same English search and curated cross-border article.
    res = client.get(
        "/api/v1/kontohjelp",
        params={"q": "invoicing from UK suppliers to Norway", "side": "/leverandorfaktura/"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert any(s["id"] == "konsulent-utland" for s in body["scenarios"][:3])
    route_articles = [a["slug"] for a in body["route_context"]["help_articles"]]
    assert "invoices/handle-cross-border-suppliers-and-customers" in route_articles

    faktura_ctx = context_for_route("/faktura/")
    assert any(s.id == "eksport-utland" for s in faktura_ctx.scenarios)
    assert any(
        a.slug == "invoices/handle-cross-border-suppliers-and-customers"
        for a in faktura_ctx.help_articles
    )
