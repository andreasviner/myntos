"""The MVA-melding over HTTP: a period from real vouchers to a stored receipt.

Skatteetaten and Altinn are stubbed at the same seam the integration tests use
(the module-level ``_client`` functions), and the ID-porten login is replaced by
a token, so everything between the ledger and the wire runs for real: the
melding is built from vouchers the register posted, sent, settled, and its
receipt is stored through the same storage the bilag archive uses.

What these assert is mostly what a person cannot see going wrong. That the
melding sent is byte for byte the one that was checked. That a ledger that moved
after the check stops the submission. That a failure halfway through Altinn is
recorded rather than rolled back with the request. That the settlement moves
exactly the period's VAT, and that a correction moves only the difference.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1 import mva as mva_api
from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.ledger.errors import ClosedFinancialYearError
from myntos.domain.ledger.models import (
    Account,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations.altinn import instances as instances_module
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.altinn.tokens import AltinnError, AltinnToken
from myntos.integrations.skatteetaten import mva as mva_module
from myntos.integrations.skatteetaten.mva import METADATA_DATA_TYPE, MvaMeldingClient
from tests.conftest import join_company, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "mva"
LAST_YEAR = utc_now().year - 1
ORGNR = "910000004"
VALIDATION_URL = "https://idporten-api-sbstest.sits.no"
APP_URL = "https://skd.apps.tt02.altinn.no/skd/mva-melding-innsending-v1"
PARTY_ID = 50001337
INSTANCE_GUID = "6c9e1b1a-3a3c-4a1e-9b3f-2f0a7d5c8e11"
INSTANCE_ID = f"{PARTY_ID}/{INSTANCE_GUID}"
RECEIPT = b"%PDF-1.7 kvittering"

CLEAN = (FIXTURES / "valideringsresultat.xml").read_bytes()
REFUSED = (
    b'<valideringsresultat xmlns="no:skatteetaten:fastsetting:avgift:mva:valideringsresultat:v1">'
    b"<avvikVedMeldingslevering>ugyldig skattemelding</avvikVedMeldingslevering>"
    b"<avvik><stiTilAvvik>//mvaSpesifikasjonslinje[1]</stiTilAvvik><avviksinformasjon>"
    b"<begrunnelse>Feil sats</begrunnelse><avvikstype>ugyldig skattemelding</avvikstype>"
    b"<avvikKode>X1</avvikKode><regelDefinisjon>sats</regelDefinisjon></avviksinformasjon>"
    b"</avvik></valideringsresultat>"
)
WARNING = (
    b'<valideringsresultat xmlns="no:skatteetaten:fastsetting:avgift:mva:valideringsresultat:v1">'
    b"<avvikVedMeldingslevering>avvikende skattemelding</avvikVedMeldingslevering>"
    b"<avvik><stiTilAvvik>//mvaSpesifikasjonslinje[1]</stiTilAvvik><avviksinformasjon>"
    b"<begrunnelse>Uvanlig fradrag, legg gjerne ved merknad</begrunnelse>"
    b"<avvikstype>avvikende skattemelding</avvikstype>"
    b"<avvikKode>W1</avvikKode><regelDefinisjon>fradrag</regelDefinisjon></avviksinformasjon>"
    b"</avvik></valideringsresultat>"
)


@dataclass
class Skatteetaten:
    """The validation endpoint and the MVA app, in one stub."""

    validation_answer: bytes = CLEAN
    validated: list[bytes] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    envelope: bytes | None = None
    melding: bytes | None = None
    process_calls: int = 0
    # Make the n-th process/next answer 409, as the app does when it refuses.
    refuse_process_at: int | None = None
    # Make creating the instance answer 500, as production did on 2026-11-02.
    refuse_instance: bool = False
    # Feedback documents appear once the second process/next has run.
    feedback: bool = True

    def elements(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = [
            {"id": "envelope", "dataType": METADATA_DATA_TYPE, "contentType": "application/xml"}
        ]
        if self.melding is not None:
            found.append({"id": "melding", "dataType": "mvamelding", "contentType": "text/xml"})
        if self.feedback and self.process_calls >= 2:
            found += [
                {
                    "id": "fb-1",
                    "dataType": "valideringsresultat",
                    "contentType": "text/xml",
                    "filename": "valideringsresultat.xml",
                },
                {
                    "id": "fb-2",
                    "dataType": "betalingsinformasjon",
                    "contentType": "text/xml",
                    "filename": "betalingsinformasjon.xml",
                },
                {
                    "id": "fb-3",
                    "dataType": "kvittering",
                    "contentType": "application/pdf",
                    "filename": "kvittering.pdf",
                },
            ]
        return found

    def instance(self) -> dict[str, Any]:
        ended = self.process_calls >= 2
        return {
            "id": INSTANCE_ID,
            "data": self.elements(),
            "process": (
                {"ended": datetime.now(UTC).isoformat()}
                if ended
                else {"currentTask": {"elementId": "Task_1"}}
            ),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if path.endswith("/mva-melding/valider"):
            self.validated.append(request.content)
            return httpx.Response(200, content=self.validation_answer)
        if request.method == "POST" and path.endswith("/instances"):
            if self.refuse_instance:
                return httpx.Response(
                    500, text='"Instantiation of appId skd/mva-melding-innsending-v1 failed"'
                )
            return httpx.Response(201, json=self.instance())
        if request.method == "PUT" and path.endswith("/data/envelope"):
            self.envelope = request.content
            return httpx.Response(200, json=self.elements()[0])
        if request.method == "POST" and path.endswith("/data"):
            self.melding = request.content
            return httpx.Response(201, json=self.elements()[1])
        if request.method == "PUT" and path.endswith("/process/next"):
            self.process_calls += 1
            if self.refuse_process_at == self.process_calls:
                return httpx.Response(409, text="Valideringsfeil: Ugyldig mva-melding")
            return httpx.Response(200, json=self.instance())
        if request.method == "GET" and path.endswith(f"/instances/{INSTANCE_ID}"):
            return httpx.Response(200, json=self.instance())
        if request.method == "GET" and "/data/fb-" in path:
            documents = {
                "fb-1": CLEAN,
                "fb-2": (FIXTURES / "betalingsinformasjon.xml").read_bytes(),
                "fb-3": RECEIPT,
            }
            return httpx.Response(200, content=documents[path.rsplit("/", 1)[-1]])
        raise AssertionError(f"unexpected {request.method} {request.url}")


@pytest.fixture
def skatteetaten(monkeypatch: pytest.MonkeyPatch) -> Skatteetaten:
    stub = Skatteetaten()

    def stub_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(stub))

    monkeypatch.setattr(mva_module, "_client", stub_client)
    monkeypatch.setattr(instances_module, "_client", stub_client)
    monkeypatch.setattr(
        mva_module,
        "build_client",
        lambda settings=None: MvaMeldingClient(
            validation_base_url=VALIDATION_URL, app=AppInstanceClient(APP_URL)
        ),
    )

    async def logged_in(
        db: Any, user: Any, *, missing: str, purpose: Any = None
    ) -> tuple[None, str]:
        del db, user, missing, purpose
        return None, "person-token"

    async def exchanged(token: str) -> AltinnToken:
        assert token == "person-token"
        return AltinnToken(value="altinn-token", usable_until=utc_now() + timedelta(minutes=5))

    monkeypatch.setattr(mva_api, "government_login_for", logged_in)
    monkeypatch.setattr(mva_api, "exchange_id_porten_token", exchanged)
    return stub


# --- Books to file from -----------------------------------------------------------


def books(client: TestClient, *, vat_registered: bool = True) -> dict[str, Any]:
    session = register(client)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Fjordferje AS",
            "first_financial_year": LAST_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def book(
    client: TestClient,
    company_id: int,
    type_code: str,
    gross: str,
    *,
    on: date | None = None,
    tax_code: str | None = None,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": (on or date(LAST_YEAR, 2, 10)).isoformat(),
            "gross_amount": gross,
            "description": type_code,
            "tax_code": tax_code,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def first_period(client: TestClient, company_id: int) -> dict[str, Any]:
    response = client.get(
        f"/api/v1/companies/{company_id}/mva/termin", params={"aar": LAST_YEAR, "termin": 1}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def check(client: TestClient, company_id: int, **extra: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/termin/kontroll",
        json={"aar": LAST_YEAR, "termin": 1, **extra},
    )


def send(client: TestClient, company_id: int, filing: dict[str, Any], **override: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/innsendinger/{filing['id']}/send",
        json={
            "fastsatt_merverdiavgift": filing["fastsatt_merverdiavgift"],
            "bekreftet": True,
            **override,
        },
    )


def settlement_lines(client: TestClient, company_id: int) -> list[tuple[str, str, str]]:
    """Every line in the MVA journal, read straight from the database."""
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def read() -> list[tuple[str, str, str]]:
        sessions = override()
        session = await sessions.__anext__()
        rows = await session.execute(
            select(Account.account_number, TransactionLine.debit, TransactionLine.credit)
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company_id, Journal.journal_id == "MVA")
            .order_by(Transaction.id, TransactionLine.record_id)
        )
        found = [(str(n), str(d), str(c)) for n, d, c in rows]
        await sessions.aclose()
        return found

    portal = client.portal
    assert portal is not None
    return portal.call(read)


def lock_financial_year(client: TestClient, company_id: int, year: int) -> None:
    """Mark ``year`` closed on the test database session."""
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def lock() -> None:
        sessions = override()
        session = await sessions.__anext__()
        fy = await session.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company_id,
                FinancialYear.year == year,
            )
        )
        assert fy is not None
        fy.closed_at = utc_now()
        await session.commit()
        await sessions.aclose()

    portal = client.portal
    assert portal is not None
    portal.call(lock)


# --- Reading a period -------------------------------------------------------------


def test_the_overview_shows_every_period_with_what_the_ledger_says(client: TestClient) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")
    # In the third period, so it must not reach the first.
    book(client, company["id"], "salg_hoy_sats", "1000.00", on=date(LAST_YEAR, 5, 2))

    overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["settings"]["period_type"] == "toMaaneder"
    assert [row["name"] for row in body["periods"]][:2] == ["januar-februar", "mars-april"]
    first = body["periods"][0]
    assert first["fastsatt_merverdiavgift"] == "2250.00"
    assert first["is_over"] is True
    assert first["status"] is None
    assert body["periods"][2]["fastsatt_merverdiavgift"] == "200.00"


def test_the_period_shows_every_line_and_agrees_with_the_vat_accounts(client: TestClient) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "salg_lav_sats", "1120.00")
    book(client, company["id"], "varekjop", "1250.00")
    period = first_period(client, company["id"])

    lines = [(ln["mva_kode"], ln["grunnlag"], ln["merverdiavgift"]) for ln in period["lines"]]
    assert lines == [
        ("3", "10000.00", "2500.00"),
        # 33, not 32: the 12 % code, now that 32 is fish.
        ("33", "1000.00", "120.00"),
        ("1", None, "-250.00"),
    ]
    assert period["output_vat"] == "2620.00"
    assert period["input_vat"] == "250.00"
    assert period["fastsatt_merverdiavgift"] == "2370.00"
    assert period["reconciliation"]["difference"] == "0.00"
    assert period["blockers"] == []
    # The test settings configure no MVA app, and the page is told so.
    assert period["submission_available"] is False
    expected = Termin(PeriodType.TO_MAANEDER, LAST_YEAR, 1).deadline(Meldingskategori.ALMINNELIG)
    assert period["deadline"] == expected.isoformat()
    assert expected >= date(LAST_YEAR, 4, 10)


def test_border_vat_on_a_tollpass_is_a_deduction_and_stays_in_the_register(
    client: TestClient,
) -> None:
    """Code 14: the whole bill is VAT, booked to 2710, and shown as a payment."""
    company = books(client)
    entry = book(client, company["id"], "mva_innforsel", "2500.00")
    assert entry["account_number"] == "2710"
    assert entry["vat_amount"] == "2500.00"
    assert entry["net_amount"] == "0.00"
    listed = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    assert entry["id"] in {item["id"] for item in listed}

    period = first_period(client, company["id"])
    assert [(ln["mva_kode"], ln["merverdiavgift"]) for ln in period["lines"]] == [
        ("14", "-2500.00")
    ]
    assert period["reconciliation"]["difference"] == "0.00"


def test_an_import_is_reported_on_both_sides(client: TestClient) -> None:
    company = books(client)
    book(client, company["id"], "datakostnad", "1000.00", tax_code="86")
    period = first_period(client, company["id"])
    assert [(ln["mva_kode"], ln["side"], ln["merverdiavgift"]) for ln in period["lines"]] == [
        ("86", "utgaaende", "250.00"),
        ("86", "inngaaende", "-250.00"),
    ]
    assert period["fastsatt_merverdiavgift"] == "0.00"


def test_an_unregistered_company_is_told_why_it_files_nothing(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client, vat_registered=False)
    period = first_period(client, company["id"])
    assert [b["code"] for b in period["blockers"]] == ["not_vat_registered"]
    refused = check(client, company["id"])
    assert refused.status_code == 409
    assert refused.json()["code"] == "not_vat_registered"
    assert skatteetaten.validated == []


def test_a_period_still_running_cannot_be_filed(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client)
    this_year = utc_now().year
    last_index = 6
    response = client.get(
        f"/api/v1/companies/{company['id']}/mva/termin",
        params={"aar": this_year, "termin": last_index},
    )
    assert response.status_code == 200, response.text
    assert "period_not_over" in [b["code"] for b in response.json()["blockers"]]
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/kontroll",
        json={"aar": this_year, "termin": last_index},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "period_not_over"


def test_the_melding_can_be_downloaded_for_upload_by_hand(client: TestClient) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    response = client.get(
        f"/api/v1/companies/{company['id']}/mva/termin/xml",
        params={"aar": LAST_YEAR, "termin": 1},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert b"<mvaKode>3</mvaKode>" in response.content
    assert f"<organisasjonsnummer>{ORGNR}</organisasjonsnummer>".encode() in response.content


# --- Checking and filing ----------------------------------------------------------


def test_a_period_is_checked_filed_settled_and_its_receipt_kept(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")
    assert first_period(client, company["id"])["submission_available"] is True

    checked = check(client, company["id"], merknad="Første melding")
    assert checked.status_code == 200, checked.text
    filing = checked.json()
    assert filing["status"] == "validert"
    assert filing["validation_blocks"] is False
    assert filing["fastsatt_merverdiavgift"] == "2250.00"
    assert len(skatteetaten.validated) == 1
    assert b"<merknad><beskrivelse>F" in skatteetaten.validated[0]

    sent = send(client, company["id"], filing)
    assert sent.status_code == 200, sent.text
    filed = sent.json()
    assert filed["status"] == "mottatt"
    assert filed["altinn_instance_id"] == INSTANCE_ID
    assert filed["submitted_by_name"] == "Kari Nordmann"

    # Exactly the bytes that were checked, not a fresh build of the same thing.
    assert skatteetaten.melding == skatteetaten.validated[0]
    assert skatteetaten.envelope is not None
    assert f"<organisasjonsnummer>{ORGNR}</organisasjonsnummer>".encode() in skatteetaten.envelope
    assert b"januar-februar" in skatteetaten.envelope
    assert skatteetaten.process_calls == 2

    assert filed["payment_kid"] == "99999999999999"
    assert {d["data_type"] for d in filed["documents"]} == {
        "valideringsresultat",
        "betalingsinformasjon",
        "kvittering",
    }
    receipt = client.get(
        f"/api/v1/companies/{company['id']}/mva/innsendinger/{filed['id']}/dokument",
        params={"type": "kvittering"},
    )
    assert receipt.status_code == 200
    assert receipt.content == RECEIPT

    # 2500 of output and 250 of input moved onto 2740 as 2250 owed.
    assert settlement_lines(client, company["id"]) == [
        ("2700", "2500.00", "0.00"),
        ("2710", "0.00", "250.00"),
        ("2740", "0.00", "2250.00"),
    ]
    # The year's VAT is still the year's, and the overview still says it is
    # owed: filed is not paid, and 2740 holds it until the payment clears it.
    summary = client.get(
        f"/api/v1/companies/{company['id']}/cashflow/summary",
        params={"financial_year": LAST_YEAR},
    ).json()
    assert summary["output_vat"] == "2500.00"
    assert summary["vat_position"] == "2250.00"

    overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
    first = overview.json()["periods"][0]
    assert first["status"] == "mottatt"
    assert first["changed_since_filed"] is False


def test_a_ledger_that_moved_after_the_check_is_not_filed(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    book(client, company["id"], "varekjop", "1250.00")
    # The page knows before the button is pressed.
    (shown,) = first_period(client, company["id"])["filings"]
    assert shown["matches_ledger"] is False
    refused = send(client, company["id"], filing)
    assert refused.status_code == 409
    assert refused.json()["code"] == "melding_changed"
    assert skatteetaten.process_calls == 0


def test_the_confirmation_must_name_the_checked_figure(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    wrong = send(client, company["id"], filing, fastsatt_merverdiavgift="2499.00")
    assert wrong.status_code == 422
    assert wrong.json()["code"] == "confirmation_required"
    unconfirmed = send(client, company["id"], filing, bekreftet=False)
    assert unconfirmed.status_code == 422
    assert skatteetaten.calls == [("POST", "/api/mva/grensesnittstoette/mva-melding/valider")]


def test_a_melding_skatteetaten_would_refuse_is_kept_and_not_sendable(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    skatteetaten.validation_answer = REFUSED
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    checked = check(client, company["id"])
    assert checked.status_code == 200
    filing = checked.json()
    assert filing["status"] == "avvist"
    assert filing["validation_blocks"] is True
    assert filing["findings"][0]["melding"] == "Feil sats"

    refused = send(client, company["id"], filing)
    assert refused.status_code == 409
    assert refused.json()["code"] == "filing_not_submittable"


def test_a_submission_that_stops_halfway_is_recorded_not_rolled_back(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    skatteetaten.refuse_process_at = 1
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    failed = send(client, company["id"], filing)
    assert failed.status_code == 502
    assert failed.json()["code"] == "submission_failed"
    assert "innboksen til selskapet på altinn.no" in failed.json()["detail"]

    stored = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{filing['id']}")
    body = stored.json()
    assert body["status"] == "feilet"
    # The instance may exist in Altinn now, and this is how anyone finds it.
    assert body["altinn_instance_id"] == INSTANCE_ID
    assert "409" in body["error"]
    # Nothing settled: the melding was not filed.
    assert settlement_lines(client, company["id"]) == []


def test_an_instance_altinn_will_not_create_reaches_the_operators_page(
    client: TestClient, skatteetaten: Skatteetaten, caplog: pytest.LogCaptureFixture
) -> None:
    """Logged at ERROR, which is what the error log and the operator's mail catch.

    It was a warning until 2026-11-02, and the operator learnt of the first one
    from the person who had pressed «Send inn».
    """
    skatteetaten.refuse_instance = True
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    with caplog.at_level(logging.ERROR, logger="myntos"):
        failed = send(client, company["id"], filing)

    assert failed.status_code == 502
    # No instance, so nothing can have been sent and nothing is in Altinn to look for.
    assert failed.json()["detail"].startswith("Ingenting ble sendt")
    stored = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{filing['id']}")
    assert stored.json()["status"] == "feilet"
    assert stored.json()["altinn_instance_id"] is None
    assert [
        record.levelno
        for record in caplog.records
        if record.msg == "MVA instance creation failed for company %s: %s"
    ] == [logging.ERROR]


def test_a_filed_melding_stays_filed_when_the_settlement_cannot_be_posted(
    client: TestClient, skatteetaten: Skatteetaten, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A closed year refuses the settlement voucher after Skatteetaten has the melding.

    The request must not roll back the row that says the melding was filed: a
    filed melding Myntos believes unfiled is one it offers to file twice.
    """

    async def closed(*args: Any, **kwargs: Any) -> None:
        raise ClosedFinancialYearError(f"regnskapsåret {LAST_YEAR} er avsluttet")

    monkeypatch.setattr(mva_service, "post_settlement", closed)
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    sent = send(client, company["id"], filing)
    assert sent.status_code == 200, sent.text
    stored = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{filing['id']}")
    body = stored.json()
    assert body["status"] == "mottatt"
    assert body["submitted_at"] is not None
    assert "oppgjøret mot 2740" in body["error"]
    # And it cannot be sent a second time.
    again = send(client, company["id"], filing)
    assert again.status_code == 409


