"""The skattemelding over HTTP: a closed year from real vouchers to Skatteetaten's answer.

Real postings through the API (an opening balance, a year of sales and costs,
the year closed with its tax), real SQLite, and Skatteetaten and Altinn stubbed
at the module-level ``_client`` seams the integration tests use, with the
ID-porten login replaced by a token, as in ``test_mva_api``. So everything
between the ledger and the wire runs: the SAF-T snapshot the figures come
from, the næringsspesifikasjon written against the year's XSD, the utkast
completed, the envelope checked and then sent byte for byte.

What the tests assert is mostly what nobody would see going wrong: that the
envelope uploaded is the one that was checked; that books which moved after
the check stop the submission; that a company with a revisor gets an instance
with the revisor's step, and stops at it; and that nothing is checked while
the review has a feil.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from lxml import etree

from myntos.api.v1 import approvals as approvals_api
from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.server_errors.recorder import RECORDER
from myntos.integrations.altinn import instances as instances_module
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.altinn.tokens import AltinnToken
from myntos.integrations.skatteetaten import client as client_module
from myntos.integrations.skatteetaten.client import SkattemeldingClient
from myntos.skattemelding import codes, forhaandsfastsetting, schema, service
from tests import test_winding_up as winding_up_tests
from tests.conftest import (
    agent_header,
    insert_skattemelding_validation_job,
    insert_system_user,
    register,
    write,
)
from tests.test_arsoppgjor_api import _company, _line, _post_opening
from tests.test_cashflow_api import THIS_YEAR, record

LAST_YEAR = THIS_YEAR - 1
ORGNR = "910000004"
OWNER_PID = "08866995401"
PARTSNUMMER = 3001570199
API_URL = "https://api-test.sits.no"
IDPORTEN_URL = "https://idporten-api-test.sits.no"
APP_URL = "https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2"
PARTY_ID = 50001337
INSTANCE_GUID = "1d6c3f0e-7b2a-4c55-9a8e-0f4b6c2d9e71"
INSTANCE_ID = f"{PARTY_ID}/{INSTANCE_GUID}"
FIXTURES = Path(__file__).parent / "fixtures" / "skattemelding"
ACCEPTED = (FIXTURES / "tt02-validering-314067630-2025.xml").read_bytes()
ANSWER = (FIXTURES / "tt02-tilbakemelding-314067630-2025.xml").read_bytes()

pytestmark = pytest.mark.skipif(
    LAST_YEAR not in service.supported_years(),
    reason="Myntos has Skatteetaten's schemas for some years only, and the tests file last year",
)

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


def _refused() -> bytes:
    namespace = schema.load(schema.RESPONSE).namespace
    return (
        f'<skattemeldingOgNaeringsspesifikasjonResponse xmlns="{namespace}">'
        "<resultatAvValidering>validertMedFeil</resultatAvValidering>"
        "<aarsakTilValidertMedFeil>avvikNaeringsopplysninger</aarsakTilValidertMedFeil>"
        "<veiledningEtterKontroll><veiledning><veiledningstype>N_FEIL</veiledningstype>"
        "<hjelpetekst>Noe stemmer ikke</hjelpetekst>"
        "<betjeningsstrategi>faktiskFeil</betjeningsstrategi></veiledning>"
        "</veiledningEtterKontroll></skattemeldingOgNaeringsspesifikasjonResponse>"
    ).encode()


def _utkast(year: int, *, forhaandsfastsetting: str | None = None) -> bytes:
    """The fetch's answer: an AS's empty utkast for ``year``, as Skatteetaten serves one.

    With ``forhaandsfastsetting="fjoraaretsSkattemelding"``, Skatteetaten serves
    the draft in ``year - 1``'s namespace while keeping ``<inntektsaar>year</inntektsaar>``.
    """
    if (
        forhaandsfastsetting == "fjoraaretsSkattemelding"
        and (year - 1) in schema.SKATTEMELDING_UPERSONLIG
    ):
        namespace = schema.skattemelding_upersonlig(year - 1).namespace
    elif year in schema.SKATTEMELDING_UPERSONLIG:
        namespace = schema.skattemelding_upersonlig(year).namespace
    else:
        latest = max(schema.SKATTEMELDING_UPERSONLIG)
        namespace = schema.skattemelding_upersonlig(latest).namespace
    marker = (
        "<gjelderForhaandsfastsetting><innsendingsformat><forhaandsfastsettingsformattype>"
        f"{forhaandsfastsetting}</forhaandsfastsettingsformattype></innsendingsformat>"
        "</gjelderForhaandsfastsetting>"
        if forhaandsfastsetting is not None
        else ""
    )
    melding = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{namespace}">'
        f"<partsnummer>{PARTSNUMMER}</partsnummer><inntektsaar>{year}</inntektsaar>"
        f"{marker}</skattemelding>"
    ).encode()
    return (
        "<skattemeldingOgNaeringsspesifikasjonforespoerselResponse "
        'xmlns="no:skatteetaten:fastsetting:formueinntekt:skattemeldingognaeringsspesifikasjon:'
        'forespoersel:response:v2"><dokumenter><skattemeldingdokument>'
        "<id>SKI:755:1</id><encoding>utf-8</encoding>"
        f"<content>{base64.b64encode(melding).decode()}</content>"
        "<type>skattemeldingUpersonligUtkast</type>"
        "</skattemeldingdokument></dokumenter>"
        "</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
    ).encode()


def _personal_utkast(year: int) -> bytes:
    """The fetch's answer for an ENK owner: personal utkast with prefilled bank account."""
    namespace = schema.skattemelding_personlig(year).namespace
    melding = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{namespace}">'
        f"<partsreferanse>{PARTSNUMMER}</partsreferanse><inntektsaar>{year}</inntektsaar>"
        "<bankLaanOgForsikring><konto><id>konto-privat-1</id>"
        "<bankensNavn><tekst>SpareBank 1</tekst></bankensNavn>"
        "<kontonummer><tekst>12345678901</tekst></kontonummer>"
        "</konto></bankLaanOgForsikring></skattemelding>"
    ).encode()
    return (
        "<skattemeldingOgNaeringsspesifikasjonforespoerselResponse "
        'xmlns="no:skatteetaten:fastsetting:formueinntekt:skattemeldingognaeringsspesifikasjon:'
        'forespoersel:response:v2"><dokumenter><skattemeldingdokument>'
        "<id>SKI:755:P1</id><encoding>utf-8</encoding>"
        f"<content>{base64.b64encode(melding).decode()}</content>"
        "<type>skattemeldingPersonligUtkast</type>"
        "</skattemeldingdokument></dokumenter>"
        "</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
    ).encode()


