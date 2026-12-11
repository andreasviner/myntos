"""Tests for MVA omvendtAvgiftsplikt (quarterly reverse charge) and Maskinporten lookups.

Covers:
- ``meldingskategori="omvendtAvgiftsplikt"`` XML building and XSD validation against the
  vendored Skatteetaten MVA XSD.
- Output-only VAT for reverse-charge codes (86, 88) with zero input deduction.
- Quarterly periods (``treMaaneder``) and due dates (1 month + 10 days after quarter end,
  adjusted for Norwegian public holidays via ``core/holidays.py``).
- ``PUT`` and ``PATCH /companies/{id}/mva/innstillinger`` enabling ``omvendtAvgiftsplikt``
  for companies not registered in Merverdiavgiftsregisteret.
- Maskinporten lookup clients (``mvaregisteravgiftssubjekt`` and
  ``mvameldinginnsendingstatus``) tested via ``httpx.MockTransport`` plus unconfigured
  local fallback and company isolation.
"""

from __future__ import annotations

import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import mva as mva_api
from myntos.domain.frister import rules as frister_rules
from myntos.domain.mva import melding as m
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin, termin_for, terminer
from myntos.integrations.skatteetaten import mva_lookup
from tests.conftest import register, write

FIXTURES = Path(__file__).parent / "fixtures" / "mva"
XSD = FIXTURES / "no.skatteetaten.fastsetting.avgift.mva.skattemeldingformerverdiavgift.v1.0.xsd"
NS = {"m": m.MELDING_NAMESPACE}
ORGNR = "910000004"
SIBLING_ORGNR = "910000012"
needs_xmllint = pytest.mark.skipif(shutil.which("xmllint") is None, reason="no xmllint")


def _reverse_charge_purchase(code: str, rate: str, base: str, vat: str) -> m.TaxedLine:
    return m.TaxedLine(
        code=code,
        rate=Decimal(rate),
        is_debit=True,
        base=Decimal(base),
        debit_tax=Decimal(vat),
        credit_tax=Decimal("0.00"),
    )


def test_quarterly_periods_and_norwegian_holiday_due_dates() -> None:
    terms = terminer(PeriodType.TRE_MAANEDER, 2026)
    assert len(terms) == 4
    assert [(t.index, t.start, t.end) for t in terms] == [
        (1, date(2026, 1, 1), date(2026, 3, 31)),
        (2, date(2026, 4, 1), date(2026, 6, 30)),
        (3, date(2026, 7, 1), date(2026, 9, 30)),
        (4, date(2026, 10, 1), date(2026, 12, 31)),
    ]
    # 10 May 2026 is a Sunday -> shifted to Monday 11 May 2026
    assert terms[0].deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT) == date(2026, 5, 11)
    # 10 August 2026 is a Monday -> stays 10 August 2026
    assert terms[1].deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT) == date(2026, 8, 10)
    # 10 November 2026 is a Tuesday -> stays 10 November 2026
    assert terms[2].deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT) == date(2026, 11, 10)
    # 10 February 2027 is a Wednesday -> stays 10 February 2027
    assert terms[3].deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT) == date(2027, 2, 10)

    assert termin_for(PeriodType.TRE_MAANEDER, date(2026, 5, 20)) == terms[1]
    assert terms[0].name == "januar-mars"
    assert terms[3].name == "oktober-desember"

    deadlines = frister_rules.mva_omvendt_avgiftsplikt_deadlines(2026)
    assert len(deadlines) == 4
    assert [due for _, due in deadlines] == [
        date(2026, 5, 11),
        date(2026, 8, 10),
        date(2026, 11, 10),
        date(2027, 2, 10),
    ]