def test_a_receipt_that_arrives_later_is_fetched_later(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    skatteetaten.feedback = False
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()
    filed = send(client, company["id"], filing).json()
    assert filed["status"] == "sendt"
    assert filed["documents"] == []

    skatteetaten.feedback = True
    fetched = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["status"] == "mottatt"
    assert len(fetched.json()["documents"]) == 3


def test_a_correction_settles_only_the_difference(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """Filed, then a voucher in the period reversed, then filed again."""
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    purchase = book(client, company["id"], "varekjop", "1250.00")
    first = check(client, company["id"]).json()
    send(client, company["id"], first)

    reversed_ = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{purchase['id']}/reversal"
    )
    assert reversed_.status_code in (200, 201), reversed_.text
    overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
    assert overview.json()["periods"][0]["changed_since_filed"] is True

    skatteetaten.process_calls = 0
    skatteetaten.melding = None
    second = check(client, company["id"]).json()
    assert second["fastsatt_merverdiavgift"] == "2500.00"
    assert send(client, company["id"], second).status_code == 200

    lines = settlement_lines(client, company["id"])
    # The first settlement, then one moving the deduction that was taken back.
    assert lines[3:] == [("2710", "250.00", "0.00"), ("2740", "0.00", "250.00")]


def test_a_filed_term_is_not_filed_again_with_the_same_figures(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """A second melding replaces the first, so the same figures again correct nothing."""
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    first = check(client, company["id"]).json()
    # Checked twice before sending, as in two tabs: both are «validert».
    second = check(client, company["id"]).json()
    assert send(client, company["id"], first).status_code == 200
    calls = (len(skatteetaten.validated), skatteetaten.process_calls)

    again = check(client, company["id"])
    assert again.status_code == 409
    assert again.json()["code"] == "nothing_new_to_file"
    late = send(client, company["id"], second)
    assert late.status_code == 409
    assert late.json()["code"] == "nothing_new_to_file"
    # Neither reached Skatteetaten.
    assert (len(skatteetaten.validated), skatteetaten.process_calls) == calls

    # A change in the books is what a correction is for, and that is checked.
    book(client, company["id"], "varekjop", "1250.00")
    assert check(client, company["id"]).status_code == 200


def test_the_payment_of_a_filed_term_is_recognised_in_the_books(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")
    filed = send(client, company["id"], check(client, company["id"]).json()).json()
    assert filed["fastsatt_merverdiavgift"] == "2250.00"

    def row() -> dict[str, Any]:
        overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
        first: dict[str, Any] = overview.json()["periods"][0]
        return first

    assert row()["filed_id"] == filed["id"]
    assert row()["paid_by"] is None
    assert row()["unpaid"] == "2250.00"
    # Another figure, and a payment dated inside the term, pay something else.
    book(client, company["id"], "mva_oppgjor", "2000.00", on=date(LAST_YEAR, 3, 20))
    book(client, company["id"], "mva_oppgjor", "2250.00", on=date(LAST_YEAR, 2, 20))
    assert row()["paid_by"] is None

    paid = book(client, company["id"], "mva_oppgjor", "2250.00", on=date(LAST_YEAR, 3, 25))
    assert row()["paid_by"]["voucher_no"] == paid["voucher_no"]
    assert row()["paid_by"]["date"] == f"{LAST_YEAR}-03-25"
    assert row()["unpaid"] == "0.00"
    (shown,) = first_period(client, company["id"])["filings"]
    assert shown["paid_by"]["voucher_id"] == paid["id"]
    one = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{filed['id']}")
    assert one.json()["paid_by"]["voucher_id"] == paid["id"]

    # Reversed, it paid nothing.
    reversed_ = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{paid['id']}/reversal"
    )
    assert reversed_.status_code in (200, 201), reversed_.text
    assert row()["paid_by"] is None
    assert row()["unpaid"] == "2250.00"


def test_after_a_correction_only_the_difference_is_left_to_pay(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """The first melding's payment still counts once a correction replaces it.

    Matched against the corrected figure alone, it stopped counting, and the
    page offered the whole corrected amount as a second payment.
    """
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    purchase = book(client, company["id"], "varekjop", "1250.00")
    first = send(client, company["id"], check(client, company["id"]).json()).json()
    book(client, company["id"], "mva_oppgjor", "2250.00", on=date(LAST_YEAR, 3, 25))

    reversed_ = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{purchase['id']}/reversal"
    )
    assert reversed_.status_code in (200, 201), reversed_.text
    skatteetaten.process_calls = 0
    skatteetaten.melding = None
    second = send(client, company["id"], check(client, company["id"]).json()).json()
    assert second["fastsatt_merverdiavgift"] == "2500.00"

    def row() -> dict[str, Any]:
        overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
        first_row: dict[str, Any] = overview.json()["periods"][0]
        return first_row

    assert row()["filed_id"] == second["id"]
    assert row()["unpaid"] == "250.00"
    assert row()["paid_by"] is None
    # The replaced melding has nothing of its own left to pay.
    replaced = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{first['id']}")
    assert replaced.json()["unpaid"] is None

    rest = book(client, company["id"], "mva_oppgjor", "250.00", on=date(LAST_YEAR, 4, 2))
    assert row()["unpaid"] == "0.00"
    assert row()["paid_by"]["voucher_id"] == rest["id"]
    one = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{second['id']}")
    assert one.json()["unpaid"] == "0.00"


def test_the_ore_the_melding_rounds_away_are_settled_on_7740(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """2740 holds what Skatteetaten assessed, in kroner, so the payment clears it.

    2469.13 of output and 246.91 of input are reported as 2469 and -247, which
    is 2222 to pay; 2700 and 2710 are still emptied to the øre. A correction
    then settles only the change in the rounding, so that after both 2740 holds
    what the newest melding reported.
    """
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12345.67")
    purchase = book(client, company["id"], "varekjop", "1234.56")
    period = first_period(client, company["id"])
    assert period["fastsatt_merverdiavgift"] == "2222.00"
    # The reconciliation is against the books, not the rounded melding.
    assert period["reconciliation"]["difference"] == "0.00"

    first = check(client, company["id"]).json()
    assert first["fastsatt_merverdiavgift"] == "2222.00"
    assert b"<fastsattMerverdiavgift>2222</fastsattMerverdiavgift>" in skatteetaten.validated[0]
    assert send(client, company["id"], first).status_code == 200
    assert settlement_lines(client, company["id"]) == [
        ("2700", "2469.13", "0.00"),
        ("2710", "0.00", "246.91"),
        ("2740", "0.00", "2222.00"),
        ("7740", "0.00", "0.22"),
    ]

    reversed_ = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{purchase['id']}/reversal"
    )
    assert reversed_.status_code in (200, 201), reversed_.text
    skatteetaten.process_calls = 0
    skatteetaten.melding = None
    second = check(client, company["id"]).json()
    assert second["fastsatt_merverdiavgift"] == "2469.00"
    assert send(client, company["id"], second).status_code == 200
    # 0.13 is the term's rounding now and 0.22 is on 7740 already.
    assert settlement_lines(client, company["id"])[4:] == [
        ("2710", "246.91", "0.00"),
        ("2740", "0.00", "247.00"),
        ("7740", "0.09", "0.00"),
    ]


# --- Settings ---------------------------------------------------------------------


def test_the_period_length_is_a_setting_and_changes_the_periods(client: TestClient) -> None:
    company = books(client)
    changed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/mva/innstillinger",
        json={"period_type": "maaned"},
    )
    assert changed.status_code == 200, changed.text
    overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
    assert len(overview.json()["periods"]) == 12
    assert overview.json()["periods"][0]["name"] == "januar"

    refused = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/mva/innstillinger",
        json={"category": "kompensasjon"},
    )
    assert refused.status_code == 422