@dataclass
class Skatteetaten:
    """Skatteetaten's skattemelding API and the Altinn app, in one stub."""

    validation_answer: bytes = ACCEPTED
    fetched: list[str] = field(default_factory=list)
    validated: list[bytes] = field(default_factory=list)
    validated_paths: list[str] = field(default_factory=list)
    pid: str | None = OWNER_PID
    created: dict[str, Any] | None = None
    uploads: list[tuple[str | None, str | None, bytes]] = field(default_factory=list)
    process_calls: int = 0
    # Skatteetaten has processed the melding once the process has ended.
    answers: bool = True
    refuse_upload: bool = False
    # A wound-up company's year before the ordinary assessment: no melding
    # (403) until klargjoerforhaandsfastsetting, which answers this status; then
    # an utkast in this format, unless ``never_ready``.
    prepare_answer: str | None = None
    prepare_format: str = "aaretsSkattemelding"
    never_ready: bool = False
    prepared: int = 0

    @property
    def revisor(self) -> bool:
        values = (self.created or {}).get("dataValues", {})
        return bool(values.get("skalBekreftesAvRevisor") == "true")

    def instance(self) -> dict[str, Any]:
        ended = self.process_calls >= 2
        data: list[dict[str, Any]] = []
        if self.uploads:
            data.append({"id": "envelope", "dataType": "skattemeldingOgNaeringsspesifikasjon"})
        body: dict[str, Any] = {"id": INSTANCE_ID, "data": data}
        if ended:
            body["process"] = {"ended": utc_now().isoformat()}
            if self.answers:
                data.append(
                    {
                        "id": "fb-1",
                        "dataType": "tilbakemelding",
                        "contentType": "application/xml",
                        "filename": "tilbakemelding.xml",
                    }
                )
                body["status"] = {
                    "isArchived": True,
                    "substatus": {"label": "Godkjent", "description": "Skattemeldingen er mottatt"},
                }
        elif self.revisor and self.process_calls == 1:
            body["process"] = {"currentTask": {"elementId": "Task_2Revisor"}}
        else:
            body["process"] = {"currentTask": {"elementId": "Task_1"}}
        return body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/valider/" in path:
            self.validated_paths.append(f"{request.url.host}{path}")
            self.validated.append(request.content)
            return httpx.Response(200, content=self.validation_answer)
        if "/klargjoerforhaandsfastsetting/" in path:
            assert request.method == "POST"
            assert request.headers["authorization"] == "Bearer person-token"
            self.prepared += 1
            answer = self.prepare_answer or "OK"
            return httpx.Response(
                200 if answer == "OK" else 400,
                json={"status": answer, "korrelasjonsId": "c0ffee"},
            )
        if path.startswith("/api/skattemelding/v2/"):
            self.fetched.append(f"{request.url.host}{path}")
            parts = path.rstrip("/").split("/")
            year = int(parts[-2])
            identifier = parts[-1]
            if len(identifier) == 11:
                return httpx.Response(200, content=_personal_utkast(year))
            if self.prepare_answer is not None:
                if not self.prepared or self.never_ready or self.prepare_answer != "OK":
                    return httpx.Response(403, text="Skatteplikt ikke registrert")
                return httpx.Response(
                    200, content=_utkast(year, forhaandsfastsetting=self.prepare_format)
                )
            return httpx.Response(200, content=_utkast(year))
        if request.method == "POST" and path.endswith("/instances"):
            self.created = json.loads(request.content)
            return httpx.Response(201, json=self.instance())
        if request.method == "POST" and path.endswith("/data"):
            if self.refuse_upload:
                return httpx.Response(400, text="Ugyldig innhold")
            self.uploads.append(
                (
                    request.headers.get("content-type"),
                    request.headers.get("content-disposition"),
                    request.content,
                )
            )
            return httpx.Response(
                201, json={"id": "envelope", "dataType": "skattemeldingOgNaeringsspesifikasjon"}
            )
        if request.method == "PUT" and path.endswith("/process/next"):
            self.process_calls += 1
            return httpx.Response(200, json=self.instance())
        if request.method == "GET" and path.endswith(f"/instances/{INSTANCE_ID}"):
            return httpx.Response(200, json=self.instance())
        if request.method == "GET" and path.endswith("/data/fb-1"):
            return httpx.Response(200, content=ANSWER)
        raise AssertionError(f"unexpected {request.method} {request.url}")


@pytest.fixture
def skatteetaten(monkeypatch: pytest.MonkeyPatch) -> Skatteetaten:
    stub = Skatteetaten()

    def stub_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(stub))

    class NoMachine:
        async def get_access_token(self, scopes: tuple[str, ...]) -> str:
            raise AssertionError("a person's flow must not mint a machine token")

    monkeypatch.setattr(client_module, "_client", stub_client)
    monkeypatch.setattr(instances_module, "_client", stub_client)
    monkeypatch.setattr(
        client_module,
        "build_client",
        lambda settings=None: SkattemeldingClient(
            token_provider=NoMachine(),  # type: ignore[arg-type]
            base_url=API_URL,
            idporten_base_url=IDPORTEN_URL,
            app=AppInstanceClient(APP_URL),
        ),
    )

    async def logged_in(
        db: Any, user: Any, *, missing: str, purpose: Any = None
    ) -> tuple[Any, str]:
        del db, user, missing, purpose
        return SimpleNamespace(pid=stub.pid), "person-token"

    async def exchanged(token: str) -> AltinnToken:
        assert token == "person-token"
        return AltinnToken(value="altinn-token", usable_until=utc_now() + timedelta(minutes=5))

    monkeypatch.setattr(skattemelding_api, "government_login_for", logged_in)
    monkeypatch.setattr(skattemelding_api, "exchange_id_porten_token", exchanged)
    # Skatteetaten prepares a melding in the stub at once; no test waits.
    monkeypatch.setattr(forhaandsfastsetting, "WAITS", (0.0, 0.0))
    return stub


# --- Books to file from -------------------------------------------------------------


def _register_snapshot(
    database_url: str,
    company_id: int,
    *,
    auditor: str | None,
    orgnr: str = ORGNR,
    unit: dict[str, Any] | None = None,
) -> None:
    """What the company page keeps from Enhetsregisteret: the roles, a revisor among them."""
    roles: list[dict[str, Any]] = []
    if auditor is not None:
        roles.append(
            {
                "group": "REVI",
                "group_description": "Revisor",
                "code": "REVI",
                "description": "Revisor",
                "name": auditor,
                "orgnr": "910000099",
                "elected_by": None,
            }
        )
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO company_register_snapshot (company_id, orgnr, fetched_at, unit, roles)"
                " VALUES (:company, :orgnr, :now, :unit, :roles)"
            ),
            {
                "company": company_id,
                "orgnr": orgnr,
                "now": utc_now().isoformat(sep=" "),
                "unit": json.dumps(unit or {}),
                "roles": json.dumps(roles),
            },
        )
    engine.dispose()


def books(
    client: TestClient,
    database_url: str,
    *,
    form: str = "AS",
    auditor: str | None = None,
    register_snapshot: bool = True,
    close: bool = True,
    unit: dict[str, Any] | None = None,
    private_withdrawal: str | None = None,
) -> dict[str, Any]:
    """An AS or ENK with a year of sales of 10 000 and costs of 1 000, closed."""
    session = register(client)
    company = _company(client, session["memberships"][0]["organization_id"], form=form)
    equity_account = "2050" if form == "ENK" else "2000"
    _post_opening(
        client,
        company["id"],
        [_line("1920", debit="30000.00"), _line(equity_account, credit="30000.00")],
    )
    for type_code, gross in (("salg_hoy_sats", "12500.00"), ("kontorrekvisita", "1250.00")):
        response = record(
            client,
            company["id"],
            type_code=type_code,
            gross_amount=gross,
            occurred_on=f"{LAST_YEAR}-03-14",
        )
        assert response.status_code == 201, response.text
    if private_withdrawal is not None:
        withdrawal = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/manuelt-bilag",
            json={
                "occurred_on": f"{LAST_YEAR}-06-15",
                "description": "Privatuttak innehaver",
                "explanation": "Uttak til privat forbruk",
                "lines": [
                    {"account_number": "2060", "debit": private_withdrawal, "credit": "0.00"},
                    {"account_number": "1920", "debit": "0.00", "credit": private_withdrawal},
                ],
            },
        )
        assert withdrawal.status_code == 201, withdrawal.text
    if close:
        closed = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/arsavslutning",
            json={
                "aar": LAST_YEAR,
                "bekreftet": True,
                **({"skattekostnad": "1980.00"} if form == "AS" else {}),
            },
        )
        assert closed.status_code == 201, closed.text
    if register_snapshot:
        _register_snapshot(database_url, company["id"], auditor=auditor, unit=unit)
    return company


def overview(client: TestClient, company_id: int) -> dict[str, Any]:
    response = client.get(
        f"/api/v1/companies/{company_id}/skattemelding", params={"aar": LAST_YEAR}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def check(client: TestClient, company_id: int, *, ytelser: bool = False) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": ytelser},
    )


def send(client: TestClient, company_id: int, filing: dict[str, Any], **override: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/skattemelding/innsendinger/{filing['id']}/send",
        json={
            "skattemessig_resultat": filing["skattemessig_resultat"],
            "bekreftet": True,
            **override,
        },
    )


def _codes(findings: list[dict[str, Any]]) -> set[str]:
    return {f["code"] for f in findings}


def _envelope_documents(content: bytes) -> dict[str, bytes]:
    root = etree.fromstring(content, _PARSER)
    found: dict[str, bytes] = {}
    for document in root.iter("{*}dokument"):
        kind = document.findtext("{*}type")
        payload = document.findtext("{*}content")
        assert kind is not None and payload is not None
        found[kind] = base64.b64decode(payload)
    return found


# --- Reading the year ---------------------------------------------------------------