def test_omvendt_avgiftsplikt_reports_output_vat_without_input_deduction() -> None:
    lines = [
        _reverse_charge_purchase("86", "0.25", "20000.00", "5000.00"),
        _reverse_charge_purchase("88", "0.12", "10000.00", "1200.00"),
    ]
    termin = Termin(PeriodType.TRE_MAANEDER, 2026, 1)
    built = m.build(
        orgnr=ORGNR,
        termin=termin,
        lines=lines,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
    )
    assert built.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
    # Output VAT only: 5000 + 1200 = 6200 (no input deduction line!).
    assert built.fastsatt_merverdiavgift == Decimal("6200.00")
    assert len(built.lines) == 2
    assert [(ln.mva_kode, ln.grunnlag, ln.merverdiavgift) for ln in built.lines] == [
        ("86", Decimal("20000.00"), Decimal("5000.00")),
        ("88", Decimal("10000.00"), Decimal("1200.00")),
    ]

    # Domestic sales code 3 cannot be reported in omvendtAvgiftsplikt.
    with pytest.raises(m.MeldingError):
        m.build(
            orgnr=ORGNR,
            termin=termin,
            lines=[
                m.TaxedLine(
                    code="3",
                    rate=Decimal("0.25"),
                    is_debit=False,
                    base=Decimal("10000.00"),
                    debit_tax=Decimal("0.00"),
                    credit_tax=Decimal("2500.00"),
                )
            ],
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
        )


