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
        params={"aar": 2026},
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


def test_kontohjelp_opening_balance_forening_sparekonto_and_stop_words() -> None:
    """Norwegian opening-balance queries for associations find 2050 and ignore filler 'for'."""
    query = (
        "Hvordan føre startverdier i regnskapet for en forening som har både "
        "sparekonto og brukskonto"
    )
    res = search_kontohjelp(query)
    assert res.scenarios
    assert res.scenarios[0].id == "inngaende-balanse-oppstart"
    assert res.scenarios[0].recommended_account == "2050"
    assert res.scenarios[0].app_path == "/inngaende-balanse/"
    # Filler "for" must not pull in forskuddsskatt ahead of opening balance.
    assert "forskuddsskatt-enk" not in [s.id for s in res.scenarios[:3]]

    ib_ctx = context_for_route("/inngaende-balanse/")
    assert any(s.id == "inngaende-balanse-oppstart" for s in ib_ctx.scenarios)

    kp_ctx = context_for_route("/kontoplan/")
    assert any(
        a.slug == "chart-of-accounts/mark-an-account-as-a-bank-account"
        for a in kp_ctx.help_articles
    )


# --- 2026 statutory rates, new beginner scenarios and stop-word safety --------


def test_2026_statutory_rates_in_catalogue() -> None:
    """Verified 2026 statutory rates and legal references must stay accurate."""
    gaver_kunder = SCENARIOS_BY_ID["gaver-til-kunder"]
    assert "324 kr" in gaver_kunder.summary
    assert "316 kr" not in gaver_kunder.summary
    assert "100 kr inkl. mva" in gaver_kunder.summary
    assert "FSFIN § 6-21-5" in gaver_kunder.legal_ref

    rep = SCENARIOS_BY_ID["representasjon-kundemiddag"]
    assert "592 kr per person" in rep.summary
    assert "brennevin" in rep.summary
    assert "FSFIN § 6-21-2" in rep.legal_ref
    assert "bokføringsforskriften § 5-11" in rep.legal_ref
    assert "mval. § 8-3" in rep.legal_ref
    assert "kode 0" in rep.vat_rule

    hjemmekontor_enk = SCENARIOS_BY_ID["hjemmekontor-enk"]
    assert "2 240 kr" in hjemmekontor_enk.summary
    assert "2 250 kr" not in hjemmekontor_enk.summary
    assert "FSFIN § 6-13-2" in hjemmekontor_enk.legal_ref

    purring = SCENARIOS_BY_ID["purregebyr-forsinkelsesrente"]
    assert "38 kr" in purring.summary
    assert "750 kr" in purring.summary
    assert "420 kr" in purring.summary
    assert "460 kr" in purring.summary
    assert "430 kr" in purring.summary
    assert "12,50 %" in purring.summary
    assert "12,00 %" in purring.summary
    assert "12,25 %" in purring.summary
    assert "FOR-2026-12-17-2976" in purring.legal_ref

    overtid = SCENARIOS_BY_ID["overtidsmat"]
    assert "200 kr per døgn" in overtid.summary

    gaver_ansatte = SCENARIOS_BY_ID["gaver-til-ansatte"]
    assert "5 000 kr" in gaver_ansatte.summary
    assert "4 000 kr" in gaver_ansatte.summary
    assert "8 000 kr" in gaver_ansatte.summary

    tvangsmulkt = SCENARIOS_BY_ID["tvangsmulkt-og-forsinkelsesgebyr"]
    assert tvangsmulkt.recommended_account == "7798"
    assert tvangsmulkt.tax_deductible == "nei"
    assert tvangsmulkt.app_path == "/frister/"
    assert "1 380 kr" in tvangsmulkt.summary
    assert "1 345 kr" in tvangsmulkt.summary
    assert "1 380 kr" in tvangsmulkt.legal_ref
    assert "Skatteloven § 6-1" in tvangsmulkt.legal_ref

    sykepenger = SCENARIOS_BY_ID["sykepenger-arbeidsgiverperiode"]
    assert sykepenger.recommended_account == "1579"
    assert sykepenger.app_path == "/lonn/"
    assert "16 kalenderdagene" in sykepenger.summary
    assert "5000" in sykepenger.summary
    assert "inntektsmelding" in sykepenger.summary
    assert "6G" in sykepenger.summary
    assert "48 sykepengedagene" in sykepenger.summary

    sammensatt = SCENARIOS_BY_ID["sammensatt-bilag"]
    assert sammensatt.app_path == "/kontantstrom/"
    assert "2710" in sammensatt.summary
    assert "kode 14" in sammensatt.summary
    assert "4000" in sammensatt.summary
    assert "Utleggsgebyr" in sammensatt.summary