def test_the_year_reads_as_skatteetaten_will_compute_it(
    client: TestClient, database_url: str
) -> None:
    company = books(client, database_url)
    body = overview(client, company["id"])
    assert body["blocked"] is False, body["findings"]
    assert body["year_closed"] is True
    assert body["is_over"] is True
    assert body["regnskapsplikt"] == "fullRegnskapsplikt"
    assert body["has_auditor"] is False
    # 10 000 in sales, 1 000 in costs, 1 980 in tax: the result after tax,
    # and the tax added back as a permanent difference.
    assert body["aarsresultat"] == "7020.00"
    assert body["tillegg"] == "1980.00"
    assert body["skattemessig_resultat"] == "9000.00"
    assert [(d["type"], d["amount"]) for d in body["permanent_differences"]] == [
        ("positivSkattekostnad", "1980.00")
    ]
    posts = {p["code"]: p["amount"] for p in body["posts"]}
    assert posts["3000"] == "10000.00"
    assert posts["8300"] == "1980.00"
    assert "8800" not in posts
    assert body["equity_closing"] == "37020.00"
    assert body["formue"]["debt"] > 0
    assert body["filings"] == []


def test_an_open_year_is_said_and_stops_the_check(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url, close=False)
    body = overview(client, company["id"])
    assert body["blocked"] is True
    assert "aret_er_apent" in _codes(body["findings"])
    refused = check(client, company["id"])
    assert refused.status_code == 409
    assert refused.json()["code"] == "skattemelding_not_ready"
    assert skatteetaten.fetched == []


def test_without_the_register_myntos_does_not_guess_the_revisor(
    client: TestClient, database_url: str
) -> None:
    company = books(client, database_url, register_snapshot=False)
    body = overview(client, company["id"])
    assert body["has_auditor"] is None
    assert "revisor_ukjent" in _codes(body["findings"])
    assert body["blocked"] is True


def test_enk_overview_check_and_submit_on_owner_pid_preserving_personal_posts(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(
        client,
        database_url,
        form="ENK",
        unit={
            "municipality_number": "0301",
            "industry_code": "62.010",
            "industry_description": "Programmeringstjenester",
        },
        private_withdrawal="4000.00",
    )
    body = overview(client, company["id"])
    assert body["er_enk"] is True
    assert body["blocked"] is False, body["findings"]
    assert body["regnskapsplikt"] == "ingenRegnskapsplikt"
    assert body["forhaandsfastsetting"] is False
    assert body["aarsresultat"] == "9000.00"
    assert body["skattemessig_resultat"] == "9000.00"
    assert body["naeringstype_forslag"] == "annenNaering"
    assert body["kommunenummer_forslag"] == "0301"
    assert body["naeringsbeskrivelse_forslag"] == "Programmeringstjenester"
    assert body["antall_maaneder_forslag"] == 12
    assert any(item["code"] == "annenNaering" for item in body["naeringstyper"])
    assert body["personinntekt"] is not None
    assert body["personinntekt"]["beregnet_personinntekt"] == "9000.00"
    assert ("privatkonto", "4000.00") in [(c["type"], c["amount"]) for c in body["equity_changes"]]
    assert "formue_enk_overfores" in _codes(body["findings"])

    checked = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={
            "aar": LAST_YEAR,
            "naeringstype": "annenNaering",
            "kommunenummer": "0301",
            "naeringsbeskrivelse": "Programmeringstjenester",
        },
    )
    assert checked.status_code == 200, checked.text
    filing = checked.json()
    assert filing["status"] == "validert"
    assert filing["innsendingstype"] == "ikkeKomplett"
    assert filing["naeringstype"] == "annenNaering"
    assert filing["kommunenummer"] == "0301"
    assert filing["naeringsbeskrivelse"] == "Programmeringstjenester"
    assert filing["antall_maaneder"] == 12
    assert filing["andel_innehaver"] == "100"
    assert filing["skatteetaten_portal_url"].endswith(f"/web/skattemeldingen/{LAST_YEAR}")
    # Never expose or store raw fødselsnummer in the response or envelope.
    assert OWNER_PID not in checked.text

    # Fetch and validate use the owner's fødselsnummer, never the ENK orgnr.
    assert skatteetaten.fetched == [
        f"idporten-api-test.sits.no/api/skattemelding/v2/{LAST_YEAR}/{OWNER_PID}"
    ]
    assert skatteetaten.validated_paths == [
        f"idporten-api-test.sits.no/api/skattemelding/v2/valider/{LAST_YEAR}/{OWNER_PID}"
    ]

    [sent_envelope] = skatteetaten.validated
    assert OWNER_PID.encode() not in sent_envelope
    assert b"<tin>" not in sent_envelope
    assert b"<innsendingstype>ikkeKomplett</innsendingstype>" in sent_envelope
    documents = _envelope_documents(sent_envelope)
    xsd_dir = Path(schema.__file__).parent / "xsd"
    nsp_xml = documents["naeringsspesifikasjon"]
    etree.XMLSchema(
        etree.parse(str(xsd_dir / schema.NAERINGSSPESIFIKASJON[LAST_YEAR]))
    ).assertValid(etree.fromstring(nsp_xml, _PARSER))
    personal_xml = documents["skattemeldingPersonlig"]
    etree.XMLSchema(
        etree.parse(str(xsd_dir / schema.SKATTEMELDING_PERSONLIG[LAST_YEAR]))
    ).assertValid(etree.fromstring(personal_xml, _PARSER))
    # Owner's prefilled personal bank account stays untouched.
    assert b"<tekst>SpareBank 1</tekst>" in personal_xml
    assert b"<tekst>12345678901</tekst>" in personal_xml

    submitted = send(client, company["id"], filing)
    assert submitted.status_code == 200, submitted.text
    sent_body = submitted.json()
    assert sent_body["status"] == "mottatt"
    assert sent_body["innsendingstype"] == "ikkeKomplett"
    assert skatteetaten.created is not None
    assert skatteetaten.created["instanceOwner"] == {"personNumber": OWNER_PID}
    assert skatteetaten.uploads[0][2] == sent_envelope
    assert overview(client, company["id"])["filings"][0]["status"] == "mottatt"


