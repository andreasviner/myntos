"""Tests for Altinn / Skatteetaten MVA return auto-sync and XML import.

Covers:
- Skatteetaten ``skatteetaten:mvamelding`` client (``mva_lookup.fetch_filed_mva_melding``)
  for XML, JSON, 404, upstream error, and opt-in configuration gating.
- Safe ``mvaMeldingDto`` XML parsing (namespaced & plain XML, all supported period
  lengths, strict ``orgnr`` check, XXE/DTD refusal, malformed/empty refusal).
- Line-by-line comparison per ``(mva_kode, spesifikasjon)`` against Myntos's ledger
  (exact matches and per-code discrepancies).
- ``POST /api/v1/companies/{id}/mva/hent-fra-altinn``:
  - dry-run preview and apply with Skatteetaten status + filed return fetch;
  - idempotency (never double-marks or overwrites Myntos filings);
  - Altinn Dialogporten fallback with defense-in-depth party/year/status filtering;
  - graceful notice when no remote source is configured.
- ``POST /api/v1/companies/{id}/mva/importer-xml``:
  - dry-run preview & apply recording ``annet_program`` with exact filed amount;
  - refusal on wrong ``orgnr`` (422), XXE payload (422), already-filed term (409),
    and already-marked term (409).
- Strict company isolation (404 cross-company) and permission checks (403 for Leser).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from myntos.api.v1 import mva as mva_api
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.session import get_session
from myntos.domain.altinn import dialoger
from myntos.domain.mva import altinn_import
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import MeldingNotBuildableError
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.integrations.altinn.dialogporten import DialogSummary
from myntos.integrations.skatteetaten import mva_lookup
from tests.conftest import join_company, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "mva"
LAST_YEAR = utc_now().year - 1
ORGNR = "910000004"
OTHER_ORGNR = "915933149"


def _create_company(
    client: TestClient,
    *,
    email: str = "mva-import@example.no",
    orgnr: str = ORGNR,
    name: str = "Fjordhandel AS",
    vat_registered: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": LAST_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert response.status_code == 201, response.text
    return session, response.json()


def _book(
    client: TestClient,
    company_id: int,
    type_code: str,
    gross: str,
    *,
    on: date,
    tax_code: str | None = None,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": on.isoformat(),
            "gross_amount": gross,
            "description": f"{type_code} {on.isoformat()}",
            "tax_code": tax_code,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _sample_melding_xml(
    *,
    orgnr: str = ORGNR,
    year: int = LAST_YEAR,
    period_tag: str = "skattleggingsperiodeToMaaneder",
    period_value: str = "januar-februar",
    category: str = "alminnelig",
    fastsatt: str = "3000",
    lines: list[tuple[str, str | None, str | None, str, str | None]] | None = None,
    namespaced: bool = True,
    filed_at: str | None = None,
    reference: str = "REF-ALTINN-1",
) -> bytes:
    """Build a realistic Skatteetaten ``mvaMeldingDto`` XML document."""
    ns_attr = f' xmlns="{melding_module.MELDING_NAMESPACE}"' if namespaced else ""
    if lines is None:
        lines = [
            ("3", "20000", "25", "5000", None),
            ("1", None, None, "-2000", None),
        ]
    line_xml_parts: list[str] = []
    for code, grunnlag, sats, mva, spes in lines:
        parts = [f"<mvaKode>{code}</mvaKode>"]
        if spes is not None:
            parts.append(f"<spesifikasjon>{spes}</spesifikasjon>")
        if grunnlag is not None:
            parts.append(f"<grunnlag>{grunnlag}</grunnlag>")
        if sats is not None:
            parts.append(f"<sats>{sats}</sats>")
        parts.append(f"<merverdiavgift>{mva}</merverdiavgift>")
        line_xml_parts.append(
            "<mvaSpesifikasjonslinje>" + "".join(parts) + "</mvaSpesifikasjonslinje>"
        )

    ts_xml = f"<innsendingstidspunkt>{filed_at}</innsendingstidspunkt>" if filed_at else ""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<mvaMeldingDto{ns_attr}>"
        f"<innsending><regnskapssystemsreferanse>{reference}</regnskapssystemsreferanse>{ts_xml}</innsending>"
        "<skattegrunnlagOgBeregnetSkatt>"
        f"<skattleggingsperiode><periode><{period_tag}>{period_value}</{period_tag}></periode>"
        f"<aar>{year}</aar></skattleggingsperiode>"
        f"<fastsattMerverdiavgift>{fastsatt}</fastsattMerverdiavgift>"
        f"{''.join(line_xml_parts)}"
        "</skattegrunnlagOgBeregnetSkatt>"
        f"<skattepliktig><organisasjonsnummer>{orgnr}</organisasjonsnummer></skattepliktig>"
        f"<meldingskategori>{category}</meldingskategori>"
        "</mvaMeldingDto>"
    )
    return xml.encode("utf-8")


# --- 1. Skatteetaten skatteetaten:mvamelding client tests -------------------------


@pytest.mark.asyncio
async def test_fetch_filed_mva_melding_xml_json_404_and_config_gating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_cfg = Settings(
        maskinporten_client_id="client-1",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes="altinn:instances.read",
        skatteetaten_api_base_url="https://api.skatteetaten.no",
    )
    assert mva_lookup.is_melding_fetch_configured(base_cfg) is False

    enabled_cfg = Settings(
        maskinporten_client_id="client-1",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes=f"altinn:instances.read {mva_lookup.MELDING_SCOPE}",
        skatteetaten_api_base_url="https://api.skatteetaten.no",
    )
    assert mva_lookup.is_melding_fetch_configured(enabled_cfg) is True

    xml_body = _sample_melding_xml(
        year=LAST_YEAR,
        period_value="januar-februar",
        fastsatt="3000",
        filed_at=f"{LAST_YEAR}-04-08T10:15:00Z",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer mp-token"
        assert ORGNR in request.url.path
        periode = request.url.params.get("periode")
        if periode == "januar-februar":
            return httpx.Response(
                200, content=xml_body, headers={"Content-Type": "application/xml"}
            )
        if periode == "mars-april":
            return httpx.Response(
                200,
                json={
                    "skattepliktig": {"organisasjonsnummer": ORGNR},
                    "meldingskategori": "alminnelig",
                    "innsending": {
                        "regnskapssystemsreferanse": "JSON-REF-2",
                        "innsendingstidspunkt": f"{LAST_YEAR}-06-09T09:00:00Z",
                    },
                    "skattegrunnlagOgBeregnetSkatt": {
                        "skattleggingsperiode": {
                            "aar": LAST_YEAR,
                            "periode": {"skattleggingsperiodeToMaaneder": "mars-april"},
                        },
                        "fastsattMerverdiavgift": "7500",
                        "mvaSpesifikasjonslinje": [
                            {
                                "mvaKode": "3",
                                "grunnlag": "30000",
                                "sats": "25",
                                "merverdiavgift": "7500",
                            }
                        ],
                    },
                },
            )
        if periode == "mai-juni":
            return httpx.Response(404)
        return httpx.Response(500, json={"kode": "ERR", "melding": "Feil"})

    monkeypatch.setattr(
        mva_lookup, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    xml_res = await mva_lookup.fetch_filed_mva_melding(
        "mp-token",
        orgnr=ORGNR,
        year=LAST_YEAR,
        termin=1,
        period_type="toMaaneder",
        settings=enabled_cfg,
    )
    assert xml_res is not None
    assert xml_res.orgnr == ORGNR
    assert xml_res.termin == 1
    assert xml_res.fastsatt_merverdiavgift == Decimal("3000.00")
    assert xml_res.filed_on == date(LAST_YEAR, 4, 8)
    assert xml_res.reference == "REF-ALTINN-1"
    assert len(xml_res.lines) == 2

    json_res = await mva_lookup.fetch_filed_mva_melding(
        "mp-token",
        orgnr=ORGNR,
        year=LAST_YEAR,
        termin=2,
        period_type="toMaaneder",
        settings=enabled_cfg,
    )
    assert json_res is not None
    assert json_res.termin == 2
    assert json_res.fastsatt_merverdiavgift == Decimal("7500.00")
    assert json_res.filed_on == date(LAST_YEAR, 6, 9)
    assert json_res.reference == "JSON-REF-2"

    missing = await mva_lookup.fetch_filed_mva_melding(
        "mp-token",
        orgnr=ORGNR,
        year=LAST_YEAR,
        termin=3,
        period_type="toMaaneder",
        settings=enabled_cfg,
    )
    assert missing is None

    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError):
        await mva_lookup.fetch_filed_mva_melding(
            "mp-token",
            orgnr=ORGNR,
            year=LAST_YEAR,
            termin=4,
            period_type="toMaaneder",
            settings=enabled_cfg,
        )


# --- 2. Pure XML parser tests (namespaced, plain, official fixture, XXE, orgnr) ---


def test_parse_mva_melding_xml_handles_official_fixture_and_plain_xml() -> None:
    fixture_bytes = (FIXTURES / "eksempelMedAlleTilfeller.xml").read_bytes()
    parsed = altinn_import.parse_mva_melding_xml(fixture_bytes, expected_orgnr="913238254")
    assert parsed.orgnr == "913238254"
    assert parsed.year == 2021
    assert parsed.termin == 2
    assert parsed.period_type == "toMaaneder"
    assert parsed.category == "alminnelig"
    assert parsed.fastsatt_merverdiavgift == Decimal("77511.00")
    assert len(parsed.lines) > 10
    # Spesifikasjon + merknad preserved
    tilbake = [
        ln for ln in parsed.lines if ln.spesifikasjon == "tilbakeføringAvInngåendeMerverdiavgift"
    ]
    assert len(tilbake) == 1
    assert tilbake[0].merknad == "personkjøretøy"

    # Unqualified XML with quarterly period
    plain_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=2025,
        period_tag="skattleggingsperiodeKvartal",
        period_value="april-juni",
        category="omvendtAvgiftsplikt",
        fastsatt="2500",
        lines=[("86", "10000", "25", "2500", None)],
        namespaced=False,
    )
    plain = altinn_import.parse_mva_melding_xml(plain_xml, expected_orgnr=ORGNR)
    assert plain.period_type == "treMaaneder"
    assert plain.termin == 2
    assert plain.category == "omvendtAvgiftsplikt"
    assert plain.fastsatt_merverdiavgift == Decimal("2500.00")

    # Wrong orgnr refused
    with pytest.raises(MeldingNotBuildableError, match="organisasjonsnummer"):
        altinn_import.parse_mva_melding_xml(plain_xml, expected_orgnr=OTHER_ORGNR)

    # XXE refused
    xxe = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE mvaMeldingDto [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<mvaMeldingDto><skattegrunnlagOgBeregnetSkatt>&xxe;</skattegrunnlagOgBeregnetSkatt></mvaMeldingDto>"
    )
    with pytest.raises(MeldingNotBuildableError):
        altinn_import.parse_mva_melding_xml(xxe, expected_orgnr=ORGNR)


# --- 3. Live Altinn / Skatteetaten sync tests -------------------------------------


def test_altinn_sync_dry_run_apply_and_idempotency(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, company = _create_company(client, email="sync-live@example.no")
    cid = company["id"]

    # Book sales & purchases in T1 (net 3000 kr owed) and T2 (net 5000 kr owed).
    _book(client, cid, "salg_hoy_sats", "25000.00", on=date(LAST_YEAR, 1, 20))
    _book(client, cid, "varekjop", "10000.00", on=date(LAST_YEAR, 2, 5))
    _book(client, cid, "salg_hoy_sats", "25000.00", on=date(LAST_YEAR, 3, 15))

    t1_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="januar-februar",
        fastsatt="3000",
        filed_at=f"{LAST_YEAR}-04-05T12:00:00Z",
        reference="SKD-T1",
    )
    t2_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="mars-april",
        fastsatt="4500",  # 500 kr difference vs ledger's 5000 kr!
        lines=[("3", "18000", "25", "4500", None)],
        filed_at=f"{LAST_YEAR}-06-08T12:00:00Z",
        reference="SKD-T2",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if "innsendingstatus" in request.url.path:
            assert ORGNR in request.url.path
            return httpx.Response(
                200,
                json={
                    "terminer": [
                        {
                            "skattleggingsperiode": {
                                "aar": LAST_YEAR,
                                "periode": {"skattleggingsperiodeToMaaneder": "januar-februar"},
                            },
                            "status": "LEVERT",
                            "innsendingstidspunkt": f"{LAST_YEAR}-04-05T12:00:00Z",
                            "referanse": "SKD-T1",
                        },
                        {
                            "skattleggingsperiode": {
                                "aar": LAST_YEAR,
                                "periode": {"skattleggingsperiodeToMaaneder": "mars-april"},
                            },
                            "status": "LEVERT",
                            "innsendingstidspunkt": f"{LAST_YEAR}-06-08T12:00:00Z",
                            "referanse": "SKD-T2",
                        },
                        {
                            "skattleggingsperiode": {
                                "aar": LAST_YEAR,
                                "periode": {"skattleggingsperiodeToMaaneder": "mai-juni"},
                            },
                            "status": "IKKE_LEVERT",
                        },
                    ]
                },
            )
        if "/api/mva/mva-melding/v1/" in request.url.path:
            periode = request.url.params.get("periode")
            if periode == "januar-februar":
                return httpx.Response(
                    200, content=t1_xml, headers={"Content-Type": "application/xml"}
                )
            if periode == "mars-april":
                return httpx.Response(
                    200, content=t2_xml, headers={"Content-Type": "application/xml"}
                )
            return httpx.Response(404)
        return httpx.Response(404)

    async def _stub_token(_db: Any, _company: Any, _scope: str) -> str:
        return "stub-mp-token"

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: True)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _s=None: True)
    monkeypatch.setattr(dialoger, "is_dialogporten_available", lambda _s=None: False)
    monkeypatch.setattr(mva_api, "_lookup_token", _stub_token)
    monkeypatch.setattr(
        mva_lookup, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api-test.sits.no")
    get_settings.cache_clear()
    try:
        # 1. Dry-run preview
        preview = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
            json={"year": LAST_YEAR, "dry_run": True},
        )
        assert preview.status_code == 200, preview.text
        p_body = preview.json()
        assert p_body["company_id"] == cid
        assert p_body["dry_run"] is True
        assert p_body["sources_used"] == ["skatteetaten_status", "skatteetaten_melding"]
        assert p_body["ready_to_mark_count"] == 2
        assert p_body["marked_count"] == 0

        by_term = {row["termin"]: row for row in p_body["terms"]}
        assert by_term[1]["altinn_status"] == "levert"
        assert by_term[1]["altinn_amount"] == "3000.00"
        assert by_term[1]["ledger_amount"] == "3000.00"
        assert by_term[1]["difference"] == "0.00"
        assert by_term[1]["agrees"] is True
        assert by_term[1]["action"] == "klar_for_merking"
        assert by_term[1]["marked"] is False

        assert by_term[2]["altinn_status"] == "levert"
        assert by_term[2]["altinn_amount"] == "4500.00"
        assert by_term[2]["ledger_amount"] == "5000.00"
        assert by_term[2]["difference"] == "500.00"
        assert by_term[2]["agrees"] is False
        assert by_term[2]["action"] == "klar_for_merking"

        assert by_term[3]["action"] == "ikke_levert"

        # 2. Apply (dry_run=False)
        applied = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
            json={"year": LAST_YEAR, "dry_run": False},
        )
        assert applied.status_code == 200, applied.text
        a_body = applied.json()
        assert a_body["dry_run"] is False
        assert a_body["marked_count"] == 2
        applied_by_term = {row["termin"]: row for row in a_body["terms"]}
        assert applied_by_term[1]["marked"] is True
        assert applied_by_term[1]["filing_id"] is not None
        assert applied_by_term[2]["marked"] is True
        assert applied_by_term[2]["filing_id"] is not None

        # Verify /mva overview now shows both periods as annet_program with exact filed amounts
        ov = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": LAST_YEAR})
        assert ov.status_code == 200, ov.text
        ov_by_term = {row["termin"]: row for row in ov.json()["periods"]}
        assert ov_by_term[1]["status"] == "annet_program"
        assert ov_by_term[1]["filed_elsewhere"] is True
        assert ov_by_term[1]["filed_elsewhere_amount"] == "3000.00"
        assert ov_by_term[2]["status"] == "annet_program"
        assert ov_by_term[2]["filed_elsewhere_amount"] == "4500.00"
        assert ov_by_term[3]["status"] is None

        # 3. Idempotency: calling apply again marks 0 and classifies both as allerede_i_myntos
        again = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
            json={"year": LAST_YEAR, "dry_run": False},
        )
        assert again.status_code == 200, again.text
        g_body = again.json()
        assert g_body["marked_count"] == 0
        assert g_body["ready_to_mark_count"] == 0
        assert g_body["already_closed_count"] == 2
        again_by_term = {row["termin"]: row for row in g_body["terms"]}
        assert again_by_term[1]["action"] == "allerede_i_myntos"
        assert again_by_term[2]["action"] == "allerede_i_myntos"
    finally:
        get_settings.cache_clear()


def test_altinn_sync_dialogporten_fallback_and_party_filtering(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, company = _create_company(client, email="sync-dp@example.no")
    cid = company["id"]

    async def _fake_dialoger_list(*_args: Any, **_kwargs: Any) -> dialoger.DialogerOversikt:
        return dialoger.DialogerOversikt(
            tilgjengelig=True,
            status="ok",
            status_melding=None,
            systembruker_godkjent=True,
            altinn_innboks_url="https://af.altinn.no",
            items=(
                # Valid receipt for term 1 of LAST_YEAR for this company
                DialogSummary(
                    dialog_id="11111111-1111-4111-8111-111111111111",
                    org="skd",
                    service_resource="urn:altinn:resource:skd-mva-melding",
                    party=f"urn:altinn:organization:identifier-no:{ORGNR}",
                    title=f"Kvittering for mva-melding 1. termin {LAST_YEAR} (januar-februar)",
                    summary="Mva-meldingen er mottatt.",
                    sender_name="Skatteetaten",
                    status="Completed",
                    extended_status=None,
                    created_at=datetime(LAST_YEAR, 4, 3, 10, 0, tzinfo=UTC),
                    updated_at=datetime(LAST_YEAR, 4, 3, 10, 5, tzinfo=UTC),
                    due_at=None,
                    has_unopened_content=False,
                    is_unread=False,
                    from_service_owner_transmissions_count=1,
                    altinn_url="https://af.altinn.no/inbox/11111111-1111-4111-8111-111111111111",
                ),
                # Foreign orgnr -> MUST be ignored!
                DialogSummary(
                    dialog_id="22222222-2222-4222-8222-222222222222",
                    org="skd",
                    service_resource="urn:altinn:resource:skd-mva-melding",
                    party=f"urn:altinn:organization:identifier-no:{OTHER_ORGNR}",
                    title=f"Kvittering for mva-melding 2. termin {LAST_YEAR}",
                    summary="Mottatt",
                    sender_name="Skatteetaten",
                    status="Completed",
                    extended_status=None,
                    created_at=datetime(LAST_YEAR, 6, 5, 10, 0, tzinfo=UTC),
                    updated_at=datetime(LAST_YEAR, 6, 5, 10, 0, tzinfo=UTC),
                    due_at=None,
                    has_unopened_content=False,
                    is_unread=False,
                    from_service_owner_transmissions_count=1,
                    altinn_url="https://af.altinn.no/inbox/22222222-2222-4222-8222-222222222222",
                ),
                # Draft -> MUST be ignored!
                DialogSummary(
                    dialog_id="33333333-3333-4333-8333-333333333333",
                    org="skd",
                    service_resource="urn:altinn:resource:skd-mva-melding",
                    party=f"urn:altinn:organization:identifier-no:{ORGNR}",
                    title=f"Mva-melding 3. termin {LAST_YEAR}",
                    summary="Utkast",
                    sender_name="Skatteetaten",
                    status="Draft",
                    extended_status=None,
                    created_at=datetime(LAST_YEAR, 8, 5, 10, 0, tzinfo=UTC),
                    updated_at=datetime(LAST_YEAR, 8, 5, 10, 0, tzinfo=UTC),
                    due_at=None,
                    has_unopened_content=False,
                    is_unread=False,
                    from_service_owner_transmissions_count=0,
                    altinn_url="https://af.altinn.no/inbox/33333333-3333-4333-8333-333333333333",
                ),
            ),
            has_next_page=False,
            continuation_token=None,
        )

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: False)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _s=None: False)
    monkeypatch.setattr(dialoger, "is_dialogporten_available", lambda _s=None: True)
    monkeypatch.setattr(dialoger, "list_for_company", _fake_dialoger_list)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
        json={"year": LAST_YEAR, "dry_run": False},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sources_used"] == ["altinn_dialogporten"]
    assert body["marked_count"] == 1
    by_term = {row["termin"]: row for row in body["terms"]}
    assert by_term[1]["marked"] is True
    assert by_term[1]["altinn_reference"] == "11111111-1111-4111-8111-111111111111"
    assert by_term[1]["altinn_filed_on"] == f"{LAST_YEAR}-04-03"
    # Foreign orgnr (T2) and Draft (T3) must NOT be marked
    assert by_term[2]["marked"] is False
    assert by_term[2]["action"] == "ikke_levert"
    assert by_term[3]["marked"] is False
    assert by_term[3]["action"] == "ikke_levert"


def test_altinn_sync_graceful_notice_when_nothing_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, company = _create_company(client, email="sync-none@example.no")
    cid = company["id"]

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: False)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _s=None: False)
    monkeypatch.setattr(dialoger, "is_dialogporten_available", lambda _s=None: False)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
        json={"year": LAST_YEAR, "dry_run": True},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sources_used"] == []
    assert body["marked_count"] == 0
    assert body["ready_to_mark_count"] == 0
    assert body["notice"] is not None
    assert "XML" in body["notice"]


# --- 4. XML return import tests ---------------------------------------------------


def test_import_mva_xml_comparison_apply_and_refusals(client: TestClient) -> None:
    _, company = _create_company(client, email="xml-import@example.no")
    cid = company["id"]

    # T1: 20 000 sale (code 3 -> 5 000 mva) + 8 000 purchase (code 1 -> -2 000 mva) => 3 000 owed.
    _book(client, cid, "salg_hoy_sats", "25000.00", on=date(LAST_YEAR, 1, 18))
    _book(client, cid, "varekjop", "10000.00", on=date(LAST_YEAR, 2, 12))

    # A. Namespaced XML matching ledger exactly (dry_run=True)
    matching_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="januar-februar",
        fastsatt="3000",
        lines=[
            ("3", "20000", "25", "5000", None),
            ("1", None, None, "-2000", None),
        ],
        namespaced=True,
        filed_at=f"{LAST_YEAR}-04-07T08:30:00Z",
    )
    prev_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("mva-t1.xml", matching_xml, "application/xml")},
    )
    assert prev_ok.status_code == 200, prev_ok.text
    ok_body = prev_ok.json()
    assert ok_body["company_id"] == cid
    assert ok_body["dry_run"] is True
    assert ok_body["orgnr"] == ORGNR
    assert ok_body["year"] == LAST_YEAR
    assert ok_body["termin"] == 1
    assert ok_body["filed_on"] == f"{LAST_YEAR}-04-07"
    assert ok_body["imported_fastsatt"] == "3000.00"
    assert ok_body["ledger_fastsatt"] == "3000.00"
    assert ok_body["difference"] == "0.00"
    assert ok_body["agrees"] is True
    assert ok_body["already_closed"] is False
    assert ok_body["marked"] is False
    assert len(ok_body["lines"]) == 2
    assert all(
        line["matches"] is True and line["difference"] == "0.00" for line in ok_body["lines"]
    )

    # B. Plain unqualified XML with discrepancy on code 3 (dry_run=True then dry_run=False)
    diff_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="januar-februar",
        fastsatt="2500",
        lines=[
            ("3", "18000", "25", "4500", None),  # 500 kr less than ledger's 5000
            ("1", None, None, "-2000", None),  # exact match
        ],
        namespaced=False,
    )
    prev_diff = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true", "filed_on": f"{LAST_YEAR}-04-09"},
        files={"file": ("mva-t1-plain.xml", diff_xml, "application/xml")},
    )
    assert prev_diff.status_code == 200, prev_diff.text
    d_body = prev_diff.json()
    assert d_body["imported_fastsatt"] == "2500.00"
    assert d_body["ledger_fastsatt"] == "3000.00"
    assert d_body["difference"] == "500.00"
    assert d_body["agrees"] is False
    assert d_body["filed_on"] == f"{LAST_YEAR}-04-09"
    lines_by_code = {line["mva_kode"]: line for line in d_body["lines"]}
    assert lines_by_code["3"]["matches"] is False
    assert lines_by_code["3"]["difference"] == "500.00"
    assert lines_by_code["1"]["matches"] is True
    assert lines_by_code["1"]["difference"] == "0.00"

    # Apply with dry_run=False records annet_program with exact fastsattMerverdiavgift (2500.00)
    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "false", "filed_on": f"{LAST_YEAR}-04-09"},
        files={"file": ("mva-t1-plain.xml", diff_xml, "application/xml")},
    )
    assert applied.status_code == 200, applied.text
    ap_body = applied.json()
    assert ap_body["dry_run"] is False
    assert ap_body["marked"] is True
    assert ap_body["already_closed"] is True
    assert ap_body["filing_id"] is not None

    # Confirm /mva overview shows annet_program with exact amount 2500.00
    ov = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": LAST_YEAR})
    assert ov.status_code == 200
    t1 = next(row for row in ov.json()["periods"] if row["termin"] == 1)
    assert t1["status"] == "annet_program"
    assert t1["filed_elsewhere"] is True
    assert t1["filed_elsewhere_amount"] == "2500.00"

    # Second apply on already-marked term -> 409 filed_elsewhere
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "false", "filed_on": f"{LAST_YEAR}-04-09"},
        files={"file": ("mva-t1-plain.xml", diff_xml, "application/xml")},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "filed_elsewhere"

    # Wrong company orgnr -> 422
    wrong_org_xml = _sample_melding_xml(
        orgnr=OTHER_ORGNR, year=LAST_YEAR, period_value="mars-april"
    )
    wrong_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("other.xml", wrong_org_xml, "application/xml")},
    )
    assert wrong_org.status_code == 422, wrong_org.text
    assert wrong_org.json()["code"] == "melding_not_buildable"

    # XXE payload -> 422
    xxe_payload = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b"<mvaMeldingDto><skattegrunnlagOgBeregnetSkatt>&xxe;</skattegrunnlagOgBeregnetSkatt></mvaMeldingDto>"
    )
    xxe_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("xxe.xml", xxe_payload, "application/xml")},
    )
    assert xxe_resp.status_code == 422, xxe_resp.text


@pytest.mark.asyncio
async def test_import_mva_xml_refuses_already_filed_in_myntos(client: TestClient) -> None:
    _, company = _create_company(client, email="xml-filed@example.no")
    cid = company["id"]

    # Insert a filed MvaFiling (status=mottatt) for T2 directly into DB.
    app = cast(FastAPI, client.app)
    async for db in app.dependency_overrides[get_session]():
        db.add(
            MvaFiling(
                company_id=cid,
                year=LAST_YEAR,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=2,
                category=Meldingskategori.ALMINNELIG.value,
                status=FilingStatus.MOTTATT.value,
                reference="myntos-filed-t2-ref",
                melding_xml="<mvaMeldingDto/>",
                content_hash="abc",
                fastsatt_merverdiavgift=Decimal("0.00"),
                lines=[],
                merknad=None,
                validation_status="ingen avvik",
                validation_xml=(
                    "<valideringsresultat>"
                    "<avvikVedMeldingslevering>ingen avvik</avvikVedMeldingslevering>"
                    "</valideringsresultat>"
                ),
                validated_at=utc_now(),
                submitted_at=utc_now(),
                feedback_received_at=utc_now(),
            )
        )
        await db.commit()
        break

    t2_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="mars-april",
        fastsatt="0",
        lines=[],
    )
    # Preview still works and flags already_filed_in_myntos=True
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["already_filed_in_myntos"] is True
    assert preview.json()["already_closed"] is True

    # Apply refuses with 409 already_filed
    apply_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "false"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert apply_resp.status_code == 409, apply_resp.text
    assert apply_resp.json()["code"] == "already_filed"


# --- 5. Permission checks (Leser -> 403) and company isolation (other -> 404) -----


def test_altinn_sync_and_xml_import_permissions_and_company_isolation(
    client: TestClient,
) -> None:
    _, company = _create_company(client, email="owner-mva-perm@example.no", orgnr=ORGNR)
    cid = company["id"]
    sample_xml = _sample_melding_xml(orgnr=ORGNR, year=LAST_YEAR)

    # Viewer ("Leser") joins this company and must get 403 on both routes.
    join_company(client, cid, email="viewer-mva-perm@example.no", role="viewer")

    sync_viewer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
        json={"year": LAST_YEAR, "dry_run": True},
    )
    assert sync_viewer.status_code == 403, sync_viewer.text

    xml_viewer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("mva.xml", sample_xml, "application/xml")},
    )
    assert xml_viewer.status_code == 403, xml_viewer.text

    # Unrelated user in a different company must get 404 on both routes.
    _create_company(client, email="outsider-mva@example.no", orgnr=OTHER_ORGNR, name="Annet AS")

    sync_other = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/hent-fra-altinn",
        json={"year": LAST_YEAR, "dry_run": True},
    )
    assert sync_other.status_code == 404, sync_other.text

    xml_other = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "true"},
        files={"file": ("mva.xml", sample_xml, "application/xml")},
    )
    assert xml_other.status_code == 404, xml_other.text


def test_mark_elsewhere_book_settlement_and_payment_tracking(client: TestClient) -> None:
    """Marking a term filed elsewhere with book_settlement=True closes 2700/2710 -> 2740
    and enables unpaid/paid_by tracking just like a Myntos-submitted VAT return.
    """
    _, company = _create_company(client, email="mva-settle-ext@example.no", orgnr=ORGNR)
    cid = company["id"]

    # Termin 1 (Jan-Feb): 25 000 sale (5 000 out VAT) - 10 000 buy (2 000 in VAT) = 3 000 owed.
    _book(client, cid, "salg_hoy_sats", "25000.00", on=date(LAST_YEAR, 1, 20))
    _book(client, cid, "varekjop", "10000.00", on=date(LAST_YEAR, 2, 10))

    # Termin 2 (Mar-Apr): 12 500 sale (2 500 output VAT) = 2 500 owed (tested via XML import).
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 3, 15))

    # 1. Mark Termin 1 as filed elsewhere AND book the VAT settlement voucher onto 2740.
    marked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-08",
            "amount": "3000.00",
            "book_settlement": True,
        },
    )
    assert marked.status_code == 200, marked.text
    filing = marked.json()
    assert filing["status"] == "annet_program"
    assert filing["settlement_voucher_id"] is not None
    assert filing["unpaid"] == "3000.00"
    assert filing["paid_by"] is None

    # Overview exposes filed_id + unpaid for the externally filed term.
    overview = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": LAST_YEAR}).json()
    t1 = next(p for p in overview["periods"] if p["termin"] == 1)
    assert t1["status"] == "annet_program"
    assert t1["filed_id"] == filing["id"]
    assert t1["unpaid"] == "3000.00"
    assert t1["paid_by"] is None

    # 2740 holds the settled 3 000.00 kr awaiting payment.
    summary_before = client.get(f"/api/v1/companies/{cid}/cashflow/summary").json()
    assert Decimal(summary_before["vat_settled"]) == Decimal("3000.00")

    # 2. Record the bank payment on 2740 (mva_oppgjor) -> recognised as paid!
    pay = _book(client, cid, "mva_oppgjor", "3000.00", on=date(LAST_YEAR, 4, 10))
    overview_after = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": LAST_YEAR}).json()
    t1_after = next(p for p in overview_after["periods"] if p["termin"] == 1)
    assert t1_after["unpaid"] == "0.00"
    assert t1_after["paid_by"] is not None
    assert t1_after["paid_by"]["voucher_id"] == pay["id"]

    # 3. XML import with book_settlement=true also posts the settlement voucher onto 2740.
    t2_xml = _sample_melding_xml(
        orgnr=ORGNR,
        year=LAST_YEAR,
        period_value="mars-april",
        fastsatt="2500",
        lines=[("3", "10000", "25", "2500", None)],
    )
    xml_apply = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/importer-xml",
        params={"dry_run": "false", "book_settlement": "true"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert xml_apply.status_code == 200, xml_apply.text
    t2_detail = client.get(
        f"/api/v1/companies/{cid}/mva/termin", params={"aar": LAST_YEAR, "termin": 2}
    ).json()
    assert t2_detail["filings"][0]["settlement_voucher_id"] is not None
    assert t2_detail["filings"][0]["unpaid"] == "2500.00"

    # 4. Combining book_settlement=True with voucher_id is refused with 422 (translated in EN).
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers={"Accept-Language": "en"},
        json={
            "aar": LAST_YEAR,
            "termin": 3,
            "filed_on": f"{LAST_YEAR}-08-20",
            "voucher_id": 999999,
            "book_settlement": True,
        },
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "invalid_period"
    assert "imported VAT settlement voucher" in bad.json()["detail"]