def test_only_someone_who_manages_the_company_changes_the_settings(client: TestClient) -> None:
    company = books(client)
    join_company(client, company["id"], email="regnskap@example.no", role="member")
    refused = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/mva/innstillinger",
        json={"period_type": "aar"},
    )
    assert refused.status_code == 403
    # Reading is ordinary ledger access.
    assert client.get(f"/api/v1/companies/{company['id']}/mva").status_code == 200


def test_overview_omits_pre_registration_terms_and_blocks_filing_before_registration(
    client: TestClient,
) -> None:
    """Terms wholly before ``vat_registered_from`` are omitted from the MVA overview,
    never marked overdue, and carry a ``not_vat_registered`` blocker if opened directly."""
    company = books(client)
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}",
        json={"vat_registered_from": f"{LAST_YEAR}-10-13"},
    )
    assert updated.status_code == 200, updated.text

    overview = client.get(f"/api/v1/companies/{company['id']}/mva", params={"aar": LAST_YEAR})
    assert overview.status_code == 200, overview.text
    assert [row["termin"] for row in overview.json()["periods"]] == [5, 6]

    pre_period = client.get(
        f"/api/v1/companies/{company['id']}/mva/termin",
        params={"aar": LAST_YEAR, "termin": 1},
    )
    assert pre_period.status_code == 200, pre_period.text
    body = pre_period.json()
    assert body["is_overdue"] is False
    assert "not_vat_registered" in {blocker["code"] for blocker in body["blockers"]}