def test_enk_komplett_missing_pid_and_validation_guards(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    enk = books(client, database_url, form="ENK")

    bad_type = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "naeringstype": "finnesIkke"},
    )
    assert bad_type.status_code == 422
    assert bad_type.json()["code"] == "skattemelding_answer_required"

    skatteetaten.pid = None
    no_pid = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "naeringstype": "annenNaering"},
    )
    assert no_pid.status_code == 409
    assert skatteetaten.fetched == []

    skatteetaten.pid = OWNER_PID
    komplett = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "naeringstype": "annenNaering", "innsendingstype": "komplett"},
    )
    assert komplett.status_code == 200, komplett.text
    assert komplett.json()["innsendingstype"] == "komplett"
    assert b"<innsendingstype>komplett</innsendingstype>" in skatteetaten.validated[0]

    # AS still requires ytelser_til_aksjonaerer and rejects ikkeKomplett.
    as_company = _company(client, enk["organization_id"], orgnr="910000012", name="AS Test")
    _post_opening(
        client,
        as_company["id"],
        [_line("1920", debit="30000.00"), _line("2000", credit="30000.00")],
    )
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{as_company['id']}/arsavslutning",
        json={"aar": LAST_YEAR, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text
    _register_snapshot(database_url, as_company["id"], auditor=None, orgnr="910000012")

    missing_ytelser = write(
        client,
        "POST",
        f"/api/v1/companies/{as_company['id']}/skattemelding/kontroll",
        json={"aar": LAST_YEAR},
    )
    assert missing_ytelser.status_code == 422
    assert missing_ytelser.json()["code"] == "skattemelding_answer_required"

    bad_as_mode = write(
        client,
        "POST",
        f"/api/v1/companies/{as_company['id']}/skattemelding/kontroll",
        json={
            "aar": LAST_YEAR,
            "ytelser_til_aksjonaerer": False,
            "innsendingstype": "ikkeKomplett",
        },
    )
    assert bad_as_mode.status_code == 422
    assert bad_as_mode.json()["code"] == "skattemelding_answer_required"


def test_enk_agent_key_approval_flow_and_sibling_isolation(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enk = books(client, database_url, form="ENK")
    base = f"/api/v1/companies/{enk['id']}"
    header = agent_header(client, enk["id"], scopes=("read", "write", "post"))

    held = client.post(
        f"{base}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "naeringstype": "annenNaering", "innsendingstype": "ikkeKomplett"},
        headers=header,
    )
    assert held.status_code == 202, held.text
    assert skatteetaten.validated == []

    async def has_login(db: Any, user: Any, *, purpose: Any = None) -> bool:
        del db, user, purpose
        return True

    monkeypatch.setattr(approvals_api, "has_usable_login", has_login)
    checked = write(
        client,
        "POST",
        f"{base}/godkjenninger/{held.json()['approval_id']}/godkjenn",
        json={"files": []},
    )
    assert checked.status_code == 200, checked.text
    filing = checked.json()["result"]
    assert filing["status"] == "validert"
    assert filing["innsendingstype"] == "ikkeKomplett"

    sibling = _company(
        client, enk["organization_id"], orgnr="910000012", name="Søster ENK", form="ENK"
    )
    isolated = client.get(
        f"/api/v1/companies/{sibling['id']}/skattemelding/innsendinger/{filing['id']}"
    )
    assert isolated.status_code == 404
    assert isolated.json()["code"] == "skattemelding_filing_not_found"


def test_a_year_without_schemas_is_refused(client: TestClient, database_url: str) -> None:
    company = books(client, database_url)
    response = client.get(f"/api/v1/companies/{company['id']}/skattemelding", params={"aar": 2019})
    assert response.status_code == 422
    assert response.json()["code"] == "skattemelding_year_not_supported"


# --- The check ----------------------------------------------------------------------


def test_the_check_sends_the_completed_pair_and_keeps_it(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url)
    response = check(client, company["id"], ytelser=True)
    assert response.status_code == 200, response.text
    filing = response.json()
    assert filing["status"] == "validert"
    assert filing["validation_status"] == "validertOK"
    assert filing["skattemessig_resultat"] == "9000.00"
    assert filing["beregnet_skatt"] == "83820"
    assert filing["ytelser_til_aksjonaerer"] is True
    assert "formue_fra_regnskapet" in _codes(filing["findings"])
    # The person's host, with the person's token: never the machine's.
    assert skatteetaten.fetched == [
        f"idporten-api-test.sits.no/api/skattemelding/v2/{LAST_YEAR}/{ORGNR}"
    ]

    [sent] = skatteetaten.validated
    documents = _envelope_documents(sent)
    nsp = documents["naeringsspesifikasjon"]
    etree.XMLSchema(
        etree.parse(
            str(Path(schema.__file__).parent / "xsd" / schema.NAERINGSSPESIFIKASJON[LAST_YEAR])
        )
    ).assertValid(etree.fromstring(nsp, _PARSER))
    assert f"<partsreferanse>{PARTSNUMMER}</partsreferanse>".encode() in nsp
    melding = documents["skattemeldingUpersonlig"]
    assert b"<formueOgGjeld>" in melding
    assert b">true</harYtelseMellomAksjonaer" in melding

    # And the stored documents are those bytes.
    stored = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}/dokument",
        params={"type": "naeringsspesifikasjon"},
    )
    assert stored.status_code == 200
    assert stored.content == nsp
    whole = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}/dokument",
        params={"type": "forespoersel"},
    )
    assert whole.content == sent

    listed = overview(client, company["id"])["filings"]
    assert [(f["id"], f["matches_books"]) for f in listed] == [(filing["id"], True)]


def test_a_refused_check_is_kept_and_cannot_be_sent(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    skatteetaten.validation_answer = _refused()
    company = books(client, database_url)
    filing = check(client, company["id"]).json()
    assert filing["status"] == "avvist"
    assert filing["reasons"] == ["avvikNaeringsopplysninger"]
    assert [(v["type"], v["is_error"]) for v in filing["veiledninger"]] == [("N_FEIL", True)]
    refused = send(client, company["id"], filing)
    assert refused.status_code == 409
    assert refused.json()["code"] == "skattemelding_not_submittable"
    assert skatteetaten.created is None


# --- The submission -----------------------------------------------------------------


def test_the_checked_envelope_is_what_is_sent(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url)
    filing = check(client, company["id"]).json()

    unconfirmed = send(client, company["id"], filing, skattemessig_resultat="9001.00")
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["code"] == "skattemelding_confirmation_required"

    response = send(client, company["id"], filing)
    assert response.status_code == 200, response.text
    sent = response.json()
    assert sent["status"] == "mottatt"
    assert sent["outcome"] == "Godkjent"
    assert sent["altinn_instance_id"] == INSTANCE_ID
    assert sent["viewer_url"].endswith(f"instansId={INSTANCE_ID}")
    assert [d["data_type"] for d in sent["documents"]] == ["tilbakemelding"]

    assert skatteetaten.created is not None
    assert skatteetaten.created["dataValues"] == {"inntektsaar": str(LAST_YEAR)}
    assert skatteetaten.created["instanceOwner"] == {"organisationNumber": ORGNR}
    [(content_type, disposition, envelope)] = skatteetaten.uploads
    assert content_type == "text/xml"
    assert disposition == "attachment; filename=skattemelding.xml"
    assert envelope == skatteetaten.validated[0]
    assert skatteetaten.process_calls == 2

    answer = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}/dokument",
        params={"type": "tilbakemelding"},
    )
    assert answer.content == ANSWER

    again = send(client, company["id"], filing)
    assert again.status_code == 409
    assert again.json()["code"] == "skattemelding_not_submittable"


def test_books_that_moved_after_the_check_stop_the_submission(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url)
    filing = check(client, company["id"]).json()
    # Reopen the year and book one more cost: the books now say something else.
    reopened = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/arsavslutning/gjenapning",
        json={
            "aar": LAST_YEAR,
            "begrunnelse": "Glemte en faktura fra mars",
            "bekreftet": True,
        },
    )
    assert reopened.status_code in (200, 201), reopened.text
    assert overview(client, company["id"])["filings"][0]["matches_books"] is False
    refused = send(client, company["id"], filing)
    assert refused.status_code == 409
    assert refused.json()["code"] == "skattemelding_changed"
    assert skatteetaten.created is None


def test_a_company_with_a_revisor_stops_at_the_revisor(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url, auditor="Revisjon og Råd AS")
    body = overview(client, company["id"])
    assert body["has_auditor"] is True
    assert body["auditor_name"] == "Revisjon og Råd AS"
    assert "revisor_bekrefter" in _codes(body["findings"])

    filing = check(client, company["id"]).json()
    assert filing["has_auditor"] is True
    nsp = _envelope_documents(skatteetaten.validated[0])["naeringsspesifikasjon"]
    assert b"<skalBekreftesAvRevisor>true</skalBekreftesAvRevisor>" in nsp

    sent = send(client, company["id"], filing).json()
    assert sent["status"] == "hos_revisor"
    assert skatteetaten.created is not None
    assert skatteetaten.created["dataValues"] == {
        "inntektsaar": str(LAST_YEAR),
        "skalBekreftesAvRevisor": "true",
    }
    # The person's own step and no further: the revisor's is the revisor's.
    assert skatteetaten.process_calls == 1

    still = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert still.json()["status"] == "hos_revisor"
    # The revisor confirms, Skatteetaten processes, and the answer arrives.
    skatteetaten.process_calls = 2
    done = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert done.json()["status"] == "mottatt"


def test_a_submission_that_stops_halfway_is_kept(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    skatteetaten.refuse_upload = True
    company = books(client, database_url)
    filing = check(client, company["id"]).json()
    response = send(client, company["id"], filing)
    assert response.status_code == 502
    assert response.json()["code"] == "submission_failed"
    kept = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding/innsendinger/{filing['id']}"
    ).json()
    assert kept["status"] == "feilet"
    assert kept["altinn_instance_id"] == INSTANCE_ID


# --- The walls ----------------------------------------------------------------------


def test_another_company_s_filing_is_not_found(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url)
    filing = check(client, company["id"]).json()
    # The same person keeps a second company: the wall is per company, not per person.
    other = _company(client, company["organization_id"], orgnr="910000012", name="Annen AS")
    response = client.get(
        f"/api/v1/companies/{other['id']}/skattemelding/innsendinger/{filing['id']}"
    )
    assert response.status_code == 404
    assert response.json()["code"] == "skattemelding_filing_not_found"