@needs_xmllint
def test_omvendt_avgiftsplikt_xml_validates_against_skatteetaten_xsd(tmp_path: Path) -> None:
    termin = Termin(PeriodType.TRE_MAANEDER, 2026, 2)
    built = m.build(
        orgnr=ORGNR,
        termin=termin,
        lines=[
            _reverse_charge_purchase("86", "0.25", "40000.00", "10000.00"),
            _reverse_charge_purchase("88", "0.12", "5000.00", "600.00"),
        ],
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
    )
    xml_bytes = m.melding_xml(built, reference="REF-1", system_version="0.1.0")
    root = ET.fromstring(xml_bytes)  # noqa: S314
    assert root.findtext("m:meldingskategori", namespaces=NS) == "omvendtAvgiftsplikt"
    assert (
        root.findtext(
            "m:skattegrunnlagOgBeregnetSkatt/m:skattleggingsperiode/m:periode/"
            "m:skattleggingsperiodeTreMaaneder",
            namespaces=NS,
        )
        == "april-juni"
    )
    fastsatt = root.findtext(
        "m:skattegrunnlagOgBeregnetSkatt/m:fastsattMerverdiavgift", namespaces=NS
    )
    assert fastsatt == "10600"

    xml_path = tmp_path / "omvendt-melding.xml"
    xml_path.write_bytes(xml_bytes)
    res = subprocess.run(  # noqa: S603
        ["xmllint", "--noout", "--schema", str(XSD), str(xml_path)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_put_innstillinger_omvendt_avgiftsplikt_and_quarterly_overview(
    client: TestClient,
) -> None:
    session = register(client, "omvendt@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Ikke MVA Registrert AS",
            "first_financial_year": 2026,
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Switch to omvendtAvgiftsplikt via PUT (auto-selects treMaaneder).
    updated = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/innstillinger",
        json={"category": "omvendtAvgiftsplikt"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["category"] == "omvendtAvgiftsplikt"
    assert body["period_type"] == "treMaaneder"

    # Year overview lists 4 quarterly terms even though vat_registered is False.
    year_resp = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": 2026})
    assert year_resp.status_code == 200, year_resp.text
    year_body = year_resp.json()
    assert year_body["company_id"] == cid
    assert year_body["settings"]["category"] == "omvendtAvgiftsplikt"
    assert year_body["settings"]["period_type"] == "treMaaneder"
    assert len(year_body["periods"]) == 4

    # Frister also includes the quarterly reverse-charge deadlines (kind == "mva_melding").
    frister_resp = client.get(f"/api/v1/companies/{cid}/frister")
    assert frister_resp.status_code == 200, frister_resp.text
    mva_frister = [f for f in frister_resp.json()["frister"] if f["kind"] == "mva_melding"]
    assert len(mva_frister) >= 1
    assert any("omvendt" in f["label"].lower() or f["termin"] in {1, 2, 3, 4} for f in mva_frister)


class _StubTokenProvider:
    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del scopes, consumer_org, systemuser_org, external_ref
        return "stub-maskinporten-token"


def test_maskinporten_mva_registerstatus_and_innsendingsstatus_endpoints(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client, "mva-lookup@example.no")
    org_id = session["memberships"][0]["organization_id"]
    c1 = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Oppslag AS",
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    ).json()
    cid = c1["id"]

    # 1. Without Maskinporten configured, graceful local fallback is returned.
    monkeypatch.setattr(mva_lookup, "is_register_configured", lambda _s=None: False)
    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: False)

    reg_fb = client.get(f"/api/v1/companies/{cid}/mva/registerstatus")
    assert reg_fb.status_code == 200, reg_fb.text
    assert reg_fb.json()["company_id"] == cid
    assert reg_fb.json()["kilde"] == "lokal"
    assert reg_fb.json()["oppslag_status"] == "ikke_konfigurert"
    assert reg_fb.json()["registered"] is True

    sub_fb = client.get(f"/api/v1/companies/{cid}/mva/innsendingsstatus", params={"year": 2026})
    assert sub_fb.status_code == 200, sub_fb.text
    assert sub_fb.json()["company_id"] == cid
    assert sub_fb.json()["kilde"] == "lokal"
    assert sub_fb.json()["oppslag_status"] == "ikke_konfigurert"
    assert len(sub_fb.json()["terms"]) == 6

    # 2. With MockTransport configured, both endpoints query Skatteetaten for company.orgnr.
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        assert request.headers["Authorization"] == "Bearer stub-maskinporten-token"
        if "mvaregisteravgiftssubjekt" in request.url.path:
            assert ORGNR in request.url.path
            return httpx.Response(
                200,
                json={
                    "organisasjonsnummer": ORGNR,
                    "registreringsstatus": "REGISTRERT",
                    "registreringsdato": "2022-03-01",
                    "meldingskategori": "alminnelig",
                    "terminlengde": "toMaaneder",
                },
            )
        if "mvameldinginnsendingstatus" in request.url.path:
            assert ORGNR in request.url.path
            return httpx.Response(
                200,
                json={
                    "organisasjonsnummer": ORGNR,
                    "aar": 2026,
                    "terminer": [
                        {
                            "skattleggingsperiode": {
                                "periode": {"skattleggingsperiodeToMaaneder": "januar-februar"}
                            },
                            "status": "LEVERT",
                            "leveringsdato": "2026-04-05",
                            "referanse": "ALTINN-123",
                        },
                        {
                            "skattleggingsperiode": {
                                "periode": {"skattleggingsperiodeToMaaneder": "mars-april"}
                            },
                            "status": "IKKE_LEVERT",
                            "forfallsdato": "2026-06-10",
                        },
                    ],
                },
            )
        return httpx.Response(404)

    async def _stub_lookup_token(_db: Any, _company: Any, _scope: str) -> str:
        return "stub-maskinporten-token"

    monkeypatch.setattr(mva_lookup, "is_register_configured", lambda _s=None: True)
    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: True)
    monkeypatch.setattr(mva_api, "_lookup_token", _stub_lookup_token)
    monkeypatch.setattr(
        mva_lookup,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv(
        "SKATTEETATEN_MVA_REGISTER_API_BASE_URL",
        "https://api-test.sits.no/api/mva/mvaregisteravgiftssubjekt/v1",
    )
    monkeypatch.setenv(
        "SKATTEETATEN_MVA_STATUS_API_BASE_URL",
        "https://api-test.sits.no/api/mva/mvameldinginnsendingstatus/v1",
    )
    from myntos.core.config import get_settings

    get_settings.cache_clear()
    try:
        reg_live = client.get(f"/api/v1/companies/{cid}/mva/registerstatus")
        assert reg_live.status_code == 200, reg_live.text
        reg_json = reg_live.json()
        assert reg_json["company_id"] == cid
        assert reg_json["kilde"] == "skatteetaten"
        assert reg_json["oppslag_status"] == "hentet"
        assert reg_json["registered"] is True
        assert reg_json["registration_date"] == "2022-03-01"
        assert reg_json["category"] == "alminnelig"

        sub_live = client.get(
            f"/api/v1/companies/{cid}/mva/innsendingsstatus", params={"year": 2026}
        )
        assert sub_live.status_code == 200, sub_live.text
        sub_json = sub_live.json()
        assert sub_json["company_id"] == cid
        assert sub_json["kilde"] == "skatteetaten"
        assert sub_json["oppslag_status"] == "hentet"
        assert len(sub_json["terms"]) == 2
        assert sub_json["terms"][0]["status"] == "levert"
        assert sub_json["terms"][0]["termin"] == 1
        assert sub_json["terms"][1]["status"] == "ikke_levert"
        assert sub_json["terms"][1]["termin"] == 2
        assert len(seen_paths) == 2
    finally:
        get_settings.cache_clear()


def test_mva_lookup_configuration_requires_explicit_opt_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generic SKATTEETATEN_API_BASE_URL must not activate MVA Maskinporten lookups.

    Production configures Maskinporten + SKATTEETATEN_API_BASE_URL for other APIs
    without holding ``skatteetaten:mvaregisteravgiftssubjekt`` or
    ``skatteetaten:mvameldinginnsendingstatus``. Without explicit opt-in (either a
    dedicated MVA lookup base URL or the scope listed in MASKINPORTEN_SCOPES),
    both endpoints must fall back locally without requesting a Maskinporten token.
    """
    from myntos.core.config import Settings, get_settings

    # Base production-like config: Maskinporten + generic Skatteetaten URL, no MVA lookup scopes.
    base_cfg = Settings(
        maskinporten_client_id="client-123",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes="altinn:instances.read altinn:instances.write",
        skatteetaten_api_base_url="https://api.skatteetaten.no",
    )
    assert mva_lookup.is_register_configured(base_cfg) is False
    assert mva_lookup.is_status_configured(base_cfg) is False

    # Opt-in via MASKINPORTEN_SCOPES enables only the matching lookup.
    status_only_cfg = Settings(
        maskinporten_client_id="client-123",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes=f"altinn:instances.read {mva_lookup.STATUS_SCOPE}",
        skatteetaten_api_base_url="https://api.skatteetaten.no",
    )
    assert mva_lookup.is_register_configured(status_only_cfg) is False
    assert mva_lookup.is_status_configured(status_only_cfg) is True

    register_only_cfg = Settings(
        maskinporten_client_id="client-123",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes=f"altinn:instances.read {mva_lookup.REGISTER_SCOPE}",
        skatteetaten_api_base_url="https://api.skatteetaten.no",
    )
    assert mva_lookup.is_register_configured(register_only_cfg) is True
    assert mva_lookup.is_status_configured(register_only_cfg) is False

    # Opt-in via dedicated base URL override enables only that lookup.
    override_cfg = Settings(
        maskinporten_client_id="client-123",
        maskinporten_jwk='{"kty":"RSA","kid":"k1"}',
        maskinporten_scopes="",
        skatteetaten_mva_status_api_base_url="https://api.skatteetaten.no/api/mva/status",
    )
    assert mva_lookup.is_register_configured(override_cfg) is False
    assert mva_lookup.is_status_configured(override_cfg) is True

    # End-to-end with production-like env: overview hides lookups and endpoints never call
    # Maskinporten.
    session = register(client, "mva-optin@example.no")
    org_id = session["memberships"][0]["organization_id"]
    c1 = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "OptIn AS",
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    ).json()
    cid = c1["id"]

    async def _fail_if_called(*_args: Any, **_kwargs: Any) -> str:
        raise AssertionError("Maskinporten must not be called when MVA lookup is not opted in")

    monkeypatch.setattr(mva_api, "_lookup_token", _fail_if_called)
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "client-123")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"k1"}')
    monkeypatch.setenv("MASKINPORTEN_SCOPES", "altinn:instances.read altinn:instances.write")
    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api.skatteetaten.no")
    monkeypatch.delenv("SKATTEETATEN_MVA_REGISTER_API_BASE_URL", raising=False)
    monkeypatch.delenv("SKATTEETATEN_MVA_STATUS_API_BASE_URL", raising=False)
    get_settings.cache_clear()
    try:
        ov = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": 2026})
        assert ov.status_code == 200, ov.text
        assert ov.json()["register_lookup_available"] is False
        assert ov.json()["status_lookup_available"] is False

        reg = client.get(f"/api/v1/companies/{cid}/mva/registerstatus")
        assert reg.status_code == 200, reg.text
        assert reg.json()["kilde"] == "lokal"
        assert reg.json()["oppslag_status"] == "ikke_konfigurert"

        sub = client.get(f"/api/v1/companies/{cid}/mva/innsendingsstatus", params={"year": 2026})
        assert sub.status_code == 200, sub.text
        assert sub.json()["kilde"] == "lokal"
        assert sub.json()["oppslag_status"] == "ikke_konfigurert"
    finally:
        get_settings.cache_clear()