# --- Conditional 1-click validate-and-submit (POST /mva/termin/send) --------------


def direct_send(client: TestClient, company_id: int, **payload: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/termin/send",
        json={"aar": LAST_YEAR, "termin": 1, "bekreftet": True, **payload},
    )


def test_direct_send_validates_and_submits_clean_return_in_one_call(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """Clean validation (ingen avvik, 0 findings) validates and delivers in a single call."""
    skatteetaten.feedback = False
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")

    sent = direct_send(
        client,
        company["id"],
        fastsatt_merverdiavgift="2250.00",
        merknad="Levert i ett steg",
    )
    assert sent.status_code == 200, sent.text
    filed = sent.json()
    assert filed["status"] == "sendt"
    assert filed["altinn_instance_id"] == INSTANCE_ID
    assert filed["submitted_by_name"] == "Kari Nordmann"
    assert filed["fastsatt_merverdiavgift"] == "2250.00"
    assert filed["findings"] == []
    assert len(skatteetaten.validated) == 1
    assert skatteetaten.melding == skatteetaten.validated[0]
    assert skatteetaten.process_calls == 2
    assert settlement_lines(client, company["id"]) == [
        ("2700", "2500.00", "0.00"),
        ("2710", "0.00", "250.00"),
        ("2740", "0.00", "2250.00"),
    ]

    # When immediate feedback is ready, the same 1-click path transitions straight to mottatt.
    skatteetaten.feedback = True
    skatteetaten.process_calls = 0
    skatteetaten.melding = None
    book(client, company["id"], "salg_hoy_sats", "5000.00", on=date(LAST_YEAR, 4, 15))
    sent_two = direct_send(client, company["id"], termin=2, fastsatt_merverdiavgift="1000.00")
    assert sent_two.status_code == 200, sent_two.text
    filed_two = sent_two.json()
    assert filed_two["status"] == "mottatt"
    assert filed_two["altinn_instance_id"] == INSTANCE_ID
    assert filed_two["payment_kid"] == "99999999999999"


def test_direct_send_pauses_on_warnings_and_allows_explicit_confirm(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """Warnings (avvikende skattemelding) pause at validert without touching Altinn."""
    skatteetaten.validation_answer = WARNING
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")

    paused = direct_send(client, company["id"], fastsatt_merverdiavgift="2250.00")
    assert paused.status_code == 200, paused.text
    filing = paused.json()
    assert filing["status"] == "validert"
    assert filing["validation_status"] == "avvikende skattemelding"
    assert filing["validation_blocks"] is False
    assert filing["altinn_instance_id"] is None
    assert len(filing["findings"]) == 1
    assert filing["findings"][0]["kode"] == "W1"
    assert skatteetaten.process_calls == 0
    assert skatteetaten.melding is None
    assert settlement_lines(client, company["id"]) == []

    # After reviewing the warning, the user confirms the paused filing via /innsendinger/{id}/send.
    confirmed = send(client, company["id"], filing)
    assert confirmed.status_code == 200, confirmed.text
    delivered = confirmed.json()
    assert delivered["status"] == "mottatt"
    assert delivered["altinn_instance_id"] == INSTANCE_ID
    assert skatteetaten.process_calls == 2
    assert skatteetaten.melding == skatteetaten.validated[0]


def test_direct_send_stops_on_blocking_validation(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """Blocking errors (ugyldig/mangelfull) stop at avvist without calling Altinn."""
    skatteetaten.validation_answer = REFUSED
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")

    stopped = direct_send(client, company["id"])
    assert stopped.status_code == 200, stopped.text
    filing = stopped.json()
    assert filing["status"] == "avvist"
    assert filing["validation_blocks"] is True
    assert filing["altinn_instance_id"] is None
    assert filing["findings"][0]["melding"] == "Feil sats"
    assert skatteetaten.process_calls == 0
    assert skatteetaten.melding is None


def test_direct_send_commits_validated_filing_before_altinn_so_retry_works(
    client: TestClient, skatteetaten: Skatteetaten, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If Altinn token exchange fails after clean validation, the validated row stays saved."""
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")

    original_exchange = mva_api.exchange_id_porten_token

    async def failing_exchange(token: str) -> AltinnToken:
        del token
        raise AltinnError("Altinn exchange temporarily down")

    monkeypatch.setattr(mva_api, "exchange_id_porten_token", failing_exchange)
    failed = direct_send(client, company["id"])
    assert failed.status_code == 502

    (saved,) = first_period(client, company["id"])["filings"]
    assert saved["status"] == "validert"
    assert saved["altinn_instance_id"] is None

    # Once Altinn recovers, the already-validated filing submits cleanly without re-validating.
    monkeypatch.setattr(mva_api, "exchange_id_porten_token", original_exchange)
    retried = send(client, company["id"], saved)
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "mottatt"
    assert len(skatteetaten.validated) == 1


def test_direct_send_guards_confirmation_changed_amount_and_missing_login(
    client: TestClient, skatteetaten: Skatteetaten, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    book(client, company["id"], "varekjop", "1250.00")

    # 1. bekreftet=False -> 422 confirmation_required (localized in EN too).
    unconfirmed = direct_send(client, company["id"], bekreftet=False)
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["code"] == "confirmation_required"
    unconfirmed_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/send",
        json={"aar": LAST_YEAR, "termin": 1, "bekreftet": False},
        headers={"Accept-Language": "en"},
    )
    assert unconfirmed_en.status_code == 422
    assert "Confirm that you have reviewed" in unconfirmed_en.json()["detail"]

    # 2. fastsatt_merverdiavgift mismatch -> 409 melding_changed (localized in EN too).
    stale = direct_send(client, company["id"], fastsatt_merverdiavgift="9999.00")
    assert stale.status_code == 409
    assert stale.json()["code"] == "melding_changed"
    stale_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/send",
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "bekreftet": True,
            "fastsatt_merverdiavgift": "9999.00",
        },
        headers={"Accept-Language": "en"},
    )
    assert stale_en.status_code == 409
    assert "has changed since the amount was shown" in stale_en.json()["detail"]

    # 3. Missing ID-porten login -> 409.
    async def no_login(db: Any, user: Any, *, missing: str, purpose: Any = None) -> tuple[Any, str]:
        del db, user, purpose
        raise HTTPException(status_code=409, detail=missing)

    monkeypatch.setattr(mva_api, "government_login_for", no_login)
    missing_idp = direct_send(client, company["id"], fastsatt_merverdiavgift="2250.00")
    assert missing_idp.status_code == 409
    assert skatteetaten.validated == []


def test_mva_overview_and_period_expose_closed_year_and_2740_balance(
    client: TestClient, skatteetaten: Skatteetaten
) -> None:
    """Closed-year status and live 2740 balance appear on both overview and period routes."""
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 1, 15))

    before = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    assert before["year_closed"] is False
    assert before["year_closed_at"] is None
    assert before["settlement_account_balance"] == "0.00"

    # File T1 from Myntos so 2500.00 kr moves onto 2740.
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/send",
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "bekreftet": True,
            "fastsatt_merverdiavgift": "2500.00",
        },
    )
    assert sent.status_code == 200, sent.text

    after_file = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    assert after_file["settlement_account_balance"] == "2500.00"

    # Pay T1 on 2740; balance returns to 0.00.
    book(client, company["id"], "mva_oppgjor", "2500.00", on=date(LAST_YEAR, 4, 8))
    after_pay = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    assert after_pay["settlement_account_balance"] == "0.00"

    # Lock LAST_YEAR and confirm both endpoints expose year_closed=True.
    lock_financial_year(client, company["id"], LAST_YEAR)

    closed_overview = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    assert closed_overview["year_closed"] is True
    assert closed_overview["year_closed_at"] is not None
    assert closed_overview["settlement_account_balance"] == "0.00"

    closed_period = client.get(
        f"/api/v1/companies/{company['id']}/mva/termin?aar={LAST_YEAR}&termin=1"
    ).json()
    assert closed_period["year_closed"] is True
    assert closed_period["year_closed_at"] == closed_overview["year_closed_at"]
    assert closed_period["settlement_account_balance"] == "0.00"


def test_mark_year_filed_elsewhere_marks_all_open_ended_periods_idempotently(
    client: TestClient,
) -> None:
    """Bulk year mark closes open ended periods, skips existing ones, and guards errors."""
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 1, 15))

    # Pre-mark T1 individually so the bulk endpoint must skip it.
    t1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/annet-program",
        json={"aar": LAST_YEAR, "termin": 1, "filed_on": date(LAST_YEAR, 4, 10).isoformat()},
    )
    assert t1.status_code == 200, t1.text

    # Bulk mark remaining 5 periods of LAST_YEAR.
    bulk = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/aar/annet-program",
        json={"aar": LAST_YEAR, "book_settlement": False},
    )
    assert bulk.status_code == 200, bulk.text
    body = bulk.json()
    assert body["company_id"] == company["id"]
    assert body["year"] == LAST_YEAR
    assert body["marked_count"] == 5
    assert body["skipped_count"] == 1
    assert len(body["filings"]) == 5
    assert {f["termin"] for f in body["filings"]} == {2, 3, 4, 5, 6}
    assert all(f["status"] == "annet_program" for f in body["filings"])

    overview = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    assert len(overview["periods"]) == 6
    assert all(row["status"] == "annet_program" for row in overview["periods"])
    assert all(row["is_overdue"] is False for row in overview["periods"])
    assert all(row["filed_elsewhere"] is True for row in overview["periods"])

    # Second call is idempotent.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/aar/annet-program",
        json={"aar": LAST_YEAR},
    )
    assert again.status_code == 200
    assert again.json()["marked_count"] == 0
    assert again.json()["skipped_count"] == 6
    assert again.json()["filings"] == []

    # Future year with no ended periods -> 409 period_not_over (localized in EN).
    future_year = utc_now().year + 1
    future = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/aar/annet-program",
        json={"aar": future_year},
        headers={"Accept-Language": "en"},
    )
    assert future.status_code == 409
    assert future.json()["code"] == "period_not_over"
    assert f"No VAT periods in {future_year} have ended yet." in future.json()["detail"]

    # Requesting book_settlement=True on a closed year -> 409 closed_financial_year.
    lock_financial_year(client, company["id"], LAST_YEAR)

    closed_settle = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/aar/annet-program",
        json={"aar": LAST_YEAR, "book_settlement": True},
        headers={"Accept-Language": "en"},
    )
    assert closed_settle.status_code == 409
    assert closed_settle.json()["code"] == "closed_financial_year"
    assert "VAT settlement vouchers cannot be posted" in closed_settle.json()["detail"]

    # Viewer (leser) is refused with 403.
    join_company(client, company["id"], email="leser-year@example.no", role="viewer")
    forbidden = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/aar/annet-program",
        json={"aar": LAST_YEAR},
    )
    assert forbidden.status_code == 403


def test_payments_aggregates_multi_line_voucher_on_2740(client: TestClient) -> None:
    """A single payment voucher touching 2740 across multiple lines still matches as Paid."""
    company = books(client)
    mark = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": date(LAST_YEAR, 4, 10).isoformat(),
            "amount": "2000.00",
        },
    )
    assert mark.status_code == 200, mark.text

    # Post one manual voucher dated after T1 end that debits 2740 in two lines (1200 + 800 = 2000).
    manual = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/manuelt-bilag",
        json={
            "occurred_on": date(LAST_YEAR, 4, 9).isoformat(),
            "description": "MVA-betaling fordelt på to linjer",
            "explanation": "Betaling av 1. termin delt over to bilagslinjer mot 2740",
            "lines": [
                {"account_number": "2740", "debit": "1200.00", "credit": "0.00"},
                {"account_number": "2740", "debit": "800.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "2000.00"},
            ],
        },
    )
    assert manual.status_code == 201, manual.text

    overview = client.get(f"/api/v1/companies/{company['id']}/mva?aar={LAST_YEAR}").json()
    row = next(r for r in overview["periods"] if r["termin"] == 1)
    assert row["unpaid"] == "0.00"
    assert row["paid_by"] is not None
    assert row["paid_by"]["date"] == date(LAST_YEAR, 4, 9).isoformat()