def test_a_key_reads_the_year_and_asks_its_person_to_file(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    company = books(client, database_url)
    header = agent_header(client, company["id"], scopes=("read",))
    read = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding",
        params={"aar": LAST_YEAR},
        headers=header,
    )
    assert read.status_code == 200, read.text

    refused = client.post(
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
        headers=header,
    )
    # Checking needs post, on the key's own or by asking; this key may do neither.
    assert refused.status_code == 403
    assert refused.json()["code"] == "missing_scope"

    asked = client.post(
        f"/api/v1/companies/{company['id']}/godkjenninger/innsending",
        json={"type": "skattemelding", "aar": LAST_YEAR},
        headers=header | {"Myntos-Note": "Skattemeldingen er klar til kontroll."},
    )
    assert asked.status_code == 200, asked.text
    request = asked.json()
    assert request["filing"] == {
        "type": "skattemelding",
        "aar": LAST_YEAR,
        "termin": None,
        "naering": None,
    }
    assert request["label"] == f"at du sender skattemeldingen for {LAST_YEAR}"

    filing = check(client, company["id"]).json()
    assert send(client, company["id"], filing).status_code == 200
    seen = client.get(
        f"/api/v1/companies/{company['id']}/godkjenninger/{request['id']}", headers=header
    ).json()
    assert seen["status"] == "done"
    again = client.post(
        f"/api/v1/companies/{company['id']}/godkjenninger/innsending",
        json={"type": "skattemelding", "aar": LAST_YEAR},
        headers=header,
    )
    assert again.status_code == 409
    assert again.json()["code"] == "already_filed"