@pytest.mark.parametrize(
    ("query", "org_form", "expected_top_id"),
    [
        ("kjøpte fra kina", None, "vareimport-utland"),
        ("kjøpte fra aliexpress", None, "vareimport-utland"),
        ("temu omfortolling", None, "vareimport-utland"),
        ("kan jeg ta ut penger fra selskapet", "AS", "utbytte-as"),
        ("kan jeg ta ut penger fra selskapet", "ENK", "privatuttak-enk"),
        ("ta ut penger fra as", None, "utbytte-as"),
        ("aksjonærlån", "AS", "utbytte-as"),
        ("gjorde en feil kan jeg slette bilag", None, "reversere-rette-bilag"),
        ("gjorde en feil kan jeg slette bilag", "AS", "reversere-rette-bilag"),
        ("gjorde en feil kan jeg slette bilag", "ENK", "reversere-rette-bilag"),
        ("kjøpte verktøy", None, "pc-mobil-under-30000"),
        ("kjopte verktoy", None, "pc-mobil-under-30000"),
        ("sammensatt bilag", None, "sammensatt-bilag"),
        ("splitt betaling", None, "sammensatt-bilag"),
        ("ups utleggsgebyr utlegg mva", None, "sammensatt-bilag"),
        ("sykepenger", None, "sykepenger-arbeidsgiverperiode"),
        ("arbeidsgiverperiode", None, "sykepenger-arbeidsgiverperiode"),
        ("tvangsmulkt", None, "tvangsmulkt-og-forsinkelsesgebyr"),
        ("forsinkelsesgebyr", None, "tvangsmulkt-og-forsinkelsesgebyr"),
        ("levert årsregnskap for sent", None, "tvangsmulkt-og-forsinkelsesgebyr"),
        ("parkeringsbot", None, "boter-parkeringsbot"),
        ("purring inkasso", None, "purregebyr-forsinkelsesrente"),
    ],
)
def test_beginner_norwegian_queries_hit_expected_scenarios(
    query: str, org_form: str | None, expected_top_id: str
) -> None:
    result = search_kontohjelp(query, organisation_form=org_form)
    assert result.scenarios, f"No scenario matched {query!r} (org={org_form})"
    assert result.scenarios[0].id == expected_top_id


def test_beginner_search_avoids_stop_word_and_short_token_collisions() -> None:
    """Stop words and short tokens must not collide with unrelated scenarios."""
    # "kjøpte fra kina" must not pull in Frakt ved salg via "innkjøpte" or "fra".
    china = search_kontohjelp("kjøpte fra kina")
    assert [s.id for s in china.scenarios] == ["vareimport-utland"]

    # "kan jeg ta ut penger fra selskapet" in an AS must rank dividend/salary,
    # never Kilometergodtgjørelse.
    as_withdraw = search_kontohjelp("kan jeg ta ut penger fra selskapet", organisation_form="AS")
    assert as_withdraw.scenarios[0].id in {"utbytte-as", "lonn-feriepenger-aga-otp"}
    assert as_withdraw.scenarios[0].id != "km-godtgjorelse-ansatt"
    assert {"utbytte-as", "lonn-feriepenger-aga-otp"} == {s.id for s in as_withdraw.scenarios[:2]}

    # "aksjonær" must rank shareholder equity/dividend scenarios ahead of home office.
    aksjonaer = search_kontohjelp("aksjonær", organisation_form="AS")
    assert aksjonaer.scenarios[0].id in {"utbytte-as", "aksjekapital-innskudd"}
    assert aksjonaer.scenarios[0].id != "hjemmekontor-as"

    # Short token "lan"/"lån" must match whole words only (never "landbruk" or "utland").
    for loan_query in ("lån", "lan"):
        loan_res = search_kontohjelp(loan_query)
        loan_ids = [s.id for s in loan_res.scenarios]
        assert loan_ids[0] == "lan-avdrag-renter"
        assert "landbruk-melk-slakt-tilskudd" not in loan_ids
        assert "eksport-utland" not in loan_ids
        assert "vareimport-utland" not in loan_ids

    # Short token "fra" must not match "frakt" or "fradrag"; "ut" must not match "utland".
    fra_ids = [s.id for s in search_kontohjelp("fra").scenarios]
    assert "frakt-transport-salg" not in fra_ids
    ut_ids = [s.id for s in search_kontohjelp("ut").scenarios]
    assert "eksport-utland" not in ut_ids


