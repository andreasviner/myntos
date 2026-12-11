"""Tests for Skatteetaten second-grant APIs (Frister, Krav og betalinger) and Altinn Dialogporten.

All upstream HTTP calls use ``httpx.MockTransport`` and stubbed Maskinporten
token providers. Zero real network requests are ever made.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import frister as frister_api
from myntos.api.v1 import meldinger as meldinger_api
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import dialoger as dialoger_domain
from myntos.domain.frister import service as frister_service
from myntos.domain.skatt import krav as krav_domain
from myntos.integrations.altinn import dialogporten, systemregister
from myntos.integrations.skatteetaten import frister as ske_frister
from myntos.integrations.skatteetaten import krav as ske_krav
from tests.conftest import agent_header, insert_system_user, join_company, register, write

TODAY = date(2026, 11, 6)
ORGNR = "910000004"
SIBLING_ORGNR = "910000012"


class RecordingTokenProvider:
    """Fake Maskinporten provider recording scopes, orgnr, and external_ref."""

    def __init__(self, bearer: str = "stub-mp-value", *, fail: bool = False) -> None:
        self.token = bearer
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def get_access_token(
        self,
        scopes: Sequence[str],
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "scopes": list(scopes),
                "consumer_org": consumer_org,
                "systemuser_org": systemuser_org,
                "external_ref": external_ref,
            }
        )
        if self.fail:
            raise MaskinportenError("stub maskinporten failure")
        return self.token


@pytest.fixture(autouse=True)
def fixed_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frister_api, "_today", lambda: TODAY)
    monkeypatch.setattr(meldinger_api, "_today", lambda: TODAY)


def _configure_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_token: bool = False,
    platform_url: str = "https://platform.tt02.altinn.no",
) -> RecordingTokenProvider:
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"test"}')
    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api-test.sits.no")
    monkeypatch.setenv("ALTINN_PLATFORM_BASE_URL", platform_url)
    get_settings.cache_clear()

    provider = RecordingTokenProvider(fail=fail_token)
    monkeypatch.setattr(frister_service, "get_token_provider", lambda: provider)
    monkeypatch.setattr(krav_domain, "get_token_provider", lambda: provider)
    monkeypatch.setattr(dialoger_domain, "get_token_provider", lambda: provider)
    return provider


def _company(
    client: TestClient,
    *,
    orgnr: str = ORGNR,
    name: str = "Fjordferje AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": vat_registered,
            "organisation_form": "AS",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Skatteetaten Frister API --------------------------------------------------


async def test_frister_client_base_url_override_and_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "frister": [
                    {
                        "fristtype": "skattemeldingNaering",
                        "fristdato": "2027-06-30",
                        "opprinneligFristdato": "2027-05-31",
                        "inntektsaar": 2026,
                        "tittel": "Skattemelding for næringsdrivende 2026",
                        "utsatt": True,
                    },
                    {
                        "fristtype": "mvaMelding",
                        "fristdato": "2026-12-15",
                        "skattleggingsperiode": {"aar": 2026, "kode": "2026-T5"},
                        "status": "levert",
                    },
                ]
            },
        )

    monkeypatch.setattr(
        ske_frister,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    settings = Settings(skatteetaten_frister_api_base_url="https://frister.api.skatteetaten.no/v1/")
    items = await ske_frister.fetch_frister(
        "tok-123",
        orgnr=ORGNR,
        from_date=date(2026, 8, 1),
        to_date=date(2027, 11, 6),
        settings=settings,
    )
    assert seen["url"] == (
        f"https://frister.api.skatteetaten.no/v1/regnskapssystem/{ORGNR}"
        "?fraDato=2026-08-01&tilDato=2027-11-06"
    )
    assert seen["auth"] == "Bearer tok-123"
    assert len(items) == 2
    assert items[0].fristdato == date(2027, 6, 30)
    assert items[0].opprinnelig_fristdato == date(2027, 5, 31)
    assert items[0].aar == 2026
    assert items[0].utsatt is True
    assert items[1].aar == 2026
    assert items[1].termin == 5
    assert items[1].status == "levert"


def test_frister_default_never_calls_network_and_opt_in_merges_skatteetaten_dates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _configure_env(monkeypatch)
    company = _company(client)
    cid = company["id"]
    insert_system_user(
        client,
        cid,
        resources=(systemregister.FRISTER_RESOURCE,),
        external_ref="myntos-frister-ref",
    )

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Default GET /frister must not call network: {request.url}")

    monkeypatch.setattr(
        ske_frister,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_if_called)),
    )

    # Default call: fast, zero network calls, reports systembruker ready.
    default_resp = client.get(f"/api/v1/companies/{cid}/frister")
    assert default_resp.status_code == 200, default_resp.text
    default_body = default_resp.json()
    assert default_body["skatteetaten_status"] == "ikke_hentet"
    assert default_body["skatteetaten_systembruker_klar"] is True
    assert all(row["kilde"] == "beregnet" for row in default_body["frister"])
    assert provider.calls == []

    # Opt-in ?fra_skatteetaten=true: Skatteetaten's dates win and extras are appended.
    def ske_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/frister/v1/regnskapssystem/{ORGNR}"
        return httpx.Response(
            200,
            json={
                "frister": [
                    {
                        "fristtype": "aksjonaerregisteroppgave",
                        "fristdato": "2027-02-01",
                        "inntektsaar": 2026,
                    },
                    {
                        "fristtype": "skattemelding",
                        "fristdato": "2027-06-30",
                        "opprinneligFristdato": "2027-05-31",
                        "inntektsaar": 2026,
                        "utsatt": True,
                    },
                    {
                        "fristtype": "mva",
                        "fristdato": "2026-12-15",
                        "aar": 2026,
                        "termin": 5,
                        "status": "levert",
                    },
                    {
                        "fristtype": "skjoennsfastsetting",
                        "fristdato": "2026-12-20",
                        "tittel": "Tilsvar på varsel om skjønnsfastsetting",
                        "aar": 2026,
                    },
                ]
            },
        )

    monkeypatch.setattr(
        ske_frister,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ske_handler)),
    )

    live_resp = client.get(f"/api/v1/companies/{cid}/frister", params={"fra_skatteetaten": "true"})
    assert live_resp.status_code == 200, live_resp.text
    live_body = live_resp.json()
    assert live_body["skatteetaten_status"] == "hentet"
    assert len(provider.calls) == 1
    assert provider.calls[0] == {
        "scopes": [ske_frister.SCOPE],
        "consumer_org": None,
        "systemuser_org": ORGNR,
        "external_ref": "myntos-frister-ref",
    }

    by_label = {row["label"]: row for row in live_body["frister"]}
    # When Skatteetaten confirms the same weekend-shifted date (2027-02-01 for Sun 2027-01-31),
    # preserve the weekend shift metadata without calling it a company-specific extension.
    aksjonaer = by_label["Aksjonærregisteroppgaven for 2026"]
    assert aksjonaer["deadline"] == "2027-02-01"
    assert aksjonaer["kilde"] == "skatteetaten"
    assert aksjonaer["opprinnelig_frist"] == "2027-01-31"
    assert aksjonaer["flyttet_grunn"] == "søndag"
    assert aksjonaer["note"] is None

    skatt = by_label["Skattemeldingen for 2026"]
    assert skatt["deadline"] == "2027-06-30"
    assert skatt["opprinnelig_frist"] == "2027-05-31"
    assert skatt["flyttet_grunn"] is None
    assert skatt["kilde"] == "skatteetaten"
    assert "Utsatt frist bekreftet av Skatteetaten" in (skatt["note"] or "")

    mva5 = by_label["Mva-melding for 5. termin 2026 (september-oktober)"]
    assert mva5["deadline"] == "2026-12-15"
    assert mva5["opprinnelig_frist"] == "2026-12-10"
    assert mva5["flyttet_grunn"] is None
    assert mva5["kilde"] == "skatteetaten"
    assert mva5["done"] is True
    assert mva5["done_by"] == "skatteetaten"

    extra = by_label["Tilsvar på varsel om skjønnsfastsetting"]
    assert extra["kind"] == "annen_skattefrist"
    assert extra["deadline"] == "2026-12-20"
    assert extra["kilde"] == "skatteetaten"

    # Unmatched statutory deadlines remain beregnet.
    assert by_label["Årsregnskapet for 2026"]["kilde"] == "beregnet"

    # Agent key with read scope works too.
    key_hdr = agent_header(client, cid, scopes=("read",))
    key_resp = client.get(
        f"/api/v1/companies/{cid}/frister",
        params={"fra_skatteetaten": "true"},
        headers=key_hdr,
    )
    assert key_resp.status_code == 200
    assert key_resp.json()["skatteetaten_status"] == "hentet"


def test_frister_graceful_fallbacks_when_unconfigured_missing_systemuser_or_403(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _company(client)
    cid = company["id"]

    # 1. Unconfigured deployment -> 200 with computed list + ikke_konfigurert.
    unconf = client.get(f"/api/v1/companies/{cid}/frister", params={"fra_skatteetaten": "true"})
    assert unconf.status_code == 200
    assert unconf.json()["skatteetaten_status"] == "ikke_konfigurert"
    assert unconf.json()["skatteetaten_systembruker_klar"] is False
    assert len(unconf.json()["frister"]) > 0

    # 2. Configured, but company has no systembruker -> mangler_systembruker.
    _configure_env(monkeypatch)
    no_su = client.get(f"/api/v1/companies/{cid}/frister", params={"fra_skatteetaten": "true"})
    assert no_su.status_code == 200
    assert no_su.json()["skatteetaten_status"] == "mangler_systembruker"

    # 3. Approved systembruker, but Skatteetaten returns 403 -> utilgjengelig + safe message.
    insert_system_user(client, cid, resources=(systemregister.FRISTER_RESOURCE,))
    monkeypatch.setattr(
        ske_frister,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    403, json={"kode": "SKE-403", "melding": "SECRET_UPSTREAM_INTERNAL_TEXT"}
                )
            )
        ),
    )
    refused = client.get(f"/api/v1/companies/{cid}/frister", params={"fra_skatteetaten": "true"})
    assert refused.status_code == 200
    body = refused.json()
    assert body["skatteetaten_status"] == "utilgjengelig"
    assert "SECRET_UPSTREAM_INTERNAL_TEXT" not in (body["skatteetaten_melding"] or "")
    assert "levert minst en melding" in (body["skatteetaten_melding"] or "")
    assert len(body["frister"]) > 0


# --- 2. Skatteetaten Krav og betalinger -------------------------------------------


def test_krav_og_betalinger_exact_decimal_totals_and_statuses(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _configure_env(monkeypatch)
    company = _company(client)
    cid = company["id"]
    insert_system_user(
        client,
        cid,
        resources=(systemregister.KRAV_OG_BETALINGER_RESOURCE,),
        external_ref="myntos-krav-ref",
    )

    raw_json = (
        '{"krav": ['
        '  {"kravidentifikator": "K-1", "kravtype": "merverdiavgift",'
        '   "beskrivelse": "Merverdiavgift 4. termin 2026", "periode": "2026-T4",'
        '   "opprinneligBeloep": 12500.10, "gjenstaaendeBeloep": 12500.10,'
        '   "renteBeloep": 145.20, "gebyrBeloep": 50.00, "forfallsdato": "2026-10-12",'
        '   "betalingsinformasjon": {"kid": "000012345678", "kontonummer": "76940512036"},'
        '   "status": "forfalt"},'
        '  {"kravidentifikator": "K-2", "kravtype": "forskuddsskatt",'
        '   "beskrivelse": "Forskuddsskatt 1. termin", "periode": "2026-T1",'
        '   "opprinneligBeloep": 20000.00, "gjenstaaendeBeloep": 10000.00,'
        '   "renteBeloep": 0.00, "gebyrBeloep": 0.00, "forfallsdato": "2026-12-15",'
        '   "kid": "999988887777", "kontonummer": "76940512036", "status": "delvis_betalt"}'
        '], "innbetalinger": ['
        '  {"id": "B-1", "betalingsdato": "2026-09-15", "beloep": 10000.00,'
        '   "beskrivelse": "Innbetaling forskuddsskatt", "kid": "999988887777"}'
        '], "utbetalinger": ['
        '  {"id": "B-2", "utbetalingsdato": "2026-06-20", "beloep": 3500.55,'
        '   "beskrivelse": "Tilbakebetaling mva"}'
        '], "tilgodebeloep": ['
        '  {"id": "T-1", "beskrivelse": "Tilgode skatteoppgjør 2025", "beloep": 1200.05,'
        '   "periode": "2025"}'
        "]}"
    )

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, content=raw_json.encode("utf-8"))

    monkeypatch.setattr(
        ske_krav,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    resp = client.get(
        f"/api/v1/companies/{cid}/skatt/krav-og-betalinger",
        params={"fra_dato": "2026-01-01", "til_dato": "2026-11-06"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tilgjengelig"] is True
    assert body["status"] == "ok"
    assert body["company_id"] == cid
    assert body["systembruker_godkjent"] is True
    assert provider.calls[0] == {
        "scopes": [ske_krav.SCOPE],
        "consumer_org": None,
        "systemuser_org": ORGNR,
        "external_ref": "myntos-krav-ref",
    }
    assert f"/api/kravogbetalinger/v1/regnskapssystem/{ORGNR}" in seen_urls[0]

    # Exact Decimal totals:
    # K-1: 12500.10 + 145.20 + 50.00 = 12695.30 (forfalt)
    # K-2: 10000.00 (not overdue)
    # sum_utestaaende = 22695.30, sum_forfalt = 12695.30, sum_renter = 145.20
    # sum_tilgode = 1200.05 -> netto_saldo = 21495.25
    assert Decimal(body["sum_utestaaende"]) == Decimal("22695.30")
    assert Decimal(body["sum_forfalt"]) == Decimal("12695.30")
    assert Decimal(body["sum_renter"]) == Decimal("145.20")
    assert Decimal(body["sum_tilgode"]) == Decimal("1200.05")
    assert Decimal(body["sum_innbetalinger"]) == Decimal("10000.00")
    assert Decimal(body["sum_utbetalinger"]) == Decimal("3500.55")
    assert Decimal(body["netto_saldo"]) == Decimal("21495.25")
    assert body["krav"][0]["kid"] == "000012345678"
    assert body["krav"][0]["kontonummer"] == "76940512036"
    assert len(body["betalinger"]) == 2
    assert len(body["tilgode"]) == 1

    # Agent key with read scope and viewer role can read.
    key_hdr = agent_header(client, cid, scopes=("read",))
    assert (
        client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger", headers=key_hdr).status_code
        == 200
    )
    join_company(client, cid, email="leser@example.no", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger").status_code == 200


def test_krav_og_betalinger_pilot_403_missing_systemuser_and_invalid_period(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _company(client)
    cid = company["id"]

    # Invalid period (> 365 days or inverted) -> 422 invalid_krav_period.
    bad1 = client.get(
        f"/api/v1/companies/{cid}/skatt/krav-og-betalinger",
        params={"fra_dato": "2026-11-01", "til_dato": "2026-01-01"},
    )
    assert bad1.status_code == 422
    assert bad1.json()["code"] == "invalid_krav_period"

    bad2 = client.get(
        f"/api/v1/companies/{cid}/skatt/krav-og-betalinger",
        params={"fra_dato": "2025-01-01", "til_dato": "2026-11-06"},
    )
    assert bad2.status_code == 422
    assert bad2.json()["code"] == "invalid_krav_period"

    # Unconfigured -> 200 with structured ikke_konfigurert.
    unconf = client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger")
    assert unconf.status_code == 200
    assert unconf.json()["tilgjengelig"] is False
    assert unconf.json()["status"] == "ikke_konfigurert"

    # Configured without systembruker -> mangler_systembruker.
    _configure_env(monkeypatch)
    no_su = client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger")
    assert no_su.status_code == 200
    assert no_su.json()["status"] == "mangler_systembruker"

    # Approved systembruker, Skatteetaten 403 pilot restriction -> ingen_tilgang_pilot, no raw leak.
    insert_system_user(client, cid, resources=(systemregister.KRAV_OG_BETALINGER_RESOURCE,))
    monkeypatch.setattr(
        ske_krav,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    403, json={"kode": "PILOT", "melding": "INTERNAL_RAW_STACK_DETAIL"}
                )
            )
        ),
    )
    pilot = client.get(f"/api/v1/companies/{cid}/skatt/krav-og-betalinger")
    assert pilot.status_code == 200
    pilot_body = pilot.json()
    assert pilot_body["tilgjengelig"] is False
    assert pilot_body["status"] == "ingen_tilgang_pilot"
    assert "INTERNAL_RAW_STACK_DETAIL" not in (pilot_body["status_melding"] or "")
    assert "pilot" in (pilot_body["status_melding"] or "").lower()


# --- 3. Altinn Dialogporten -------------------------------------------------------


def test_dialogporten_list_detail_filters_party_mismatch_and_sanitizes_urls(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _configure_env(monkeypatch, platform_url="https://platform.altinn.no")
    company = _company(client)
    cid = company["id"]
    insert_system_user(client, cid, external_ref="myntos-dp-ref")

    own_id = str(uuid.uuid4())
    other_org_id = str(uuid.uuid4())
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/dialogporten/api/v1/enduser/dialogs":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": own_id,
                            "org": "skd",
                            "serviceResource": (
                                "urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2"
                            ),
                            "party": f"urn:altinn:organization:identifier-no:{ORGNR}",
                            "status": "New",
                            "createdAt": "2026-11-01T09:00:00Z",
                            "updatedAt": "2026-11-02T10:30:00Z",
                            "hasUnopenedContent": True,
                            "fromServiceOwnerTransmissionsCount": 2,
                            "content": {
                                "title": {
                                    "value": [
                                        {"languageCode": "en", "value": "Tax settlement 2025"},
                                        {"languageCode": "nb", "value": "Skatteoppgjør 2025"},
                                    ]
                                },
                                "summary": {
                                    "value": [
                                        {
                                            "languageCode": "nb",
                                            "value": "Skatteoppgjøret for 2025 er klart.",
                                        }
                                    ]
                                },
                            },
                        },
                        {
                            # Defense-in-depth: another company's party must be dropped!
                            "id": other_org_id,
                            "org": "skd",
                            "serviceResource": "urn:altinn:resource:ske-frister",
                            "party": f"urn:altinn:organization:identifier-no:{SIBLING_ORGNR}",
                            "status": "Completed",
                            "content": {
                                "title": {"value": [{"languageCode": "nb", "value": "Leaked"}]}
                            },
                        },
                    ],
                    "hasNextPage": True,
                    "continuationToken": "next-cursor-123",
                },
            )
        if request.url.path == f"/dialogporten/api/v1/enduser/dialogs/{own_id}":
            return httpx.Response(
                200,
                json={
                    "id": own_id,
                    "org": "skd",
                    "serviceResource": "urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2",
                    "party": f"urn:altinn:organization:identifier-no:{ORGNR}",
                    "status": "New",
                    "hasUnopenedContent": True,
                    "content": {
                        "title": {"value": [{"languageCode": "nb", "value": "Skatteoppgjør 2025"}]},
                        "summary": {
                            "value": [
                                {
                                    "languageCode": "nb",
                                    "value": "Skatteoppgjøret for 2025 er klart.",
                                }
                            ]
                        },
                        "additionalInfo": {
                            "value": [{"languageCode": "nb", "value": "Se vedlagt oppgjør."}]
                        },
                    },
                    "transmissions": [
                        {
                            "id": str(uuid.uuid4()),
                            "type": "Information",
                            "createdAt": "2026-11-01T09:00:05Z",
                            "sender": {"actorType": "ServiceOwner", "actorName": "Skatteetaten"},
                            "content": {
                                "title": {"value": [{"languageCode": "nb", "value": "Vedtak"}]},
                                "summary": {
                                    "value": [{"languageCode": "nb", "value": "Til gode 4 500 kr."}]
                                },
                            },
                            "attachments": [
                                {
                                    "id": "att-1",
                                    "displayName": [
                                        {"languageCode": "nb", "value": "Skatteoppgjor.pdf"}
                                    ],
                                    "urls": [
                                        {
                                            "url": "javascript:alert(1)",
                                            "mediaType": "application/pdf",
                                            "consumerType": "Gui",
                                        },
                                        {
                                            "url": "https://api.skatteetaten.no/dok/oppgjor.pdf",
                                            "mediaType": "application/pdf",
                                            "consumerType": "Api",
                                        },
                                    ],
                                }
                            ],
                        }
                    ],
                    "guiActions": [
                        {
                            "id": "act-safe",
                            "action": "read",
                            "url": "https://skatt.skatteetaten.no/skatteoppgjor",
                            "priority": "Primary",
                            "title": [{"languageCode": "nb", "value": "Åpne hos Skatteetaten"}],
                        },
                        {
                            "id": "act-unsafe",
                            "action": "read",
                            "url": "javascript:alert(2)",
                            "priority": "Secondary",
                            "title": [{"languageCode": "nb", "value": "Bad link"}],
                        },
                    ],
                    "attachments": [],
                },
            )
        if request.url.path == f"/dialogporten/api/v1/enduser/dialogs/{other_org_id}":
            return httpx.Response(
                200,
                json={
                    "id": other_org_id,
                    "org": "skd",
                    "serviceResource": "urn:altinn:resource:ske-frister",
                    "party": f"urn:altinn:organization:identifier-no:{SIBLING_ORGNR}",
                    "status": "Completed",
                    "content": {"title": {"value": [{"languageCode": "nb", "value": "Secret"}]}},
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    listed = client.get(
        f"/api/v1/companies/{cid}/altinn/dialoger",
        params={"org": "skd", "status": "New", "sok": "skatteoppgjør"},
    )
    assert listed.status_code == 200, listed.text
    list_body = listed.json()
    assert list_body["tilgjengelig"] is True
    assert list_body["altinn_innboks_url"] == "https://af.altinn.no"
    assert list_body["has_next_page"] is True
    assert list_body["continuation_token"] == "next-cursor-123"
    # Only the company's own dialog survived party filtering!
    assert len(list_body["items"]) == 1
    item = list_body["items"][0]
    assert item["dialog_id"] == own_id
    assert item["title"] == "Skatteoppgjør 2025"
    assert item["sender_name"] == "Skatteetaten"
    assert item["is_unread"] is True
    assert item["altinn_url"] == f"https://af.altinn.no/inbox/{own_id}"

    assert provider.calls[0] == {
        "scopes": [dialogporten.SCOPE],
        "consumer_org": None,
        "systemuser_org": ORGNR,
        "external_ref": "myntos-dp-ref",
    }
    assert seen_requests[0].url.params["party"] == f"urn:altinn:organization:identifier-no:{ORGNR}"
    assert seen_requests[0].url.params["org"] == "skd"
    assert seen_requests[0].url.params["status"] == "New"

    # Detail fetch: safe URLs kept, javascript: URLs dropped.
    detail = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{own_id}")
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["additional_info"] == "Se vedlagt oppgjør."
    assert len(detail_body["transmissions"]) == 1
    assert detail_body["transmissions"][0]["attachments"][0]["url"] == (
        "https://api.skatteetaten.no/dok/oppgjor.pdf"
    )
    assert [act["title"] for act in detail_body["gui_actions"]] == ["Åpne hos Skatteetaten"]

    # Defense in depth: another company's dialog_id returns 404 even when upstream returns 200.
    wrong_party = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{other_org_id}")
    assert wrong_party.status_code == 404
    assert wrong_party.json()["code"] == "dialog_not_found"

    # Path traversal / invalid UUID rejected BEFORE any upstream HTTP call.
    assert dialogporten.parse_dialog_uuid("../secret") is None
    assert dialogporten.parse_dialog_uuid("..%2Fsecret") is None
    count_before = len(seen_requests)
    for bad_id in ("not-a-uuid", "12345", "12345678-1234-1234-1234-12345678901x"):
        bad_resp = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{bad_id}")
        assert bad_resp.status_code == 404
        assert bad_resp.json()["code"] == "dialog_not_found"
    traversal_resp = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/..%2Fsecret")
    assert traversal_resp.status_code == 404
    assert len(seen_requests) == count_before

    # Agent key with read scope works on both list and detail.
    key_hdr = agent_header(client, cid, scopes=("read",))
    list_r = client.get(f"/api/v1/companies/{cid}/altinn/dialoger", headers=key_hdr)
    assert list_r.status_code == 200
    detail_r = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{own_id}", headers=key_hdr)
    assert detail_r.status_code == 200


def test_dialogporten_unconfigured_missing_systemuser_and_upstream_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _company(client)
    cid = company["id"]
    some_uuid = str(uuid.uuid4())

    # Unconfigured -> list returns 200 ikke_konfigurert, detail returns 404.
    unconf = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert unconf.status_code == 200
    assert unconf.json()["tilgjengelig"] is False
    assert unconf.json()["status"] == "ikke_konfigurert"
    assert client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}").status_code == 404

    # Configured without systembruker -> mangler_systembruker, detail returns 404.
    _configure_env(monkeypatch)
    no_su = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert no_su.status_code == 200
    assert no_su.json()["status"] == "mangler_systembruker"
    assert client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}").status_code == 404

    # Approved systembruker + upstream 500 -> list returns 200 utilgjengelig, detail returns 502.
    insert_system_user(client, cid)
    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="boom"))
        ),
    )
    err_list = client.get(f"/api/v1/companies/{cid}/altinn/dialoger")
    assert err_list.status_code == 200
    assert err_list.json()["status"] == "utilgjengelig"
    assert "boom" not in (err_list.json()["status_melding"] or "")

    err_detail = client.get(f"/api/v1/companies/{cid}/altinn/dialoger/{some_uuid}")
    assert err_detail.status_code == 502
    assert err_detail.json()["code"] == "dialogporten_remote"