def test_a_key_checks_and_files_only_when_its_person_says_yes(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's rule: an agent may do everything, and nothing leaves Myntos unapproved.

    A key that may post on its own still waits for its person for the check and
    for the filing, and each goes, once approved, with the person's login.
    """
    company = books(client, database_url)
    base = f"/api/v1/companies/{company['id']}"
    header = agent_header(client, company["id"], scopes=("read", "write", "post"))

    held = client.post(
        f"{base}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False},
        headers=header,
    )
    assert held.status_code == 202, held.text
    assert skatteetaten.validated == []
    waiting = client.get(held.headers["Location"]).json()
    assert waiting["label"] == "sende skattemeldingen til kontroll hos Skatteetaten"
    assert (waiting["sends_out"], waiting["needs_id_porten"]) == (True, True)

    async def logged_in(db: Any, user: Any, *, purpose: Any = None) -> bool:
        del db, user, purpose
        return True

    monkeypatch.setattr(approvals_api, "has_usable_login", logged_in)
    checked = write(
        client, "POST", f"{base}/godkjenninger/{waiting['id']}/godkjenn", json={"files": []}
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["status"] == "done"
    filing = checked.json()["result"]
    assert filing["status"] == "validert"
    assert len(skatteetaten.validated) == 1

    held = client.post(
        f"{base}/skattemelding/innsendinger/{filing['id']}/send",
        json={"skattemessig_resultat": filing["skattemessig_resultat"], "bekreftet": True},
        headers=header,
    )
    assert held.status_code == 202, held.text
    assert skatteetaten.uploads == []
    sent = write(
        client,
        "POST",
        f"{base}/godkjenninger/{held.json()['approval_id']}/godkjenn",
        json={"files": []},
    )
    assert sent.json()["status"] == "done", sent.text
    assert sent.json()["result"]["status"] == "mottatt"
    assert len(skatteetaten.uploads) == 1


# --- A wound-up company's last year: the forhåndsfastsetting ---------------------------
#
# Last year, ended on its last day and closed, filed as though it were still
# that autumn: before the ordinary assessment, when Skatteetaten has no melding
# for the year until Myntos asks it to prepare one. The shape of what is sent
# is the one TT02 validated and filed on 2026-10-22.


@pytest.fixture
def before_the_assessment(monkeypatch: pytest.MonkeyPatch) -> date:
    autumn = date(LAST_YEAR, 10, 22)
    monkeypatch.setattr(skattemelding_api, "_today", lambda: autumn)
    return autumn


def wound_up(client: TestClient, database_url: str, *, deleted: bool = False) -> dict[str, Any]:
    """An AS that spent 500, paid the rest to its shareholders on 30 June, and was dissolved."""
    company = winding_up_tests.books(client)
    winding_up_tests.pay_out(client, company["id"])
    assert winding_up_tests.wind_up(client, company["id"]).status_code == 200
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/arsavslutning",
        json={"aar": LAST_YEAR, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text
    _register_snapshot(
        database_url,
        company["id"],
        auditor=None,
        unit={"orgnr": ORGNR, "deleted_on": f"{LAST_YEAR}-08-15"} if deleted else None,
    )
    return company


def check_final(client: TestClient, company_id: int, **body: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/skattemelding/kontroll",
        json={"aar": LAST_YEAR, "ytelser_til_aksjonaerer": False, **body},
    )


def test_a_wound_up_company_files_its_last_year_early(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    before_the_assessment: date,
) -> None:
    skatteetaten.prepare_answer = "OK"
    company = wound_up(client, database_url)
    body = overview(client, company["id"])
    assert body["forhaandsfastsetting"] is True
    assert body["last_day"] == winding_up_tests.LAST_DAY.isoformat()
    assert body["is_over"] is True
    assert body["blocked"] is False, body["findings"]
    assert body["likvidasjonsvederlag_forslag"] == "29500.00"
    assert "utbetaling_ved_opplosning" in _codes(body["findings"])
    assert body["revisor_unknown"] is False

    # The payout is the person's to state; nothing is asked of Skatteetaten
    # without it.
    missing = check_final(client, company["id"])
    assert missing.status_code == 422
    assert missing.json()["code"] == "skattemelding_answer_required"
    assert skatteetaten.fetched == [] and skatteetaten.prepared == 0

    response = check_final(client, company["id"], likvidasjonsvederlag=29500)
    assert response.status_code == 200, response.text
    filing = response.json()
    assert filing["status"] == "validert"
    assert filing["forhaandsfastsetting"] is True
    assert filing["likvidasjonsvederlag"] == 29500
    # Fetched, found nothing, asked Skatteetaten to prepare it, fetched again.
    assert skatteetaten.prepared == 1
    assert len(skatteetaten.fetched) == 2

    [sent] = skatteetaten.validated
    root = etree.fromstring(sent, _PARSER)
    for document in root.iter("{*}dokument"):
        content = base64.b64decode(document.findtext("{*}content") or "")
        namespace = etree.QName(etree.fromstring(content, _PARSER)).namespace
        assert document.findtext("{*}navneromVedForhaandsfastsetting") == namespace
    documents = _envelope_documents(sent)
    xsd = Path(schema.__file__).parent / "xsd"
    melding = documents["skattemeldingUpersonlig"]
    etree.XMLSchema(etree.parse(str(xsd / schema.SKATTEMELDING_UPERSONLIG[LAST_YEAR]))).assertValid(
        etree.fromstring(melding, _PARSER)
    )
    assert b"<forhaandsfastsettingsformattype>aaretsSkattemelding<" in melding
    assert b"<erFulltAvvikletIInntektsaaret><boolsk>true</boolsk>" in melding
    assert b"<likvidasjonsvederlagVedForhaandsfastsetting><beloepSomHeltall>29500<" in melding
    nsp = documents["naeringsspesifikasjon"]
    etree.XMLSchema(etree.parse(str(xsd / schema.NAERINGSSPESIFIKASJON[LAST_YEAR]))).assertValid(
        etree.fromstring(nsp, _PARSER)
    )
    period = etree.fromstring(nsp, _PARSER).find(".//{*}regnskapsperiode")
    assert period is not None
    assert period.findtext("{*}slutt/{*}dato") == winding_up_tests.LAST_DAY.isoformat()

    sent_back = send(client, company["id"], filing)
    assert sent_back.status_code == 200, sent_back.text
    assert skatteetaten.created is not None
    assert skatteetaten.created["dataValues"]["inntektsaar"] == str(LAST_YEAR)
    assert skatteetaten.uploads[0][2] == sent

    # What Skatteetaten was told rests on the last day.
    undo = write(
        client, "POST", f"/api/v1/companies/{company['id']}/arsavslutning/opplosning/angre"
    )
    assert undo.status_code == 409


def test_skatteetaten_prepares_only_for_a_company_registered_as_dissolved(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    before_the_assessment: date,
) -> None:
    skatteetaten.prepare_answer = "PART_HAR_UGYLDIG_STATUS_I_ER"
    company = wound_up(client, database_url)
    refused = check_final(client, company["id"], likvidasjonsvederlag=29500)
    assert refused.status_code == 409
    assert refused.json()["code"] == "skattemelding_not_available"
    assert "Brønnøysundregistrene" in refused.json()["detail"]
    assert skatteetaten.validated == []


def test_a_melding_still_being_prepared_is_asked_for_again(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    before_the_assessment: date,
) -> None:
    skatteetaten.prepare_answer = "OK"
    skatteetaten.never_ready = True
    company = wound_up(client, database_url)
    waiting = check_final(client, company["id"], likvidasjonsvederlag=29500)
    assert waiting.status_code == 409
    assert waiting.json()["code"] == "skattemelding_not_available"
    assert "igjen om litt" in waiting.json()["detail"]


def test_last_years_format_without_prior_schema_is_refused_and_recorded(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 2025 with fjoraaretsSkattemelding needs 2024 schemas (not vendored): refused and logged.
    monkeypatch.setattr(skattemelding_api, "_today", lambda: date(2025, 10, 22))
    skatteetaten.prepare_answer, skatteetaten.prepare_format = "OK", "fjoraaretsSkattemelding"
    company = _wound_up_in_year(
        client, database_url, year=2025, last_day=date(2025, 6, 30), deleted=False
    )
    RECORDER.take()
    refused = check_final(client, company["id"], aar=2025, likvidasjonsvederlag=29500)
    assert refused.status_code == 422
    assert refused.json()["code"] == "skattemelding_year_not_supported"
    detail = refused.json()["detail"]
    assert "skatteetaten.no" not in detail.lower()
    assert "årsoppgjørsprogram" in detail
    assert skatteetaten.validated == []

    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].route == "POST /companies/{company_id}/skattemelding/kontroll"
    assert "unsupported schema year" in recorded[0].template
    assert ORGNR not in recorded[0].template


def _wound_up_in_year(
    client: TestClient,
    database_url: str,
    *,
    year: int,
    last_day: date,
    deleted: bool = True,
) -> dict[str, Any]:
    """An AS wound up and closed on ``last_day`` in ``year`` (e.g. 2026 or 2027)."""
    from tests.test_manuelt_bilag import _post as _post_manual
    from tests.test_manuelt_bilag import _voucher

    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "name": "Oppløst AS",
            "orgnr": ORGNR,
            "organisation_form": "AS",
            "first_financial_year": year,
        },
    )
    assert created.status_code == 201, created.text
    company: dict[str, Any] = created.json()
    opened = _post_opening(
        client,
        company["id"],
        [_line("1920", debit="30000.00"), _line("2000", credit="30000.00")],
    )
    assert opened.status_code == 201, opened.text
    spent = _post_manual(
        client,
        company["id"],
        _voucher(
            [_line("6800", debit="500.00"), _line("1920", credit="500.00")],
            on=date(year, 3, 14),
            description="Gebyrer",
        ),
    )
    assert spent.status_code == 201, spent.text
    paid = _post_manual(
        client,
        company["id"],
        _voucher(
            [_line("2000", debit="29500.00"), _line("1920", credit="29500.00")],
            on=last_day,
            description="Utbetaling til aksjonærene ved oppløsning",
        ),
    )
    assert paid.status_code == 201, paid.text
    ended = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/arsavslutning/opplosning",
        json={"siste_dag": last_day.isoformat(), "bekreftet": True},
    )
    assert ended.status_code == 200, ended.text
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/arsavslutning",
        json={"aar": year, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text
    _register_snapshot(
        database_url,
        company["id"],
        auditor=None,
        unit={"orgnr": ORGNR, "deleted_on": f"{year}-08-15"} if deleted else None,
    )
    return company


def test_a_wound_up_company_files_2026_in_fjoraarets_skattemelding_format(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production 2026 forhåndsfastsetting: fjoraaretsSkattemelding on v5/v6 XSDs, end to end."""
    # Exact production scenario: dissolved July 2026, filing December 2026 while
    # Skatteetaten serves 2026 drafts in fjoraaretsSkattemelding (2025 v5/v6).
    monkeypatch.setattr(skattemelding_api, "_today", lambda: date(2026, 12, 7))
    skatteetaten.prepare_answer = "OK"
    skatteetaten.prepare_format = "fjoraaretsSkattemelding"
    last_day = date(2026, 7, 21)
    company = _wound_up_in_year(client, database_url, year=2026, last_day=last_day, deleted=True)

    overview_resp = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding", params={"aar": 2026}
    )
    assert overview_resp.status_code == 200, overview_resp.text
    body = overview_resp.json()
    assert body["forhaandsfastsetting"] is True
    assert body["is_over"] is True
    assert body["blocked"] is False, body["findings"]
    assert body["revisor_unknown"] is True

    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={
            "aar": 2026,
            "ytelser_til_aksjonaerer": False,
            "likvidasjonsvederlag": 29500,
            "revisor": False,
        },
    )
    assert response.status_code == 200, response.text
    filing = response.json()
    assert filing["status"] == "validert"
    assert filing["forhaandsfastsetting"] is True
    assert filing["likvidasjonsvederlag"] == 29500
    assert skatteetaten.prepared == 1

    [sent] = skatteetaten.validated
    root = etree.fromstring(sent, _PARSER)
    assert root.findtext("{*}inntektsaar") == "2026"
    xsd = Path(schema.__file__).parent / "xsd"
    etree.XMLSchema(etree.parse(str(xsd / schema.REQUEST))).assertValid(root)

    navnerom = [
        doc.findtext("{*}navneromVedForhaandsfastsetting") for doc in root.iter("{*}dokument")
    ]
    assert navnerom == [
        schema.skattemelding_upersonlig(2025).namespace,
        schema.naeringsspesifikasjon(2025).namespace,
    ]
    documents = _envelope_documents(sent)
    melding = documents["skattemeldingUpersonlig"]
    etree.XMLSchema(etree.parse(str(xsd / schema.SKATTEMELDING_UPERSONLIG[2025]))).assertValid(
        etree.fromstring(melding, _PARSER)
    )
    assert b"<inntektsaar>2026</inntektsaar>" in melding
    assert b"<forhaandsfastsettingsformattype>fjoraaretsSkattemelding<" in melding
    assert b"<erFulltAvvikletIInntektsaaret><boolsk>true</boolsk>" in melding
    assert b"<likvidasjonsvederlagVedForhaandsfastsetting><beloepSomHeltall>29500<" in melding

    nsp = documents["naeringsspesifikasjon"]
    etree.XMLSchema(etree.parse(str(xsd / schema.NAERINGSSPESIFIKASJON[2025]))).assertValid(
        etree.fromstring(nsp, _PARSER)
    )
    nsp_root = etree.fromstring(nsp, _PARSER)
    assert nsp_root.findtext("{*}inntektsaar") == "2026"
    period = nsp_root.find(".//{*}regnskapsperiode")
    assert period is not None
    assert period.findtext("{*}slutt/{*}dato") == last_day.isoformat()

    # matches_books must hash against the stored schema_year (2025), not 2026!
    listed = client.get(
        f"/api/v1/companies/{company['id']}/skattemelding", params={"aar": 2026}
    ).json()
    assert [(f["id"], f["matches_books"]) for f in listed["filings"]] == [(filing["id"], True)]

    # Submission must succeed (not 409 skattemelding_changed) and upload exact bytes.
    sent_back = send(client, company["id"], filing)
    assert sent_back.status_code == 200, sent_back.text
    assert sent_back.json()["status"] == "mottatt"
    assert skatteetaten.created is not None
    assert skatteetaten.created["dataValues"]["inntektsaar"] == "2026"
    assert skatteetaten.uploads[0][2] == sent