@pytest.mark.parametrize(
    ("query", "org_form", "expected_top_id"),
    [
        ("split payment", None, "sammensatt-bilag"),
        ("sick pay", None, "sykepenger-arbeidsgiverperiode"),
        ("coercive fine", None, "tvangsmulkt-og-forsinkelsesgebyr"),
        ("late filing", None, "tvangsmulkt-og-forsinkelsesgebyr"),
        ("delete voucher", None, "reversere-rette-bilag"),
        ("reverse voucher", None, "reversere-rette-bilag"),
        ("bought from china", None, "vareimport-utland"),
        ("bought tools", None, "pc-mobil-under-30000"),
        ("shareholder loan", "AS", "utbytte-as"),
        ("take money out", "ENK", "privatuttak-enk"),
    ],
)
def test_english_beginner_synonyms_rank_expected_scenarios(
    query: str, org_form: str | None, expected_top_id: str
) -> None:
    result = search_kontohjelp(query, organisation_form=org_form)
    assert result.scenarios, f"No scenario matched {query!r}"
    assert result.scenarios[0].id == expected_top_id


def test_new_scenarios_are_wired_into_route_context() -> None:
    assert any(s.id == "sammensatt-bilag" for s in context_for_route("/kontantstrom/").scenarios)
    assert any(s.id == "reversere-rette-bilag" for s in context_for_route("/bilag/").scenarios)
    assert any(
        s.id == "sykepenger-arbeidsgiverperiode" for s in context_for_route("/lonn/").scenarios
    )
    assert any(
        s.id == "tvangsmulkt-og-forsinkelsesgebyr" for s in context_for_route("/frister/").scenarios
    )


def test_kontohjelp_diacritics_kraftfor_and_short_for_guard() -> None:
    """'kraftfôr' and 'kraftfor' stay whole and match farming; 'fôr' never collides with 'for'."""
    from myntos.domain.kontohjelp.search import tokenize_norwegian

    assert tokenize_norwegian("Hvor mye har vi brukt på kraftfôr?")[-1] == "kraftfôr"

    for query in ("kraftfôr", "kraftfor"):
        res = search_kontohjelp(query)
        assert res.scenarios, f"Expected scenario match for {query!r}"
        assert res.scenarios[0].id == "landbruk-melk-slakt-tilskudd"

    # Short 'fôr' must not fold to Norwegian preposition 'for' and pull in unrelated scenarios.
    short_for = search_kontohjelp("fôr")
    assert len(short_for.scenarios) <= 3
    assert "forskuddsskatt-enk" not in [s.id for s in short_for.scenarios]

    # 'fôret' must not fold to 'foret' and falsely prefix-match 'foretak'.
    foret = search_kontohjelp("fôret")
    assert all("enkeltpersonforetak" not in s.id for s in foret.scenarios)


def test_kontohjelp_inflected_loan_queries_rank_loan_scenario_first() -> None:
    """Inflected loan words ('lånt penger', 'lånet føres') must rank lan-avdrag-renter #1."""
    for query in (
        "lånet",
        "lånt penger",
        "Hvordan føres lånet som jeg tok opp for å kjøpe ut utstyret?",
        "borrowed money for equipment",
    ):
        res = search_kontohjelp(query, organisation_form="ENK")
        assert res.scenarios, f"Expected scenario match for {query!r}"
        assert res.scenarios[0].id == "lan-avdrag-renter", (
            f"Query {query!r} ranked {res.scenarios[0].id!r} instead of lan-avdrag-renter"
        )
        assert res.scenarios[0].recommended_account == "2220"
        alt_nums = {a.number for a in res.scenarios[0].alternative_accounts}
        assert {"8150", "2240", "2290", "2380"}.issubset(alt_nums)