def test_a_wound_up_company_in_unvendored_next_year_files_on_previous_schema(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In early year N+1 (e.g. 2027) before year N+1's XSD exists, dissolved AS files on year N."""
    next_year = max(service.supported_years()) + 1
    prev_year = next_year - 1
    last_day = date(next_year, 6, 30)
    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(next_year, 9, 15))
    monkeypatch.setattr(skattemelding_api, "_today", lambda: date(next_year, 9, 15))
    skatteetaten.prepare_answer = "OK"
    skatteetaten.prepare_format = "fjoraaretsSkattemelding"
    company = _wound_up_in_year(
        client, database_url, year=next_year, last_day=last_day, deleted=False
    )

    # Default overview opens directly on the dissolution year and lists it as supported.
    overview_resp = client.get(f"/api/v1/companies/{company['id']}/skattemelding")
    assert overview_resp.status_code == 200, overview_resp.text
    body = overview_resp.json()
    assert body["year"] == next_year
    assert next_year in body["supported_years"]
    assert body["forhaandsfastsetting"] is True
    assert body["blocked"] is False, body["findings"]

    # Check validates against prev_year XSDs while keeping inntektsaar = next_year.
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={
            "aar": next_year,
            "ytelser_til_aksjonaerer": False,
            "likvidasjonsvederlag": 29500,
        },
    )
    assert response.status_code == 200, response.text
    filing = response.json()
    assert filing["status"] == "validert"
    [sent] = skatteetaten.validated
    xsd = Path(schema.__file__).parent / "xsd"
    documents = _envelope_documents(sent)
    etree.XMLSchema(etree.parse(str(xsd / schema.SKATTEMELDING_UPERSONLIG[prev_year]))).assertValid(
        etree.fromstring(documents["skattemeldingUpersonlig"], _PARSER)
    )
    etree.XMLSchema(etree.parse(str(xsd / schema.NAERINGSSPESIFIKASJON[prev_year]))).assertValid(
        etree.fromstring(documents["naeringsspesifikasjon"], _PARSER)
    )

    sent_back = send(client, company["id"], filing)
    assert sent_back.status_code == 200, sent_back.text
    assert skatteetaten.created is not None
    assert skatteetaten.created["dataValues"]["inntektsaar"] == str(next_year)

    # If Skatteetaten had already switched to aaretsSkattemelding for next_year,
    # Myntos refuses cleanly AND records an ERROR in RECORDER.
    skatteetaten.prepare_format = "aaretsSkattemelding"
    RECORDER.take()
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={
            "aar": next_year,
            "ytelser_til_aksjonaerer": False,
            "likvidasjonsvederlag": 29500,
        },
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "skattemelding_year_not_supported"
    assert "skatteetaten.no" not in refused.json()["detail"].lower()
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert "unsupported schema year" in recorded[0].template


def test_forhaandsfastsetting_rebuild_blocked_by_last_years_code_list_records_error(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 2026-only post stops fjoraaretsSkattemelding cleanly and logs ERROR."""
    monkeypatch.setattr(skattemelding_api, "_today", lambda: date(2026, 12, 7))
    skatteetaten.prepare_answer = "OK"
    skatteetaten.prepare_format = "fjoraaretsSkattemelding"
    company = _wound_up_in_year(
        client, database_url, year=2026, last_day=date(2026, 7, 21), deleted=False
    )
    real_posts = codes.posts
    # Account 6800 maps to annenDriftskostnad/6995 in Myntos's default chart.
    posts_2025_missing = {
        k: v for k, v in real_posts(2025).items() if k != ("annenDriftskostnad", "6995")
    }
    monkeypatch.setattr(
        codes,
        "posts",
        lambda year: posts_2025_missing if year == 2025 else real_posts(year),
    )
    RECORDER.take()
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/kontroll",
        json={
            "aar": 2026,
            "ytelser_til_aksjonaerer": False,
            "likvidasjonsvederlag": 29500,
        },
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "skattemelding_not_ready"
    assert "2025" in refused.json()["detail"]
    assert skatteetaten.validated == []
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert "forhåndsfastsetting rebuild" in recorded[0].template


def test_validation_rejection_records_server_error_without_pii(
    client: TestClient, database_url: str, skatteetaten: Skatteetaten
) -> None:
    """Skatteetaten validertMedFeil lands in RECORDER with static template and zero PII."""
    skatteetaten.validation_answer = _refused()
    company = books(client, database_url)
    RECORDER.take()
    response = check(client, company["id"])
    assert response.status_code == 200
    assert response.json()["status"] == "avvist"

    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].route == "POST /companies/{company_id}/skattemelding/kontroll"
    assert recorded[0].template.startswith("Skatteetaten rejected skattemelding validation")
    assert ORGNR not in recorded[0].template
    assert "Noe stemmer ikke" not in recorded[0].template


def test_a_deleted_company_is_asked_about_its_revisor(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,
    before_the_assessment: date,
) -> None:
    skatteetaten.prepare_answer = "OK"
    company = wound_up(client, database_url, deleted=True)
    body = overview(client, company["id"])
    # The register's empty role list for a deleted company is not "no revisor".
    assert body["revisor_unknown"] is True
    assert body["has_auditor"] is None
    assert "revisor_ukjent_slettet" in _codes(body["findings"])
    assert body["blocked"] is False

    unanswered = check_final(client, company["id"], likvidasjonsvederlag=29500)
    assert unanswered.status_code == 422
    assert unanswered.json()["code"] == "skattemelding_answer_required"

    answered = check_final(client, company["id"], likvidasjonsvederlag=29500, revisor=False)
    assert answered.status_code == 200, answered.text
    assert answered.json()["has_auditor"] is False
    listed = overview(client, company["id"])
    assert listed["revisor_unknown"] is True
    assert [f["matches_books"] for f in listed["filings"]] == [True]


# --- AS Maskinporten systembruker validation ----------------------------------------


def _enable_systemuser_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "938193045")
    monkeypatch.setenv("ALTINN_SYSTEM_NAME", "myntos")
    monkeypatch.setenv("ALTINN_SYSTEM_REDIRECT_URL", "https://myntos.no/organisasjon/")
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "f8293b48-86b5-466c-9823-526b1b619434")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA"}')
    get_settings.cache_clear()


class _RecordingTokenProvider:
    def __init__(self, issued: str = "sysuser-mp-token") -> None:
        self.issued = issued
        self.calls: list[dict[str, Any]] = []

    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "scopes": tuple(scopes),
                "consumer_org": consumer_org,
                "systemuser_org": systemuser_org,
                "external_ref": external_ref,
            }
        )
        return self.issued


def test_year_overview_reports_systembruker_approved_for_as_only(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_company = books(client, database_url, form="AS")
    _enable_systemuser_env(monkeypatch)

    # No systembruker row yet -> False.
    assert overview(client, as_company["id"])["systembruker_approved"] is False

    # Approved row WITHOUT SKATTEMELDING_RESOURCE -> False.
    insert_system_user(
        client,
        as_company["id"],
        status="accepted",
        resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
        external_ref="as-no-sm",
    )
    assert overview(client, as_company["id"])["systembruker_approved"] is False

    # Pending (non-accepted) row WITH SKATTEMELDING_RESOURCE -> False.
    insert_system_user(
        client,
        as_company["id"],
        status="new",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="as-pending-sm",
    )
    assert overview(client, as_company["id"])["systembruker_approved"] is False

    # Approved row WITH SKATTEMELDING_RESOURCE -> True.
    insert_system_user(
        client,
        as_company["id"],
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="as-approved-sm",
    )
    assert overview(client, as_company["id"])["systembruker_approved"] is True

    # If deployment Maskinporten systembruker config is missing -> False.
    monkeypatch.delenv("MASKINPORTEN_CLIENT_ID")
    get_settings.cache_clear()
    assert overview(client, as_company["id"])["systembruker_approved"] is False
    _enable_systemuser_env(monkeypatch)

    # ENK ALWAYS reports systembruker_approved=False even with an accepted row.
    enk = _company(
        client,
        as_company["organization_id"],
        orgnr="910000012",
        name="Nordmann ENK",
        form="ENK",
    )
    insert_system_user(
        client,
        enk["id"],
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="enk-approved-sm",
    )
    assert overview(client, enk["id"])["systembruker_approved"] is False


def test_as_kontroll_async_poll_and_hent_fjoraret_use_systembruker_without_id_porten(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AS with approved systembruker validates, polls async jobs, and fetches prior year
    via Maskinporten without ID-porten, while /send strictly requires personal ID-porten."""
    _enable_systemuser_env(monkeypatch)
    company = books(client, database_url, form="AS")
    ext_ref = "myntos-as-sysuser-ref"
    insert_system_user(
        client,
        company["id"],
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref=ext_ref,
    )

    provider = _RecordingTokenProvider()
    seen_requests: list[tuple[str, str, str, str | None]] = []
    async_poll_state = {"calls": 0}
    async_job_id = "sysuser-async-job-1"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen_requests.append(
            (request.method, request.url.host, path, request.headers.get("authorization"))
        )
        if request.method == "POST" and "/valider/asynkron/" in path:
            return httpx.Response(202, json={"jobbId": async_job_id})
        if request.method == "GET" and path.endswith(f"/valider/asynkron/{async_job_id}"):
            async_poll_state["calls"] += 1
            if async_poll_state["calls"] == 1:
                return httpx.Response(202, json={"status": "running"})
            return httpx.Response(
                200,
                content=ACCEPTED,
                headers={"content-type": "application/xml"},
            )
        if request.method == "POST" and "/valider/" in path:
            return httpx.Response(200, content=ACCEPTED)
        if request.method == "GET" and path.startswith("/api/skattemelding/v2/"):
            year = int(path.rstrip("/").split("/")[-2])
            return httpx.Response(200, content=_utkast(year))
        raise AssertionError(f"unexpected {request.method} {request.url}")

    monkeypatch.setattr(
        client_module,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(
        client_module,
        "build_client",
        lambda settings=None: SkattemeldingClient(
            token_provider=provider,
            base_url=API_URL,
            idporten_base_url=IDPORTEN_URL,
            app=AppInstanceClient(APP_URL),
        ),
    )

    async def no_idporten(
        db: Any, user: Any, *, missing: str, purpose: Any = None
    ) -> tuple[Any, str]:
        del db, user, purpose
        raise HTTPException(status_code=409, detail=missing)

    monkeypatch.setattr(skattemelding_api, "government_login_for", no_idporten)

    # 1. Synchronous AS validation succeeds via Maskinporten systembruker (api-test.sits.no).
    checked = check(client, company["id"], ytelser=False)
    assert checked.status_code == 200, checked.text
    filing = checked.json()
    assert filing["status"] == "validert"
    assert len(provider.calls) == 2  # fetch + validate
    for call in provider.calls:
        assert call["scopes"] == (client_module.SCOPE,)
        assert call["systemuser_org"] == ORGNR
        assert call["external_ref"] == ext_ref
    assert [req[1] for req in seen_requests] == ["api-test.sits.no", "api-test.sits.no"]
    assert all(req[3] == "Bearer sysuser-mp-token" for req in seen_requests)

    # 2. Final submission MUST STILL require personal ID-porten (409), never systembruker.
    refused_send = send(client, company["id"], filing)
    assert refused_send.status_code == 409

    # 3. Asynchronous validation start + polling succeed via systembruker without ID-porten.
    monkeypatch.setenv("SKATTEMELDING_ASYNC_THRESHOLD_BYTES", "10")
    get_settings.cache_clear()
    provider.calls.clear()
    seen_requests.clear()

    started = check(client, company["id"], ytelser=False)
    assert started.status_code == 202, started.text
    assert started.json()["job_id"] == async_job_id

    poll_url = (
        f"/api/v1/companies/{company['id']}/skattemelding/{LAST_YEAR}"
        f"/validering-jobb/{async_job_id}/oppdater"
    )
    poll_one = write(client, "POST", poll_url)
    assert poll_one.status_code == 200, poll_one.text
    assert poll_one.json()["status"] == "running"
    poll_two = write(client, "POST", poll_url)
    assert poll_two.status_code == 200, poll_two.text
    assert poll_two.json()["status"] == "completed"
    assert poll_two.json()["filing"]["status"] == "validert"
    assert len(provider.calls) == 4  # fetch + async_start + poll1 + poll2
    assert all(
        c["systemuser_org"] == ORGNR and c["external_ref"] == ext_ref for c in provider.calls
    )
    assert all(req[1] == "api-test.sits.no" for req in seen_requests)

    # 4. Prior-year fetch (hent-fjoraret) succeeds via systembruker without ID-porten.
    provider.calls.clear()
    seen_requests.clear()
    prior_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/skattemelding/hent-fjoraret",
        json={"aar": LAST_YEAR},
    )
    assert prior_resp.status_code == 200, prior_resp.text
    assert prior_resp.json()["source"] == "skatteetaten_api"
    assert provider.calls == [
        {
            "scopes": (client_module.SCOPE,),
            "consumer_org": None,
            "systemuser_org": ORGNR,
            "external_ref": ext_ref,
        }
    ]
    assert seen_requests == [
        (
            "GET",
            "api-test.sits.no",
            f"/api/skattemelding/v2/fastsatt/{LAST_YEAR - 1}/{ORGNR}",
            "Bearer sysuser-mp-token",
        )
    ]

    # 5. If an active ID-porten login IS present, it takes precedence over systembruker.
    monkeypatch.delenv("SKATTEMELDING_ASYNC_THRESHOLD_BYTES")
    get_settings.cache_clear()
    provider.calls.clear()
    seen_requests.clear()

    async def has_idporten(
        db: Any, user: Any, *, missing: str, purpose: Any = None
    ) -> tuple[Any, str]:
        del db, user, missing, purpose
        return SimpleNamespace(pid=OWNER_PID), "person-token"

    monkeypatch.setattr(skattemelding_api, "government_login_for", has_idporten)
    with_idp = check(client, company["id"], ytelser=False)
    assert with_idp.status_code == 200, with_idp.text
    assert provider.calls == []
    assert all(req[1] == "idporten-api-test.sits.no" for req in seen_requests)
    assert all(req[3] == "Bearer person-token" for req in seen_requests)


def test_as_without_systembruker_and_enk_with_systembruker_still_require_id_porten(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AS without approved systembruker and ENK (even with systembruker) both return 409."""
    _enable_systemuser_env(monkeypatch)
    as_company = books(client, database_url, form="AS")
    enk = _company(
        client,
        as_company["organization_id"],
        orgnr="910000012",
        name="ENK Uten Systembrukerbruk",
        form="ENK",
    )
    _post_opening(
        client,
        enk["id"],
        [_line("1920", debit="30000.00"), _line("2050", credit="30000.00")],
    )
    closed_enk = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/arsavslutning",
        json={"aar": LAST_YEAR, "bekreftet": True},
    )
    assert closed_enk.status_code == 201, closed_enk.text
    _register_snapshot(database_url, enk["id"], auditor=None, orgnr="910000012")
    # Even if an ENK somehow holds an approved systembruker for skattemelding, it must not be used.
    insert_system_user(
        client,
        enk["id"],
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="enk-should-not-use",
    )

    provider = _RecordingTokenProvider()
    monkeypatch.setattr(
        client_module,
        "build_client",
        lambda settings=None: SkattemeldingClient(
            token_provider=provider,
            base_url=API_URL,
            idporten_base_url=IDPORTEN_URL,
            app=AppInstanceClient(APP_URL),
        ),
    )

    async def no_idporten(
        db: Any, user: Any, *, missing: str, purpose: Any = None
    ) -> tuple[Any, str]:
        del db, user, purpose
        raise HTTPException(status_code=409, detail=missing)

    monkeypatch.setattr(skattemelding_api, "government_login_for", no_idporten)

    # AS without systembruker: all three endpoints require ID-porten (409).
    as_job = insert_skattemelding_validation_job(client, as_company["id"], year=LAST_YEAR)
    assert check(client, as_company["id"]).status_code == 409
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{as_company['id']}/skattemelding/hent-fjoraret",
            json={"aar": LAST_YEAR},
        ).status_code
        == 409
    )
    as_poll = (
        f"/api/v1/companies/{as_company['id']}/skattemelding/{LAST_YEAR}"
        f"/validering-jobb/{as_job}/oppdater"
    )
    assert write(client, "POST", as_poll).status_code == 409

    # ENK even WITH approved systembruker: all three endpoints require ID-porten (409).
    enk_job = insert_skattemelding_validation_job(client, enk["id"], year=LAST_YEAR)
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{enk['id']}/skattemelding/kontroll",
            json={"aar": LAST_YEAR, "naeringstype": "annenNaering"},
        ).status_code
        == 409
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{enk['id']}/skattemelding/hent-fjoraret",
            json={"aar": LAST_YEAR},
        ).status_code
        == 409
    )
    enk_poll = (
        f"/api/v1/companies/{enk['id']}/skattemelding/{LAST_YEAR}"
        f"/validering-jobb/{enk_job}/oppdater"
    )
    assert write(client, "POST", enk_poll).status_code == 409
    assert provider.calls == []
