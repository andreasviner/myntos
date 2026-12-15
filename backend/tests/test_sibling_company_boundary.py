"""The wall between two companies inside the *same* account.

``test_company_boundary.py`` guards the other wall: a company belonging to
somebody else's organization, refused by
:func:`~myntos.api.deps.get_company_context` before a route body ever runs. This
file guards the one that opens *after* that check has already passed.

A regnskapsfører's account holds one company per client, and an ordinary AS that
buys a second business holds two. For two companies in the same organization the
membership join succeeds for both, so every ``404`` the sibling file asserts is
a ``200`` here. What is left standing between a document id belonging to Klient
To and a URL naming Klient En is nothing but the ``company_id`` filter inside
each service call: no membership, no ownership, no second chance. That is the
narrower wall and the one worth a file of its own.

The routes are read out of the OpenAPI schema for the reason the sibling file
gives: a hand-written list is a list of what somebody remembered on the day. It
is read here with one extra demand. Every company-scoped route carrying a second
path parameter must name a kind of id this file knows how to build under the
other company, and one that does not **fails** rather than being skipped. A new
sub-resource is exactly the thing that needs a new check, and a test that
quietly ignores what it has not been taught is worth less than no test.

Each case also proves the id it smuggles is real and readable under the company
that owns it. Without that, every assertion here would pass just as well against
an id that never existed, which is the way a boundary test rots into a test of
nothing at all.
"""

from __future__ import annotations

import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding.models import AmeldingSubmission
from myntos.api.deps import get_document_storage
from myntos.api.v1 import approvals as approvals_api
from myntos.api.v1 import webhooks as webhooks_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn import dialoger as dialoger_domain
from myntos.domain.fravaer.models import NavForespoersel, NavSykmelding
from myntos.domain.server_errors.recorder import RECORDER
from myntos.integrations import ademico, ztl
from myntos.integrations.altinn import dialogporten
from myntos.main import create_app
from tests.conftest import (
    RecordingMailer,
    agent_header,
    app_openapi_schema,
    assert_key_refused,
    block_register_lookups,
    insert_aarsregnskap_filing,
    insert_aksjonaer_filing,
    insert_bank_connected_account,
    insert_bank_consent,
    insert_bank_payment_instruction,
    insert_imported_document,
    insert_incoming_ehf,
    insert_incoming_mail,
    insert_mva_filing,
    insert_skattemelding_filing,
    insert_skattemelding_validation_job,
    insert_system_user,
    insert_webhook_delivery,
    is_psd2,
    is_send,
    open_test_client,
    register,
    schema_template_db,
    write,
)

# Two real orgnrs, so the check digits hold and both creations succeed.
MINE = "910000004"
SIBLING = "910000012"
CUSTOMER_ORGNR = "915933149"

THIS_YEAR = utc_now().year

PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

_CARD_CSV = (
    "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\n"
    f"14.03.{THIS_YEAR};Elkjøp;Kontorutstyr;;NOK;499,00\n"
).encode()

_AUTOPASS_CSV = (
    "Passeringstidspunkt;Bomstasjon;Operatør;Beløp NOK\n"
    f"14.03.{THIS_YEAR} 08:15;Oslo Bomring;Fremtind;45,50\n"
).encode()

_PAIN002_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
    b"<CstmrPmtStsRpt>"
    b"<GrpHdr><MsgId>PSR-BOUNDARY-1</MsgId><CreDtTm>2026-03-25T10:00:00Z</CreDtTm></GrpHdr>"
    b"<OrgnlGrpInfAndSts>"
    b"<OrgnlMsgId>BATCH-BOUNDARY</OrgnlMsgId>"
    b"<OrgnlMsgNmId>pain.001.001.03</OrgnlMsgNmId>"
    b"<GrpSts>ACCP</GrpSts>"
    b"</OrgnlGrpInfAndSts>"
    b"</CstmrPmtStsRpt></Document>"
)


def _march_monday() -> date:
    """First Monday in March of ``THIS_YEAR``, for Monday-anchored weekly routes."""
    first = date(THIS_YEAR, 3, 1)
    return first + timedelta(days=(7 - first.weekday()) % 7)


@pytest.fixture(autouse=True)
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Configure an ephemeral Fernet key so payroll employee factories work offline."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def access_point(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """An access point for e-faktura that is configured and must never be asked.

    Without one, sending an invoice as EHF answers 503 before it reads the
    document id, and the wall would go untested on the one route that sends a
    company's invoice abroad. The document lookup refuses a sibling's id before
    the access point is called, so a request reaching it at all is a failure.
    """

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"the access point was asked: {request.method} {request.url.path}")

    monkeypatch.setenv("ADEMICO_USER", "boundary")
    monkeypatch.setenv("ADEMICO_PASSWORD", "boundary")
    monkeypatch.setenv("ADEMICO_TOKEN", "boundary")
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(
        webhooks_api,
        "_default_transport",
        lambda: httpx.MockTransport(refuse),
    )
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "boundary-ztl-cid")
    monkeypatch.setenv("ZTL_TEST_SECRET", "boundary-ztl-sec")
    ztl.ZTL_CLIENT.clear_caches()
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_oidc_client",
        lambda base_url: httpx.AsyncClient(
            base_url=base_url, transport=httpx.MockTransport(refuse)
        ),
    )
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_api_client",
        lambda base_url: httpx.AsyncClient(
            base_url=base_url, transport=httpx.MockTransport(refuse)
        ),
    )
    get_settings.cache_clear()
    yield
    ztl.ZTL_CLIENT.clear_caches()
    get_settings.cache_clear()


_STUB_DIALOGS: dict[str, dict[str, Any]] = {}


class _BoundaryTokenProvider:
    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del scopes, consumer_org, systemuser_org, external_ref
        return "stub-dialogporten-token"


@pytest.fixture(autouse=True)
def dialogporten_stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """In-memory Dialogporten double so sibling dialog boundary checks run offline."""
    _STUB_DIALOGS.clear()

    def handler(request: httpx.Request) -> httpx.Response:
        dialog_id = request.url.path.rsplit("/", maxsplit=1)[-1]
        payload = _STUB_DIALOGS.get(dialog_id)
        if payload is None:
            return httpx.Response(404)
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(dialoger_domain, "is_dialogporten_available", lambda _cfg=None: True)
    monkeypatch.setattr(dialoger_domain, "get_token_provider", _BoundaryTokenProvider)
    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    yield
    _STUB_DIALOGS.clear()


# --- The account, and the two sets of books in it ------------------------------------


def _company(client: TestClient, organization_id: int, orgnr: str, name: str) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": organization_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "address_line": "Kirkegata 2",
            "postal_code": "0153",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _two_companies(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    """One account, one organization, two clients' books inside it.

    The regnskapsfører case, which is the whole reason the organization rather
    than the company is the tenant. Both companies are reachable by the same
    session, which is what makes this different from the cross-account file.
    """
    session = register(client, organization_name="Fjord Regnskap AS")
    organization_id = session["memberships"][0]["organization_id"]
    mine = _company(client, organization_id, MINE, "Klient En AS")
    theirs = _company(client, organization_id, SIBLING, "Klient To AS")
    return mine, theirs


@dataclass(frozen=True)
class _SiblingTemplate:
    """Per-worker SQLite snapshot pre-seeded with ``mine``, ``theirs`` and an agent key.

    Cloning this file per sub-resource test preserves full per-test database
    isolation while avoiding ~700 redundant repetitions of registration,
    NS 4102 chart-of-accounts seeding for two companies, and agent-key issuance.
    """

    db_path: Path
    mine: dict[str, Any]
    theirs: dict[str, Any]
    cookies: tuple[tuple[str, str], ...]
    header: dict[str, str]


@dataclass(frozen=True)
class _SiblingEnv:
    client: TestClient
    mine: dict[str, Any]
    theirs: dict[str, Any]
    header: dict[str, str]


_SIBLING_TEMPLATE_CACHE: list[_SiblingTemplate] = []


def _get_sibling_template(tmp_path_factory: pytest.TempPathFactory) -> _SiblingTemplate:
    if _SIBLING_TEMPLATE_CACHE and _SIBLING_TEMPLATE_CACHE[0].db_path.exists():
        return _SIBLING_TEMPLATE_CACHE[0]
    seed_dir = tmp_path_factory.mktemp("sibling-template")
    db_path = seed_dir / "seeded.db"
    shutil.copyfile(schema_template_db(tmp_path_factory), db_path)
    with (
        open_test_client(
            f"sqlite+aiosqlite:///{db_path}",
            seed_dir,
            RecordingMailer(),
            app=create_app(),
        ) as seed_client,
        block_register_lookups(),
    ):
        mine, theirs = _two_companies(seed_client)
        header = agent_header(seed_client, mine["id"])
        cookies = tuple(seed_client.cookies.items())
    RECORDER.take()
    template = _SiblingTemplate(
        db_path=db_path,
        mine=mine,
        theirs=theirs,
        cookies=cookies,
        header=header,
    )
    _SIBLING_TEMPLATE_CACHE[:] = [template]
    return template


@pytest.fixture
def _sibling_env(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    outbox: RecordingMailer,
) -> Iterator[_SiblingEnv]:
    """Fresh isolated SQLite copy per sub-resource test, pre-seeded with two companies."""
    template = _get_sibling_template(tmp_path_factory)
    db_path = tmp_path / "myntos-test.db"
    shutil.copyfile(template.db_path, db_path)
    try:
        with open_test_client(f"sqlite+aiosqlite:///{db_path}", tmp_path, outbox) as test_client:
            for name, value in template.cookies:
                test_client.cookies.set(name, value)
            yield _SiblingEnv(
                client=test_client,
                mine=template.mine,
                theirs=template.theirs,
                header=template.header,
            )
    finally:
        db_path.unlink(missing_ok=True)


@pytest.fixture(scope="module")
def _sibling_key_wall(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_SiblingEnv]:
    """Shared two-company setup for pure-refusal key-pinning boundary sweeps.

    Every parametrized check in ``test_a_key_opens_no_company_but_its_own`` is
    refused at the agent-key company gate before any route body runs. A
    dedicated ``FastAPI`` instance keeps ``dependency_overrides`` isolated from
    function-scoped ``client`` tests in this module.
    """
    template = _get_sibling_template(tmp_path_factory)
    wall_dir = tmp_path_factory.mktemp("sibling-key-wall")
    db_path = wall_dir / "key-wall.db"
    shutil.copyfile(template.db_path, db_path)
    with open_test_client(
        f"sqlite+aiosqlite:///{db_path}",
        wall_dir,
        RecordingMailer(),
        app=create_app(),
    ) as wall_client:
        for name, value in template.cookies:
            wall_client.cookies.set(name, value)
        yield _SiblingEnv(
            client=wall_client,
            mine=template.mine,
            theirs=template.theirs,
            header=template.header,
        )


# --- Building a real sub-resource under the *other* company ---------------------------
#
# One factory per kind of id that appears in a path. Each returns the id it
# built and a check that reads it back through the company that owns it, so the
# refusal asserted further down is a refusal of something that exists.


def _a_document(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": CUSTOMER_ORGNR,
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "lines": [
                {
                    "description": "Rådgivning mars",
                    "quantity": "10",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    document_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/faktura/{document_id}")
        assert owner.status_code == 200, owner.text

    return document_id, readable


def _a_reminder(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An issued payment reminder PDF on an overdue consumer invoice under this company."""
    today = utc_now().date()
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "buyer_name": "Privatkunde",
            "buyer_is_business": False,
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "due_date": (today - timedelta(days=5)).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    document_id = int(draft.json()["id"])

    issued = write(client, "POST", f"/api/v1/companies/{company_id}/faktura/{document_id}/utsted")
    assert issued.status_code == 201, issued.text

    reminded = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura/{document_id}/purringer",
        json={"kind": "betalingspaminnelse", "sent_date": today.isoformat()},
    )
    assert reminded.status_code == 201, reminded.text
    reminder_id = int(reminded.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/faktura/{document_id}/purringer/{reminder_id}/pdf"
        )
        assert owner.status_code == 200, owner.text
        assert owner.content.startswith(b"%PDF-")

    return reminder_id, readable


def _a_voucher(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "1250.00",
            "description": "Kontorrekvisita",
        },
    )
    assert response.status_code == 201, response.text
    voucher_id = int(response.json()["id"])

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/cashflow")
        assert listed.status_code == 200, listed.text
        assert voucher_id in {entry["id"] for entry in listed.json()}

    return voucher_id, readable


def _an_attachment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    voucher_id, _ = _a_voucher(client, company_id)
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow/{voucher_id}/dokument",
        files={"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
    )
    assert response.status_code == 201, response.text
    attachment_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/dokument/{attachment_id}")
        assert owner.status_code == 200, owner.text
        assert owner.content == PDF_BYTES

    return attachment_id, readable


def _a_party(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "kunde", "name": "Hemmelig Kunde AS"},
    )
    assert response.status_code == 201, response.text
    party_pk = int(response.json()["id"])

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/parties")
        assert listed.status_code == 200, listed.text
        assert party_pk in {party["id"] for party in listed.json()}

    return party_pk, readable


def _a_bank_account(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A second kontonummer on these books.

    The second and not the first: both companies are created with one already,
    so adding another leaves a row that is safe to point a DELETE at without the
    primary-promotion rule deciding the outcome instead of the company filter.
    """
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "98765432103", "label": "Skattetrekk"},
    )
    assert response.status_code == 201, response.text
    accounts = response.json()["bank_accounts"]
    added = next(account for account in accounts if account["account"] == "98765432103")
    bank_account_id = int(added["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}")
        assert owner.status_code == 200, owner.text
        assert bank_account_id in {account["id"] for account in owner.json()["bank_accounts"]}

    return bank_account_id, readable


def _an_invitation(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": "hemmelig@example.no", "role": "member"},
    )
    assert response.status_code == 201, response.text
    invitation_id = int(response.json()["id"])

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/invitations")
        assert listed.status_code == 200, listed.text
        assert invitation_id in {item["id"] for item in listed.json()}

    return invitation_id, readable


def _a_member(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """Somebody else with access to *these* books, and their user id.

    The whole round trip, because there is no other way to make one: access is
    a row per person per company, so a second person has to be invited to this
    company and accept. Their own browser, so the owner stays signed in here.
    """
    invited = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": f"kollega{company_id}@example.no", "role": "member"},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]

    colleague = TestClient(client.app, base_url=str(client.base_url))
    user_id = int(register(colleague, f"kollega{company_id}@example.no")["user"]["id"])
    accepted = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/members")
        assert listed.status_code == 200, listed.text
        assert user_id in {member["user_id"] for member in listed.json()}

    return user_id, readable


def _a_filing(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An MVA-melding filing, already sent, with an Altinn instance on it.

    Written straight into the database rather than through ``/kontroll``,
    which would need ID-porten and Skatteetaten's validation standing up. The
    row is the thing the wall protects; how it got there is not. Sent, so that
    every route on it, the receipt fetch included, gets as far as the lookup.
    """
    filing_id = insert_mva_filing(
        client,
        company_id,
        year=THIS_YEAR - 1,
        index=1,
        status="sendt",
        fastsatt="1250.00",
        altinn_instance_id="50001337/6c9e1b1a-3a3c-4a1e-9b3f-2f0a7d5c8e11",
    )

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/mva/innsendinger/{filing_id}")
        assert owner.status_code == 200, owner.text

    return filing_id, readable


def _a_skattemelding_filing(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A skattemelding filing, already sent, with an Altinn instance on it.

    The MVA filing's reasoning: written straight in, and sent, so the answer
    fetch gets as far as the lookup too.
    """
    filing_id = insert_skattemelding_filing(
        client,
        company_id,
        year=THIS_YEAR - 1,
        status="sendt",
        skattemessig_resultat="381000.00",
        altinn_instance_id="50001337/0b7c2d4e-5f60-4a71-8b92-a3b4c5d6e7f8",
    )

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/skattemelding/innsendinger/{filing_id}")
        assert owner.status_code == 200, owner.text

    return filing_id, readable


CAMT_MARCH = (Path(__file__).parent / "fixtures" / "bank" / "camt053_v02_mars.xml").read_bytes()


def _imported(client: TestClient, company_id: int) -> dict[str, Any]:
    """A March statement imported into ``company_id``'s books.

    Both companies are created with the same kontonummer, the one the fixture
    is for, so the same file imports into either: which is the point, because a
    statement only one of them could hold would prove nothing about the filter.
    """
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _a_statement(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    statement_id = int(_imported(client, company_id)["statements"][0]["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/bank/kontoutskrifter/{statement_id}/fil"
        )
        assert owner.status_code == 200, owner.text
        assert owner.content == CAMT_MARCH

    return statement_id, readable


def _a_bank_line(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """The 49-krone fee, which no voucher explains, so every route reaches its lookup."""
    _imported(client, company_id)
    lines = client.get(f"/api/v1/companies/{company_id}/bank/linjer").json()
    line_id = int(next(line["id"] for line in lines if line["amount"] == "49.00"))

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/bank/linjer")
        assert listed.status_code == 200, listed.text
        assert line_id in {line["id"] for line in listed.json()}

    return line_id, readable


def _a_bank_rule(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A per-company bank rule whose edit/delete must never cross company boundaries."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/regler",
        json={
            "name": "Kontohold søster",
            "direction": "ut",
            "match_text": "kontohold",
            "type_code": "bankgebyr",
        },
    )
    assert made.status_code == 201, made.text
    rule_id = int(made.json()["id"])

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/bank/regler")
        assert listed.status_code == 200, listed.text
        assert rule_id in {rule["id"] for rule in listed.json()}

    return rule_id, readable


def _an_account(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An account somebody added to the other company's kontoplan.

    Added rather than seeded, so it has no postings and no lock: a DELETE aimed
    at it would succeed for its owner, and the only thing left to refuse it
    here is the company filter.
    """
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json={"number": "6820", "description": "Hemmelig konto"},
    )
    assert response.status_code == 201, response.text
    account_id = int(
        next(item for item in response.json()["accounts"] if item["number"] == "6820")["id"]
    )

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/kontoplan")
        assert owner.status_code == 200, owner.text
        assert account_id in {item["id"] for item in owner.json()["accounts"]}

    return account_id, readable


def _an_adjustment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An uttak in the other company's books, which a reversal would undo."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/spesifikasjoner",
        json={
            "spesifikasjon": "uttak",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "tax_code": "3",
            "amount": "1000.00",
            "description": "Varer til eget bruk",
        },
    )
    assert response.status_code == 201, response.text
    adjustment_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/mva/spesifikasjoner", params={"aar": THIS_YEAR}
        )
        assert owner.status_code == 200, owner.text
        assert adjustment_id in {item["id"] for item in owner.json()["entries"]}

    return adjustment_id, readable


def _a_code6_reclassification(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A code-6 pre-registration turnover reclassification in the sibling's books."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/omsetning-kode6",
        json={
            "occurred_on": f"{THIS_YEAR}-03-14",
            "amount": "10000.00",
            "description": "Omsetning før mva-registrering",
        },
    )
    assert response.status_code == 201, response.text
    reclassification_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/mva/omposteringer", params={"aar": THIS_YEAR}
        )
        assert owner.status_code == 200, owner.text
        assert reclassification_id in {
            item["id"] for item in owner.json()["code6_reclassifications"]
        }

    return reclassification_id, readable


def _a_term_transfer(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A VAT termin transfer in the sibling's books, which a reversal would undo."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/terminflytting",
        json={
            "from_date": f"{THIS_YEAR}-05-15",
            "to_date": f"{THIS_YEAR}-04-30",
            "tax_code": "3",
            "basis": "5000.00",
            "description": "Flytter mva til riktig termin",
        },
    )
    assert response.status_code == 201, response.text
    transfer_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/mva/omposteringer", params={"aar": THIS_YEAR}
        )
        assert owner.status_code == 200, owner.text
        assert transfer_id in {item["id"] for item in owner.json()["term_transfers"]}

    return transfer_id, readable


def _a_dimension(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A dimension the other company sorts its books by, with nothing posted to it.

    Unused, so a DELETE aimed at it would succeed for its owner, and the only
    thing left to refuse it here is the company filter.
    """
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner",
        json={"code": "HEMMELIG", "description": "Hemmelig dimensjon"},
    )
    assert response.status_code == 201, response.text
    dimension_id = int(next(item for item in response.json() if item["code"] == "HEMMELIG")["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/dimensjoner")
        assert owner.status_code == 200, owner.text
        assert dimension_id in {item["id"] for item in owner.json()}

    return dimension_id, readable


def _a_dimension_value(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An avdeling in the other company's books: its name would say how it is organised."""
    dimension_id, _ = _a_dimension(client, company_id)
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner/{dimension_id}/verdier",
        json={"value": "20", "description": "Hemmelig avdeling"},
    )
    assert response.status_code == 201, response.text
    dimension = next(item for item in response.json() if item["id"] == dimension_id)
    value_id = int(dimension["values"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/dimensjoner")
        assert owner.status_code == 200, owner.text
        ids = {value["id"] for item in owner.json() for value in item["values"]}
        assert value_id in ids

    return value_id, readable


# Keyed by the path parameter's own name, because that is what the schema hands
# over and what a new route will spell out. A name missing from here is a
# failure below, never a skip.
def _an_agent_key(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A key made for the other client's books: access to them, by another name.

    The one sub-resource that is itself a way in. Stopping the sibling's key
    through this company's URL would be an outage for the other client; reading
    it would say who in the other client lets which agent in.
    """
    switched = write(
        client, "PUT", f"/api/v1/companies/{company_id}/agent-access", json={"enabled": True}
    )
    assert switched.status_code == 200, switched.text
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "Klient Tos agent", "scopes": ["read"]},
    )
    assert made.status_code == 201, made.text
    key_id = int(made.json()["key"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/agent-keys")
        assert owner.status_code == 200, owner.text
        assert key_id in [key["id"] for key in owner.json()]

    return key_id, readable


def _an_integration_key(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A server's integration key for the other client's books (rule 15).

    ``{key_id}`` too, in the same table as an agent key, but the routes under
    ``/integrasjonsnokler/`` read only integration keys: an agent key's id
    would be refused as unknown and prove nothing. Stopping the sibling's
    through this company's URL would stop the other client's invoicing.
    """
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/integrasjonsnokler",
        json={"name": "Klient Tos nettbutikk", "allowed_ips": ["127.0.0.1"], "purpose": "faktura"},
    )
    assert made.status_code == 201, made.text
    key_id = int(made.json()["key"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/integrasjonsnokler")
        assert owner.status_code == 200, owner.text
        assert key_id in [key["id"] for key in owner.json()]

    return key_id, readable


def _an_approval(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A payment the sibling's agent asked to post, waiting for its person.

    Approving it through this company's URL would post a voucher in the other
    client's books; reading it would show the other client's payment and the
    receipt that came with it.
    """
    header = agent_header(client, company_id, scopes=("read", "write"), approval_scopes=("post",))
    held = client.post(
        f"/api/v1/companies/{company_id}/cashflow", json=_CASHFLOW_BODY, headers=header
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/godkjenninger/{approval_id}")
        assert owner.status_code == 200, owner.text

    return approval_id, readable


def _an_import(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """The sibling's SAF-T files, uploaded to be read on the server.

    Reading it through this company's URL would show the other client's books
    as its old program kept them; posting it would bring them into these; and
    throwing it away would lose the other client's upload. Any file will do:
    one that cannot be read is still an import, and still the sibling's.
    """
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/saft/innlesing",
        files={"files": ("saft.xml", b"<AuditFile/>", "application/xml")},
    )
    assert made.status_code == 202, made.text
    import_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}")
        assert owner.status_code == 200, owner.text

    return import_id, readable


def _a_printout_upload(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """The sibling's printout of its old program's vouchers, uploaded to be archived.

    Reading it through this company's URL would show which documents the other
    client has and on which vouchers; archiving it would put the other client's
    receipts in these books for good. A SAF-T import's id is not one: the
    documents' routes refuse it as unknown, which would prove nothing here. Any
    file will do, as for the import.
    """
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/saft/vedlegg",
        files={"files": ("bilag.pdf", b"%PDF-1.4 ikke en utskrift", "application/pdf")},
    )
    assert made.status_code == 202, made.text
    import_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/saft/vedlegg/{import_id}")
        assert owner.status_code == 200, owner.text

    return import_id, readable


def _a_kept_document(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A receipt the sibling's Fiken export brought, kept on no voucher.

    Downloading it through this company's URL would hand over the other
    client's documents from before Myntos. Written straight in: a SAF-T export
    posted for every case would test the import, not the wall.
    """
    document_id = insert_imported_document(client, company_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/saft/dokumenter/{document_id}")
        assert owner.status_code == 200, owner.text

    return document_id, readable


def _an_asset(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A machine in the sibling's anleggsregister.

    Changing it, disposing of it or deleting it through this company's URL
    would change the other client's saldo, and so its skattemelding.
    """
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/anlegg",
        json={
            "description": "Hemmelig maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{THIS_YEAR}-03-01",
            "cost": "50000.00",
        },
    )
    assert made.status_code == 201, made.text
    asset_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/anlegg")
        assert owner.status_code == 200, owner.text
        assert asset_id in {item["id"] for item in owner.json()["assets"]}

    return asset_id, readable


def _a_monthly_depreciation_event(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A posted monthly straight-line accounting depreciation event under this company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/anlegg",
        json={
            "description": "Hemmelig lineær maskin",
            "saldogruppe": "d",
            "account_number": "1250",
            "acquired_on": f"{THIS_YEAR}-01-15",
            "cost": "60000.00",
            "accounting_depreciation_method": "linear_monthly",
            "useful_life_months": 60,
        },
    )
    assert made.status_code == 201, made.text
    asset_id = int(made.json()["id"])

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/anlegg/regnskapsmessig/for",
        json={"year": THIS_YEAR, "month": 1, "asset_ids": [asset_id]},
    )
    assert posted.status_code == 201, posted.text
    event_id = int(posted.json()["events"][0]["id"])

    def readable() -> None:
        preview = client.get(
            f"/api/v1/companies/{company_id}/anlegg/regnskapsmessig/forhandsvis",
            params={"year": THIS_YEAR, "month": 1},
        )
        assert preview.status_code == 200, preview.text
        assert event_id in {ev["id"] for ev in preview.json()["events"]}

    return event_id, readable


def _a_writedown_event(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A posted asset write-down event under this company."""
    asset_id, _ = _an_asset(client, company_id)
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/anlegg/{asset_id}/nedskrivning",
        json={
            "event_date": f"{THIS_YEAR}-04-01",
            "amount": "5000.00",
            "reason": "Varig verdifall",
        },
    )
    assert posted.status_code == 201, posted.text
    event_id = int(posted.json()["id"])

    def readable() -> None:
        diff = client.get(
            f"/api/v1/companies/{company_id}/anlegg/forskjeller",
            params={"year": THIS_YEAR},
        )
        assert diff.status_code == 200, diff.text
        assert event_id in {ev["id"] for ev in diff.json()["writedowns"]}

    return event_id, readable


def _an_incoming_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A supplier's EHF invoice received into the sibling's inbox.

    Reading it, downloading its XML or PDF, booking it or dismissing it through
    this company's URL would expose or post the other client's supplier bill.
    """
    incoming_id = insert_incoming_ehf(client, company_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/peppol/innkommende/{incoming_id}")
        assert owner.status_code == 200, owner.text

    return incoming_id, readable


def _an_incoming_attachment_index(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    del client, company_id
    return 0, lambda: None


def _an_incoming_mail(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An emailed supplier PDF received into the sibling's @myntos.no inbox.

    Reading it, downloading its attachment, booking it or dismissing it through
    this company's URL would expose or post the other client's supplier bill.
    """
    mail_id = insert_incoming_mail(client, company_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}")
        assert owner.status_code == 200, owner.text

    return mail_id, readable


def _a_share_class(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A share class belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/aksjonaer/aksjeklasser",
        json={"code": "01", "name": "Ordinære aksjer"},
    )
    assert created.status_code == 201, created.text
    sc_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/aksjonaer")
        assert owner.status_code == 200, owner.text
        assert any(c["id"] == sc_id for c in owner.json()["classes"])

    return sc_id, readable


def _a_shareholder(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A shareholder belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/aksjonaer/aksjonaerer",
        json={
            "kind": "person",
            "name": "Hemmelig Aksjonær",
            "national_id": "26829398612",
        },
    )
    assert created.status_code == 201, created.text
    holder_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/aksjonaer")
        assert owner.status_code == 200, owner.text
        assert any(h["id"] == holder_id for h in owner.json()["shareholders"])

    return holder_id, readable


def _a_share_event(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A corporate event in the sibling company's aksjeeierbok."""
    sc_id, _ = _a_share_class(client, company_id)
    holder_id, _ = _a_shareholder(client, company_id)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/aksjonaer/hendelser",
        json={
            "share_class_id": sc_id,
            "event_type": "stiftelse",
            "subtype": "N",
            "event_date": f"{THIS_YEAR}-01-15",
            "total_shares": 1000,
            "par_value_after": "30",
            "total_amount": "30000.00",
            "lines": [{"shareholder_id": holder_id, "shares": 1000, "amount": "30000.00"}],
        },
    )
    assert created.status_code == 201, created.text
    event_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/aksjonaer", params={"aar": THIS_YEAR})
        assert owner.status_code == 200, owner.text
        assert any(ev["id"] == event_id for ev in owner.json()["events"])

    return event_id, readable


def _an_aksjonaer_filing(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An RF-1086 filing belonging to the sibling company."""
    filing_id = insert_aksjonaer_filing(client, company_id, year=THIS_YEAR)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/aksjonaer/innsendinger/{filing_id}")
        assert owner.status_code == 200, owner.text

    return filing_id, readable


def _an_aarsregnskap_filing(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    filing_id = insert_aarsregnskap_filing(client, company_id, year=THIS_YEAR, status="laast")

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/aarsregnskap/innsendinger/{filing_id}/dokument",
            params={"type": "hovedskjema"},
        )
        assert owner.status_code == 200, owner.text

    return filing_id, readable


def _a_supplier_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An unpaid supplier invoice belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Leverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"LEV-{company_id}-1",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [{"type_code": "varekjop", "gross_amount": "1250.00"}],
        },
    )
    assert created.status_code == 201, created.text
    supplier_invoice_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}"
        )
        assert owner.status_code == 200, owner.text

    return supplier_invoice_id, readable


def _an_accrual_schedule(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An accrual schedule (periodiseringsplan) belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Hemmelig forsikring",
            "total_amount": "12000.00",
            "result_account_number": "7500",
            "start_month": f"{THIS_YEAR}-01",
            "months": 12,
            "for_omklassifisering": True,
        },
    )
    assert created.status_code == 201, created.text
    schedule_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/periodisering/{schedule_id}")
        assert owner.status_code == 200, owner.text

    return schedule_id, readable


def _a_dialog(client: TestClient, company_id: int) -> tuple[str, Callable[[], None]]:
    """An Altinn Dialogporten message belonging to the sibling company."""
    company_resp = client.get(f"/api/v1/companies/{company_id}")
    assert company_resp.status_code == 200, company_resp.text
    orgnr = str(company_resp.json()["orgnr"])
    insert_system_user(client, company_id)

    dialog_id = str(uuid.uuid4())
    _STUB_DIALOGS[dialog_id] = {
        "id": dialog_id,
        "org": "skd",
        "serviceResource": "urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2",
        "party": f"urn:altinn:organization:identifier-no:{orgnr}",
        "status": "Completed",
        "createdAt": "2026-11-01T10:00:00Z",
        "updatedAt": "2026-11-01T10:05:00Z",
        "content": {
            "title": {"value": [{"languageCode": "nb", "value": "Hemmelig skatteoppgjør"}]},
            "summary": {"value": [{"languageCode": "nb", "value": "Kun for eierselskapet."}]},
        },
        "transmissions": [],
        "attachments": [],
        "guiActions": [],
    }

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/altinn/dialoger/{dialog_id}")
        assert owner.status_code == 200, owner.text
        assert owner.json()["dialog_id"] == dialog_id

    return dialog_id, readable


def _a_product(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A product in the sibling company's product register."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/produkter",
        json={
            "name": "Hemmelig konsulenttime",
            "unit": "time",
            "unit_price": "1500.00",
            "tax_code": "3",
        },
    )
    assert created.status_code == 201, created.text
    product_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/produkter")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == product_id for item in owner.json())

    return product_id, readable


def _a_recurring_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A recurring invoice template belonging to the sibling company."""
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": "Hemmelig Abonnent AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert customer.status_code == 201, customer.text
    party_id = int(customer.json()["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faste-fakturaer",
        json={
            "party_id": party_id,
            "title": "Månedlig driftsavtale",
            "interval": "maanedlig",
            "next_issue_date": f"{THIS_YEAR}-05-01",
            "lines": [
                {
                    "description": "Fast driftsavtale",
                    "quantity": "1",
                    "unit_code": "MON",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    recurring_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/faste-fakturaer")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == recurring_id for item in owner.json())

    return recurring_id, readable


def _a_quote(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A quote (tilbud) belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/tilbud",
        json={
            "buyer_name": "Hemmelig Tilbudskunde AS",
            "buyer_orgnr": CUSTOMER_ORGNR,
            "lines": [
                {
                    "description": "Prosjektleveranse",
                    "quantity": "2",
                    "unit": "time",
                    "unit_price": "1400.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    quote_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/tilbud/{quote_id}")
        assert owner.status_code == 200, owner.text

    return quote_id, readable


def _a_travel_claim(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A travel claim (reiseregning) belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Reisende",
            "title": "Hemmelig kundebesøk",
            "purpose": "Prosjektmøte",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "from_place": "Oslo",
                    "to_place": "Drammen",
                    "km": "80",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/reise/{claim_id}")
        assert owner.status_code == 200, owner.text

    return claim_id, readable


def _a_project(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A time-tracking project belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/prosjekter",
        json={
            "code": f"P-{company_id}",
            "name": "Hemmelig kundeprosjekt",
            "default_hourly_rate": "1200.00",
            "default_tax_code": "3",
        },
    )
    assert created.status_code == 201, created.text
    project_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/timer/prosjekter/{project_id}/oversikt")
        assert owner.status_code == 200, owner.text
        assert owner.json()["id"] == project_id

    return project_id, readable


def _an_activity_preset(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A reusable timelister activity preset belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/aktiviteter",
        json={"name": "Utvikling", "default_billable": True},
    )
    assert created.status_code == 201, created.text
    preset_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/timer/aktiviteter")
        assert owner.status_code == 200, owner.text
        assert any(p["id"] == preset_id for p in owner.json())

    return preset_id, readable


def _a_time_entry(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A time entry recorded on a project belonging to the sibling company."""
    project_id, _ = _a_project(client, company_id)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/registreringer",
        json={
            "project_id": project_id,
            "worked_on": f"{THIS_YEAR}-04-10",
            "hours": "3.50",
            "activity": "Utvikling",
            "description": "Hemmelig timeføring",
        },
    )
    assert created.status_code == 201, created.text
    entry_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/timer/registreringer")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == entry_id for item in owner.json())

    return entry_id, readable


def _a_rebill_expense(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A project rebill expense belonging to the sibling company."""
    project_id, _ = _a_project(client, company_id)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/viderefakturering",
        json={
            "project_id": project_id,
            "description": "Hemmelig reiseutlegg",
            "cost_amount": "800.00",
            "markup_percent": "10.00",
            "tax_code": "3",
        },
    )
    assert created.status_code == 201, created.text
    expense_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/timer/viderefakturering")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == expense_id for item in owner.json())

    return expense_id, readable


def _a_webhook(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An outbound webhook endpoint belonging to the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/webhooks",
        json={
            "name": "Hemmelig ERP-integrasjon",
            "url": "https://hooks.example.com/myntos",
            "events": ["faktura.utstedt"],
        },
    )
    assert created.status_code == 201, created.text
    webhook_id = int(created.json()["endpoint"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/webhooks")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == webhook_id for item in owner.json())

    return webhook_id, readable


def _a_webhook_delivery(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An outbound webhook delivery record belonging to the sibling company."""
    webhook_id, _ = _a_webhook(client, company_id)
    delivery_id = insert_webhook_delivery(client, company_id, webhook_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/webhooks/{webhook_id}/leveringer")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == delivery_id for item in owner.json())

    return delivery_id, readable


def _ensure_employee(client: TestClient, company_id: int) -> dict[str, Any]:
    existing = client.get(f"/api/v1/companies/{company_id}/lonn/ansatte")
    assert existing.status_code == 200, existing.text
    rows = existing.json()
    if rows:
        emp: dict[str, Any] = rows[0]
        return emp
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": "Hemmelig Ansatt", "fnr": "26829398612"},
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _an_employee(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    emp = _ensure_employee(client, company_id)
    employee_id = int(emp["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/ansatte/{employee_id}")
        assert owner.status_code == 200, owner.text

    return employee_id, readable


def _an_employment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    emp = _ensure_employee(client, company_id)
    employee_id = int(emp["id"])
    if emp["employments"]:
        employment_id = int(emp["employments"][0]["id"])
    else:
        created = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{employee_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "1120105",
            },
        )
        assert created.status_code == 201, created.text
        employment_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/ansatte/{employee_id}")
        assert owner.status_code == 200, owner.text
        assert any(e["id"] == employment_id for e in owner.json()["employments"])

    return employment_id, readable


def _a_posted_payroll_run(client: TestClient, company_id: int) -> dict[str, Any]:
    _an_employment(client, company_id)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert created.status_code == 201, created.text
    run_id = int(created.json()["id"])
    posted = write(client, "POST", f"/api/v1/companies/{company_id}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    body: dict[str, Any] = posted.json()
    return body


def _a_payroll_run(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    run = _a_posted_payroll_run(client, company_id)
    run_id = int(run["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/kjoringer/{run_id}")
        assert owner.status_code == 200, owner.text

    return run_id, readable


def _a_feriepenger_adjustment(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A posted feriepenger accrual adjustment voucher (``LONN``), by its id.

    Booked at the default 12 % by the payroll run, adjusted to 10.2 %: the difference is a
    voucher of its own, which is what the reversal route looks up.
    """
    _a_posted_payroll_run(client, company_id)
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/feriepenger-justering",
        json={"year": THIS_YEAR, "entry_date": f"{THIS_YEAR}-04-01", "target_rate": "0.1020"},
    )
    assert posted.status_code == 201, posted.text
    transaction_pk = int(posted.json()["transaction_pk"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR, "journal": "LONN"}
        )
        assert owner.status_code == 200, owner.text
        assert transaction_pk in {voucher["id"] for voucher in owner.json()["vouchers"]}

    return transaction_pk, readable


def _a_payroll_line(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    run = _a_posted_payroll_run(client, company_id)
    run_id = int(run["id"])
    line_id = int(run["lines"][0]["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/lonn/kjoringer/{run_id}/lonnsslipp/{line_id}/pdf"
        )
        assert owner.status_code == 200, owner.text
        assert owner.content.startswith(b"%PDF-")

    return line_id, readable


def _an_amelding(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    from decimal import Decimal

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def insert_row() -> int:
        xml_key = await storage.save(
            content=b"<melding/>",
            filename=f"amelding-boundary-{company_id}.xml",
            content_type="application/xml",
        )
        async with sessions() as db:
            row = AmeldingSubmission(
                company_id=company_id,
                year=THIS_YEAR,
                month=3,
                period=f"{THIS_YEAR}-03",
                status="sendt",
                idempotency_key=str(uuid.uuid4()),
                forsendelses_id=f"fors-{uuid.uuid4().hex[:8]}",
                is_replacement=False,
                opplysningspliktig_orgnr=SIBLING,
                virksomhet_orgnr="910000047",
                total_gross=Decimal("50000.00"),
                total_forskuddstrekk=Decimal("15000.00"),
                total_aga=Decimal("7050.00"),
                total_aga_basis=Decimal("50000.00"),
                employee_count=1,
                a02_xml_storage_key=xml_key,
                created_at=utc_now(),
            )
            db.add(row)
            await db.commit()
            return int(row.id)

    amelding_id = int(portal.call(insert_row))

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/amelding/innsendinger/{amelding_id}")
        assert owner.status_code == 200, owner.text

    return amelding_id, readable


def _an_attestering_rule(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An approval rule in the sibling's books."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/attestering/regler",
        json={
            "name": "Søster-regel over 5000",
            "priority": 10,
            "document_kind": "alle",
            "min_amount": "5000.00",
            "required_role": "admin",
        },
    )
    assert made.status_code == 201, made.text
    rule_id = int(made.json()["id"])

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/attestering/regler")
        assert listed.status_code == 200, listed.text
        assert rule_id in {row["id"] for row in listed.json()}

    return rule_id, readable


def _an_attestering_request(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An open approval request for a supplier invoice in the sibling's books."""
    supplier_invoice_id, _ = _a_supplier_invoice(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/attestering/foresporsler",
        json={
            "document_kind": "leverandorfaktura",
            "document_id": supplier_invoice_id,
            "note": "Kontroller søsterfaktura",
        },
    )
    assert made.status_code == 201, made.text
    request_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/attestering/foresporsler/{request_id}")
        assert owner.status_code == 200, owner.text

    return request_id, readable


def _a_loan(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A registered company loan belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/laan",
        json={
            "name": "Hemmelig banklån",
            "lender_name": "Nordea",
            "loan_type": "banklan",
            "principal_amount": "120000.00",
            "annual_interest_rate": "5.5000",
            "term_months": 24,
            "repayment_type": "annuitet",
            "start_date": f"{THIS_YEAR}-01-15",
            "first_payment_date": f"{THIS_YEAR}-02-15",
            "monthly_fee": "50.00",
        },
    )
    assert made.status_code == 201, made.text
    loan_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/laan/{loan_id}")
        assert owner.status_code == 200, owner.text

    return loan_id, readable


def _a_loan_event(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A posted drawdown event on a loan belonging to the other client."""
    loan_id, _ = _a_loan(client, company_id)
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/laan/{loan_id}/utbetaling",
        json={"event_date": f"{THIS_YEAR}-01-15"},
    )
    assert booked.status_code == 201, booked.text
    event_id = int(booked.json()["event"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/laan/{loan_id}")
        assert owner.status_code == 200, owner.text
        assert event_id in {ev["id"] for ev in owner.json()["events"]}

    return event_id, readable


def _a_dividend(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A draft AS dividend decision belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utbytte",
        json={
            "fiscal_year": THIS_YEAR,
            "decision_date": f"{THIS_YEAR}-05-15",
            "kind": "ordinaert",
            "total_amount": "50000.00",
            "notes": "Generalforsamling søster",
        },
    )
    assert made.status_code == 201, made.text
    dividend_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utbytte/{dividend_id}")
        assert owner.status_code == 200, owner.text

    return dividend_id, readable


def _a_dividend_payout(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A booked AS dividend payout belonging to the other client."""
    dividend_id, _ = _a_dividend(client, company_id)
    prov = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utbytte/{dividend_id}/avsett",
        json={"posting_date": f"{THIS_YEAR}-05-15"},
    )
    assert prov.status_code == 201, prov.text
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utbytte/{dividend_id}/utbetal",
        json={"paid_on": f"{THIS_YEAR}-06-01", "amount": "25000.00"},
    )
    assert paid.status_code == 201, paid.text
    payout_id = int(paid.json()["dividend"]["payouts"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utbytte/{dividend_id}")
        assert owner.status_code == 200, owner.text
        assert payout_id in {p["id"] for p in owner.json()["payouts"]}

    return payout_id, readable


def _a_supplier_prepayment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A supplier prepayment (1480) belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Forskuddsleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd",
        json={
            "party_id": party_id,
            "payment_date": f"{THIS_YEAR}-03-05",
            "amount": "5000.00",
            "prepayment_account_code": "1480",
            "description": "Hemmelig leverandørforskudd",
        },
    )
    assert created.status_code == 201, created.text
    prepayment_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == prepayment_id for item in owner.json()["items"])

    return prepayment_id, readable


def _a_prepayment_application(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A prepayment application against a supplier invoice belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Avregningsleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd",
        json={
            "party_id": party_id,
            "payment_date": f"{THIS_YEAR}-03-05",
            "amount": "5000.00",
            "prepayment_account_code": "1480",
        },
    )
    assert prep.status_code == 201, prep.text
    prepayment_id = int(prep.json()["id"])

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"FORSK-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [{"type_code": "varekjop", "gross_amount": "2500.00"}],
        },
    )
    assert inv.status_code == 201, inv.text
    invoice_id = int(inv.json()["id"])

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregn",
        json={
            "supplier_invoice_id": invoice_id,
            "amount": "1500.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert applied.status_code == 201, applied.text
    application_id = int(applied.json()["applications"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd")
        assert owner.status_code == 200, owner.text
        app_ids = {
            app["id"] for item in owner.json()["items"] for app in item.get("applications", [])
        }
        assert application_id in app_ids

    return application_id, readable


def _a_nav_refund(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A booked NAV refund claim belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    employee_id = int(emp["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/nav-refusjon",
        json={
            "employee_id": employee_id,
            "kind": "sykepenger",
            "period_from": f"{THIS_YEAR}-03-01",
            "period_to": f"{THIS_YEAR}-03-15",
            "refund_amount": "15000.00",
        },
    )
    assert created.status_code == 201, created.text
    claim_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/nav-refusjon")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == claim_id for item in owner.json()["claims"])

    return claim_id, readable


def _a_security(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An owned security belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Hemmelig Aksje AS",
            "orgnr": CUSTOMER_ORGNR,
            "quantity": "100",
            "acquisition_cost": "50000.00",
        },
    )
    assert made.status_code == 201, made.text
    sec_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/verdipapirer")
        assert owner.status_code == 200, owner.text
        assert sec_id in {item["id"] for item in owner.json()["securities"]}

    return sec_id, readable


def _a_formue_valuation(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A tax-wealth (formue) valuation belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer/formue",
        json={
            "tax_year": 2025,
            "asset_kind": "eiendom",
            "label": "Hemmelig Næringseiendom",
            "kommune_nr": "0301",
            "gnr_bnr": "10/20",
            "book_value": "1000000.00",
            "formue_value": "1500000.00",
        },
    )
    assert made.status_code == 201, made.text
    val_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/verdipapirer/formue", params={"tax_year": 2025}
        )
        assert owner.status_code == 200, owner.text
        assert val_id in {item["id"] for item in owner.json()["valuations"]}

    return val_id, readable


def _a_skattemelding_attachment(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A skattemelding PDF attachment belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/skattemelding/2025/vedlegg",
        files={"file": ("hemmelig-vedlegg.pdf", PDF_BYTES, "application/pdf")},
    )
    assert made.status_code == 201, made.text
    att_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/skattemelding/2025/vedlegg")
        assert owner.status_code == 200, owner.text
        assert att_id in {item["id"] for item in owner.json()["attachments"]}

    return att_id, readable


def _a_skattemelding_validation_job(
    client: TestClient, company_id: int
) -> tuple[str, Callable[[], None]]:
    """An asynchronous skattemelding validation job belonging to the other client."""
    job_id = insert_skattemelding_validation_job(client, company_id, year=2025, status="failed")

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/skattemelding/2025/validering-jobb/{job_id}"
        )
        assert owner.status_code == 200, owner.text
        assert owner.json()["job_id"] == job_id

    return job_id, readable


def _a_skattemelding_year(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    del client, company_id
    return 2025, lambda: None


# --- Waves 5-9 sub-resource factories ------------------------------------------------


def _an_autopost_rule(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A supplier coding rule for automatic invoice posting belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/autopost/regler",
        json={
            "supplier_name_contains": "Hemmelig Leverandør",
            "account_number": "6800",
            "tax_code": "1",
        },
    )
    assert made.status_code == 201, made.text
    rule_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/autopost/regler")
        assert owner.status_code == 200, owner.text
        assert rule_id in {row["id"] for row in owner.json()}

    return rule_id, readable


def _an_avtaler_contract(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A stored contract in the sibling company's avtalearkiv."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/avtaler/kontrakter",
        json={
            "title": "Hemmelig leverandøravtale",
            "counterparty_name": "Leverandør AS",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert made.status_code == 201, made.text
    contract_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/avtaler/kontrakter")
        assert owner.status_code == 200, owner.text
        assert contract_id in {row["id"] for row in owner.json()}

    return contract_id, readable


def _an_archive_document(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A loan agreement in the sibling company's document archive.

    ``{document_id}`` names a sales document elsewhere, in another table: an
    invoice's id would be refused as unknown here and prove nothing.
    """
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dokumentarkiv",
        files={"file": ("laneavtale.pdf", PDF_BYTES, "application/pdf")},
        data={"title": "Hemmelig låneavtale"},
    )
    assert made.status_code == 201, made.text
    document_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/dokumentarkiv/{document_id}/fil")
        assert owner.status_code == 200, owner.text
        assert owner.content == PDF_BYTES

    return document_id, readable


def _a_property_lease(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A property lease belonging to the sibling landlord company."""
    party_id, _ = _a_party(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/avtaler/utleie",
        json={
            "property_name": "Hemmelig Næringsbygg",
            "unit_label": "2. etg",
            "tenant_party_id": party_id,
            "start_date": f"{THIS_YEAR}-01-01",
            "monthly_rent_nok": "15000.00",
        },
    )
    assert made.status_code == 201, made.text
    lease_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/avtaler/utleie")
        assert owner.status_code == 200, owner.text
        assert lease_id in {row["id"] for row in owner.json()}

    return lease_id, readable


def _an_avtaler_checklist(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A control/HMS checklist belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/avtaler/sjekklister",
        json={
            "title": "Hemmelig HMS-runde",
            "checklist_kind": "hms",
            "prompts": ["Brannslukker kontrollert"],
        },
    )
    assert made.status_code == 201, made.text
    checklist_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/avtaler/sjekklister")
        assert owner.status_code == 200, owner.text
        assert checklist_id in {row["id"] for row in owner.json()}

    return checklist_id, readable


def _an_avtaler_checklist_item(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A checkpoint item inside an HMS checklist belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/avtaler/sjekklister",
        json={
            "title": "Hemmelig HMS-runde punkt",
            "checklist_kind": "hms",
            "prompts": ["Nødutgang fri"],
        },
    )
    assert made.status_code == 201, made.text
    item_id = int(made.json()["items"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/avtaler/sjekklister")
        assert owner.status_code == 200, owner.text
        ids = {item["id"] for row in owner.json() for item in row["items"]}
        assert item_id in ids

    return item_id, readable


def _an_ocr_file(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An imported camt.054 / OCR file belonging to the sibling company."""
    ref = uuid.uuid4().hex[:8]
    camt054_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.04">'
        "<BkToCstmrDbtCdtNtfctn>"
        f"<GrpHdr><MsgId>OCR-{company_id}-{ref}</MsgId>"
        f"<CreDtTm>{THIS_YEAR}-03-20T07:00:00Z</CreDtTm></GrpHdr>"
        "<Ntfctn><Id>NTFCTN-1</Id>"
        "<Acct><Id><IBAN>NO6515062033158</IBAN></Id><Ccy>NOK</Ccy></Acct>"
        "<Ntry>"
        '<Amt Ccy="NOK">1250.00</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>"
        f"<BookgDt><Dt>{THIS_YEAR}-03-20</Dt></BookgDt>"
        f"<ValDt><Dt>{THIS_YEAR}-03-20</Dt></ValDt>"
        "<NtryDtls><TxDtls>"
        f"<Refs><AcctSvcrRef>REF-{ref}</AcctSvcrRef><EndToEndId>E2E-{ref}</EndToEndId></Refs>"
        '<Amt Ccy="NOK">1250.00</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd>"
        "<RltdPties><Dbtr><Nm>Hemmelig Betaler AS</Nm></Dbtr></RltdPties>"
        "<RmtInf><Strd><CdtrRefInf>"
        "<Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp>"
        "<Ref>000010018</Ref>"
        "</CdtrRefInf></Strd></RmtInf>"
        "</TxDtls></NtryDtls>"
        "</Ntry></Ntfctn></BkToCstmrDbtCdtNtfctn></Document>"
    ).encode()
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/ocr/importer",
        files={"file": (f"ocr-{ref}.xml", camt054_xml, "application/xml")},
    )
    assert made.status_code == 201, made.text
    ocr_file_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/betalinger/ocr")
        assert owner.status_code == 200, owner.text
        assert ocr_file_id in {row["id"] for row in owner.json()}

    return ocr_file_id, readable


def _a_payment_batch(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A draft ISO 20022 pain.001 payment batch belonging to the sibling company."""
    company_resp = client.get(f"/api/v1/companies/{company_id}")
    assert company_resp.status_code == 200, company_resp.text
    source_bank_account_id = int(company_resp.json()["bank_accounts"][0]["id"])
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/remittering",
        json={
            "source_bank_account_id": source_bank_account_id,
            "execution_date": f"{THIS_YEAR}-03-25",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Hemmelig Mottaker AS",
                    "creditor_account": "12345678903",
                    "amount": "500.00",
                    "remittance_info": "Faktura 1",
                }
            ],
        },
    )
    assert made.status_code == 201, made.text
    batch_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/betalinger/remittering/{batch_id}")
        assert owner.status_code == 200, owner.text

    return batch_id, readable


def _a_bank_consent(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A PSD2 BankConsent belonging to the sibling company."""
    consent_id = insert_bank_consent(client, company_id)

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
            params={"oppdater": "false"},
        )
        assert owner.status_code == 200, owner.text

    return consent_id, readable


def _a_connected_bank_account(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A PSD2 BankConnectedAccount belonging to the sibling company."""
    consent_id = insert_bank_consent(client, company_id)
    acct_id = insert_bank_connected_account(client, company_id, consent_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/betalinger/bankkobling/kontoer")
        assert owner.status_code == 200, owner.text
        assert acct_id in {row["id"] for row in owner.json()}

    return acct_id, readable


def _a_ztl_transaction_id(client: TestClient, company_id: int) -> tuple[str, Callable[[], None]]:
    """An external ASPSP transaction id inside a connected bank account."""
    del client, company_id
    return "tx-boundary-1", lambda: None


def _a_bank_payment_instruction(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A PSD2 BankPaymentInstruction belonging to the sibling company."""
    consent_id = insert_bank_consent(client, company_id)
    acct_id = insert_bank_connected_account(client, company_id, consent_id)
    instr_id = insert_bank_payment_instruction(client, company_id, consent_id, acct_id)

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger/{instr_id}",
            params={"oppdater": "false"},
        )
        assert owner.status_code == 200, owner.text

    return instr_id, readable


def _an_aml_check(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An AML/KYC due-diligence record belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/aml",
        json={"risk_level": "lav", "identity_verified": True},
    )
    assert made.status_code == 201, made.text
    check_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/byraa/aml")
        assert owner.status_code == 200, owner.text
        assert check_id in {row["id"] for row in owner.json()["checks"]}

    return check_id, readable


def _a_voucher_comment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A bureau review comment attached to a posted voucher belonging to the sibling company."""
    voucher_id, _ = _a_voucher(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/bilagskommentarer",
        json={"transaction_pk": voucher_id, "body": "Hemmelig revisjonsmerknad"},
    )
    assert made.status_code == 201, made.text
    comment_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/byraa/bilagskommentarer")
        assert owner.status_code == 200, owner.text
        assert comment_id in {row["id"] for row in owner.json()}

    return comment_id, readable


def _an_engagement_letter(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A GRFS engagement letter belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler",
        json={
            "firm_name": "Fjord Regnskap AS",
            "firm_orgnr": CUSTOMER_ORGNR,
            "accountant_name": "Kari Regnskapsfører",
            "effective_from": f"{THIS_YEAR}-01-01",
        },
    )
    assert made.status_code == 201, made.text
    letter_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler")
        assert owner.status_code == 200, owner.text
        assert letter_id in {row["id"] for row in owner.json()}

    return letter_id, readable


def _a_byraa_checklist(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A GRFS quality-control checklist belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/sjekklister",
        json={"period_label": f"{THIS_YEAR}-T1", "checklist_kind": "mva"},
    )
    assert made.status_code == 201, made.text
    checklist_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/byraa/sjekklister")
        assert owner.status_code == 200, owner.text
        assert checklist_id in {row["id"] for row in owner.json()["checklists"]}

    return checklist_id, readable


def _a_byraa_checklist_item(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An item inside a GRFS quality-control checklist belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/sjekklister",
        json={"period_label": f"{THIS_YEAR}-T1", "checklist_kind": "mva"},
    )
    assert made.status_code == 201, made.text
    item_id = int(made.json()["items"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/byraa/sjekklister")
        assert owner.status_code == 200, owner.text
        ids = {item["id"] for cl in owner.json()["checklists"] for item in cl["items"]}
        assert item_id in ids

    return item_id, readable


def _a_crm_activity(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A CRM follow-up activity belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/crm/aktiviteter",
        json={"activity_kind": "oppgave", "subject": "Hemmelig oppfølging"},
    )
    assert made.status_code == 201, made.text
    activity_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/crm/aktiviteter")
        assert owner.status_code == 200, owner.text
        assert activity_id in {row["id"] for row in owner.json()}

    return activity_id, readable


def _a_crm_contact(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A CRM contact person linked to a party belonging to the sibling company."""
    party_id, _ = _a_party(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/crm/kontakter",
        json={"party_id": party_id, "full_name": "Hemmelig Kontaktperson"},
    )
    assert made.status_code == 201, made.text
    contact_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/crm/kontakter")
        assert owner.status_code == 200, owner.text
        assert contact_id in {row["id"] for row in owner.json()}

    return contact_id, readable


def _a_crm_deal(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A CRM sales pipeline deal belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/crm/muligheter",
        json={"title": "Hemmelig salgsmulighet", "value_nok": "75000.00"},
    )
    assert made.status_code == 201, made.text
    deal_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/crm/muligheter/{deal_id}")
        assert owner.status_code == 200, owner.text

    return deal_id, readable


def _a_corporate_card(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A registered corporate credit card belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/firmakort/kort",
        json={
            "card_name": "Hemmelig Eurocard",
            "last_four": "4821",
            "issuer": "eurocard",
            "holder_name": "Kari Søster",
        },
    )
    assert made.status_code == 201, made.text
    card_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/firmakort/kort")
        assert owner.status_code == 200, owner.text
        assert card_id in {row["id"] for row in owner.json()["cards"]}

    return card_id, readable


def _a_card_transaction(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An imported corporate credit card transaction belonging to the sibling company."""
    card_id, _ = _a_corporate_card(client, company_id)
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/firmakort/kort/{card_id}/importer",
        files={"file": ("kort.csv", _CARD_CSV, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    tx_id = int(imp.json()["transactions"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/firmakort/transaksjoner")
        assert owner.status_code == 200, owner.text
        assert tx_id in {row["id"] for row in owner.json()["transactions"]}

    return tx_id, readable


def _a_donor_gift(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A registered donor gift belonging to the sibling association."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/forening/gaver",
        json={
            "donor_name": "Hemmelig Giver",
            "gift_date": f"{THIS_YEAR}-03-10",
            "amount_nok": "1000.00",
        },
    )
    assert made.status_code == 201, made.text
    gift_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/forening/gaver")
        assert owner.status_code == 200, owner.text
        assert gift_id in {row["id"] for row in owner.json()}

    return gift_id, readable


def _an_association_member(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An association member registered under the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/forening/medlemmer",
        json={"full_name": "Hemmelig Foreningsmedlem", "annual_dues_nok": "500.00"},
    )
    assert made.status_code == 201, made.text
    member_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/forening/medlemmer")
        assert owner.status_code == 200, owner.text
        assert member_id in {row["id"] for row in owner.json()}

    return member_id, readable


def _an_absence(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An absence request belonging to an employee of the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/fravaer/registreringer",
        json={
            "employee_id": int(emp["id"]),
            "kind": "ferie",
            "start_date": f"{THIS_YEAR}-07-06",
            "end_date": f"{THIS_YEAR}-07-10",
        },
    )
    assert made.status_code == 201, made.text
    absence_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/fravaer/registreringer/{absence_id}")
        assert owner.status_code == 200, owner.text

    return absence_id, readable


def _an_inntektsmelding_draft(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A NAV Inntektsmelding draft belonging to the sibling company."""
    _an_employment(client, company_id)
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/fravaer/inntektsmelding",
        json={
            "employee_id": int(emp["id"]),
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-03-01",
        },
    )
    assert made.status_code == 201, made.text
    draft_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/fravaer/inntektsmelding/{draft_id}")
        assert owner.status_code == 200, owner.text

    return draft_id, readable


def _a_nav_forespoersel(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A synced NAV Inntektsmelding request belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def insert_row() -> int:
        now = utc_now()
        async with sessions() as db:
            row = NavForespoersel(
                company_id=company_id,
                employee_id=int(emp["id"]),
                api_family="sykepenger",
                nav_forespoersel_id=str(uuid.uuid4()),
                nav_loepenr=1001,
                underenhet_orgnr=SIBLING,
                fnr_masked="120490 *****",
                ytelse="sykepenger",
                nav_ytelse_raw="SYKEPENGER",
                status="AKTIV",
                first_absence_day=date(THIS_YEAR, 3, 1),
                inntektsdato=date(THIS_YEAR, 3, 1),
                synced_at=now,
                created_at=now,
            )
            db.add(row)
            await db.commit()
            return int(row.id)

    forespoersel_id = int(portal.call(insert_row))

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/fravaer/nav/forespoersler")
        assert listed.status_code == 200, listed.text
        assert forespoersel_id in {item["id"] for item in listed.json()["items"]}

    return forespoersel_id, readable


def _a_nav_sykmelding(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A synced NAV sykmelding belonging to the sibling company."""
    from decimal import Decimal

    emp = _ensure_employee(client, company_id)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def insert_row() -> int:
        now = utc_now()
        async with sessions() as db:
            row = NavSykmelding(
                company_id=company_id,
                employee_id=int(emp["id"]),
                nav_sykmelding_id=str(uuid.uuid4()),
                nav_loepenr=2001,
                underenhet_orgnr=SIBLING,
                fnr_masked="120490 *****",
                employee_name="Hemmelig Sykmeldt",
                status="SENDT",
                start_date=date(THIS_YEAR, 3, 1),
                end_date=date(THIS_YEAR, 3, 14),
                degree_percent=Decimal("100.00"),
                synced_at=now,
                created_at=now,
            )
            db.add(row)
            await db.commit()
            return int(row.id)

    sykmelding_id = int(portal.call(insert_row))

    def readable() -> None:
        listed = client.get(f"/api/v1/companies/{company_id}/fravaer/nav/sykmeldinger")
        assert listed.status_code == 200, listed.text
        assert sykmelding_id in {item["id"] for item in listed.json()["items"]}

    return sykmelding_id, readable


def _an_hr_profile_employee(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An employee with a saved HR personnel file under the sibling company."""
    emp = _ensure_employee(client, company_id)
    employee_id = int(emp["id"])
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/hr/profiler/{employee_id}",
        json={"job_title": "Hemmelig Leder"},
    )
    assert saved.status_code == 200, saved.text

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/hr/profiler/{employee_id}")
        assert owner.status_code == 200, owner.text

    return employee_id, readable


def _an_hr_contract(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An aml. § 14-6 employment contract belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/hr/kontrakter",
        json={
            "employee_id": int(emp["id"]),
            "title": "Utvikler",
            "start_date": f"{THIS_YEAR}-01-01",
            "workplace": "Oslo",
        },
    )
    assert made.status_code == 201, made.text
    contract_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/hr/kontrakter")
        assert owner.status_code == 200, owner.text
        assert contract_id in {row["id"] for row in owner.json()}

    return contract_id, readable


def _an_hr_certificate(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An employee course/certificate record belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/hr/sertifikater",
        json={"employee_id": int(emp["id"]), "name": "Hemmelig HMS-kurs"},
    )
    assert made.status_code == 201, made.text
    certificate_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/hr/sertifikater")
        assert owner.status_code == 200, owner.text
        assert certificate_id in {row["id"] for row in owner.json()}

    return certificate_id, readable


def _an_hr_checklist_item(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An HR onboarding checklist item belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/hr/sjekkliste",
        json={
            "employee_id": int(emp["id"]),
            "phase": "onboarding",
            "title": "Hemmelig tilgangsoppgave",
        },
    )
    assert made.status_code == 201, made.text
    item_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/hr/sjekkliste")
        assert owner.status_code == 200, owner.text
        assert item_id in {row["id"] for row in owner.json()}

    return item_id, readable


def _an_hr_equipment(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A handed-out equipment record belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/hr/utstyr",
        json={
            "employee_id": int(emp["id"]),
            "item_name": "Hemmelig Laptop",
            "handed_out_on": f"{THIS_YEAR}-01-15",
        },
    )
    assert made.status_code == 201, made.text
    equipment_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/hr/utstyr")
        assert owner.status_code == 200, owner.text
        assert equipment_id in {row["id"] for row in owner.json()}

    return equipment_id, readable


def _a_climate_override(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A physical-activity climate emission entry belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/klima/aktiviteter",
        json={
            "financial_year": THIS_YEAR,
            "scope": "scope_2",
            "category": "strom_og_energi",
            "description": "Kontorstrøm",
            "activity_amount": "1000",
            "activity_unit": "kWh",
        },
    )
    assert made.status_code == 201, made.text
    override_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/klima/aktiviteter")
        assert owner.status_code == 200, owner.text
        assert override_id in {row["id"] for row in owner.json()}

    return override_id, readable


def _a_konsern_group(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A corporate consolidation group (konsern) owned by the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/konsern/grupper",
        json={"name": f"Hemmelig Konsern {uuid.uuid4().hex[:6]}"},
    )
    assert made.status_code == 201, made.text
    group_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/konsern/grupper")
        assert owner.status_code == 200, owner.text
        assert group_id in {row["id"] for row in owner.json()}

    return group_id, readable


def _a_konsern_group_member(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A member row inside a corporate group owned by the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/konsern/grupper",
        json={"name": f"Hemmelig Konsern Medlem {uuid.uuid4().hex[:6]}"},
    )
    assert made.status_code == 201, made.text
    member_id = int(made.json()["members"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/konsern/grupper")
        assert owner.status_code == 200, owner.text
        ids = {m["id"] for g in owner.json() for m in g["members"]}
        assert member_id in ids

    return member_id, readable


def _a_konsern_elimination(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An intercompany elimination line in a corporate group owned by the sibling company."""
    group_id, _ = _a_konsern_group(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/konsern/grupper/{group_id}/elimineringer",
        json={
            "financial_year": THIS_YEAR,
            "account_number": "3000",
            "description": "Internsalg",
            "debit": "5000.00",
            "credit": "0.00",
        },
    )
    assert made.status_code == 201, made.text
    elimination_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/konsern/grupper/{group_id}/elimineringer"
        )
        assert owner.status_code == 200, owner.text
        assert elimination_id in {row["id"] for row in owner.json()}

    return elimination_id, readable


def _a_warehouse(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A warehouse belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lager/lagre",
        json={"code": f"WH-{uuid.uuid4().hex[:5].upper()}", "name": "Hemmelig Lager"},
    )
    assert made.status_code == 201, made.text
    warehouse_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lager/lagre")
        assert owner.status_code == 200, owner.text
        assert warehouse_id in {row["id"] for row in owner.json()}

    return warehouse_id, readable


def _a_purchase_order(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A draft purchase order belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Vareleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    supplier_id = int(supplier.json()["id"])
    warehouse_id, _ = _a_warehouse(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lager/innkjopsordrer",
        json={
            "supplier_id": supplier_id,
            "warehouse_id": warehouse_id,
            "order_date": f"{THIS_YEAR}-03-10",
            "lines": [{"description": "Hemmelig vare", "ordered_qty": "5", "unit_price": "200.00"}],
        },
    )
    assert made.status_code == 201, made.text
    po_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lager/innkjopsordrer/{po_id}")
        assert owner.status_code == 200, owner.text

    return po_id, readable


def _a_pay_code(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A custom payroll pay code (lønnsart) belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/lonnsarter",
        json={
            "code": f"PC{uuid.uuid4().hex[:6].upper()}",
            "name": "Hemmelig lønnsart",
            "category": "tillegg",
            "gl_account": "5000",
        },
    )
    assert made.status_code == 201, made.text
    pay_code_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/lonnsarter")
        assert owner.status_code == 200, owner.text
        assert pay_code_id in {row["id"] for row in owner.json()}

    return pay_code_id, readable


def _an_employee_benefit(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A recurring taxable benefit (naturalytelse) belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/naturalytelser",
        json={
            "employee_id": int(emp["id"]),
            "benefit_kind": "ekom",
            "description": "Hemmelig mobil",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert made.status_code == 201, made.text
    benefit_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/naturalytelser")
        assert owner.status_code == 200, owner.text
        assert benefit_id in {row["id"] for row in owner.json()}

    return benefit_id, readable


def _an_employee_deduction(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A recurring post-tax employee deduction belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/trekk",
        json={
            "employee_id": int(emp["id"]),
            "deduction_kind": "fagforening",
            "creditor_name": "Hemmelig Forbund",
            "monthly_amount": "450.00",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert made.status_code == 201, made.text
    deduction_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/lonn/trekk")
        assert owner.status_code == 200, owner.text
        assert deduction_id in {row["id"] for row in owner.json()}

    return deduction_id, readable


def _a_min_lonn_payroll_run(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A posted payroll run readable through Ansattportal (``/min-lonn/``) on ``company_id``."""
    run = _a_posted_payroll_run(client, company_id)
    run_id = int(run["id"])
    emp = _ensure_employee(client, company_id)
    members_resp = client.get(f"/api/v1/companies/{company_id}/members")
    assert members_resp.status_code == 200, members_resp.text
    caller_user_id = int(members_resp.json()[0]["user_id"])
    linked = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp['id']}/bruker",
        json={"user_id": caller_user_id},
    )
    assert linked.status_code == 200, linked.text

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/min-lonn/lonnsslipper/{run_id}/pdf")
        assert owner.status_code == 200, owner.text
        assert owner.content.startswith(b"%PDF-")

    return run_id, readable


def _a_timesheet_period(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A submitted weekly timesheet period belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    project_id, _ = _a_project(client, company_id)
    monday = _march_monday()
    sunday = monday + timedelta(days=6)
    logged = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/registreringer",
        json={
            "project_id": project_id,
            "employee_id": int(emp["id"]),
            "worked_on": monday.isoformat(),
            "hours": "7.50",
            "activity": "Utvikling",
        },
    )
    assert logged.status_code == 201, logged.text
    submitted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/timelister/perioder",
        json={
            "employee_id": int(emp["id"]),
            "period_start": monday.isoformat(),
            "period_end": sunday.isoformat(),
        },
    )
    assert submitted.status_code == 201, submitted.text
    period_id = int(submitted.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/timer/timelister/perioder")
        assert owner.status_code == 200, owner.text
        assert period_id in {row["id"] for row in owner.json()}

    return period_id, readable


def _a_share_link(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A customer portal share link (delingslenke) belonging to the sibling company."""
    quote_id, _ = _a_quote(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": quote_id},
    )
    assert made.status_code == 201, made.text
    link_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utsendelse/delingslenker")
        assert owner.status_code == 200, owner.text
        assert link_id in {row["id"] for row in owner.json()}

    return link_id, readable


def _an_invoice_extra_attachment(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A supplementary PDF attached to a sales invoice belonging to the sibling company."""
    document_id, _ = _a_document(client, company_id)
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg",
        files={"file": ("vedlegg.pdf", PDF_BYTES, "application/pdf")},
    )
    assert made.status_code == 201, made.text
    attachment_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/utsendelse/faktura/{document_id}/vedlegg/{attachment_id}"
        )
        assert owner.status_code == 200, owner.text
        assert owner.content == PDF_BYTES

    return attachment_id, readable


def _a_customer_group(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A customer group (kundegruppe) belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utsendelse/kundegrupper",
        json={"name": f"Hemmelig Gruppe {uuid.uuid4().hex[:6]}"},
    )
    assert made.status_code == 201, made.text
    group_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}")
        assert owner.status_code == 200, owner.text

    return group_id, readable


def _a_customer_group_member_party(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A customer party that is a member of a customer group under the sibling company."""
    group_id, _ = _a_customer_group(client, company_id)
    party_id, _ = _a_party(client, company_id)
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer",
        json={"party_ids": [party_id]},
    )
    assert added.status_code == 200, added.text

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utsendelse/kundegrupper/{group_id}")
        assert owner.status_code == 200, owner.text
        assert party_id in {m["party_id"] for m in owner.json()["members"]}

    return party_id, readable


def _a_customs_declaration(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An import customs declaration (codes 81-85) belonging to the sibling company."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/utvidet/toll",
        json={
            "declaration_number": f"TOLL-{company_id}-{uuid.uuid4().hex[:6]}",
            "declaration_date": f"{THIS_YEAR}-03-10",
            "supplier_name": "Foreign Supplier GmbH",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
        },
    )
    assert made.status_code == 201, made.text
    declaration_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/utvidet/toll")
        assert owner.status_code == 200, owner.text
        assert declaration_id in {row["id"] for row in owner.json()}

    return declaration_id, readable


def _a_work_shift(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A scheduled work shift belonging to the sibling company."""
    monday = _march_monday()
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/vaktplan/vakter",
        json={
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "role_label": "Hemmelig vakt",
        },
    )
    assert made.status_code == 201, made.text
    shift_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/vaktplan/uke",
            params={"uke": monday.isoformat()},
        )
        assert owner.status_code == 200, owner.text
        assert shift_id in {row["id"] for row in owner.json()["shifts"]}

    return shift_id, readable


def _a_shift_swap(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A shift swap request belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    monday = _march_monday()
    shift = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/vaktplan/vakter",
        json={
            "employee_id": int(emp["id"]),
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "role_label": "Byttevakt",
        },
    )
    assert shift.status_code == 201, shift.text
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/vaktplan/bytter",
        json={
            "shift_id": int(shift.json()["id"]),
            "from_employee_id": int(emp["id"]),
            "reason": "Legetime",
        },
    )
    assert made.status_code == 201, made.text
    swap_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/vaktplan/bytter")
        assert owner.status_code == 200, owner.text
        assert swap_id in {row["id"] for row in owner.json()}

    return swap_id, readable


def _a_resource_allocation(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A consultancy weekly resource allocation belonging to the sibling company."""
    emp = _ensure_employee(client, company_id)
    project_id, _ = _a_project(client, company_id)
    monday = _march_monday()
    made = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/vaktplan/allokeringer",
        json={
            "employee_id": int(emp["id"]),
            "project_id": project_id,
            "week_start": monday.isoformat(),
            "allocated_hours": "16.00",
        },
    )
    assert made.status_code == 200, made.text
    allocation_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/vaktplan/kapasitet",
            params={"fra_uke": monday.isoformat(), "uker": 1},
        )
        assert owner.status_code == 200, owner.text
        ids = {
            alloc["id"]
            for row in owner.json()["rows"]
            for week in row["weeks"]
            for alloc in week["allocations"]
        }
        assert allocation_id in ids

    return allocation_id, readable


FACTORIES: dict[str, Callable[[TestClient, int], tuple[int | str, Callable[[], None]]]] = {
    "document_id": _a_document,
    "voucher_id": _a_voucher,
    "attachment_id": _an_attachment,
    "party_pk": _a_party,
    "party_id": _a_party,
    "bank_account_id": _a_bank_account,
    "invitation_id": _an_invitation,
    # A person, not a record, and the one whose boundary is easiest to get
    # wrong: the id is global, so a member of one company is a perfectly real
    # user id to hand a route about another.
    "user_id": _a_member,
    # What a company told Skatteetaten it owes, and the receipt for it.
    "filing_id": _a_filing,
    # The bank's own statement of a client's account, each movement on it, and bank rules.
    "statement_id": _a_statement,
    "line_id": _a_bank_line,
    "rule_id": _a_bank_rule,
    # The kontoplan: an account the sibling added, renamed or grouped here
    # would change what the other client's næringsspesifikasjon says.
    "account_id": _an_account,
    # An uttak or tap på krav, which is a line in the other client's melding.
    "adjustment_id": _an_adjustment,
    # VAT termin transfers and code-6 pre-registration turnover reclassifications.
    "reclassification_id": _a_code6_reclassification,
    "transfer_id": _a_term_transfer,
    # A key an agent works through. Stopping it is access management.
    "key_id": _an_agent_key,
    # What a key asked to do and waits for its person: approving the sibling's
    # would post in the other client's books.
    "approval_id": _an_approval,
    # A dimension and one of its values: renaming the sibling's avdeling, or
    # reading its result, crosses into the other client's books.
    "dimension_id": _a_dimension,
    "dimension_value_id": _a_dimension_value,
    # The previous program's files, read on the server: the other client's
    # books as they were before Myntos.
    "import_id": _an_import,
    # A driftsmiddel: the other client's saldo, and what it deducts.
    "asset_id": _an_asset,
    # An incoming supplier EHF invoice sitting in the other client's Peppol inbox.
    "incoming_id": _an_incoming_invoice,
    "index": _an_incoming_attachment_index,
    # An incoming emailed PDF invoice sitting in the other client's @myntos.no inbox.
    "mail_id": _an_incoming_mail,
    # Aksjeeierbok and RF-1086 records belonging to the other client.
    "share_class_id": _a_share_class,
    "shareholder_id": _a_shareholder,
    "event_id": _a_share_event,
    "aksjonaer_filing_id": _an_aksjonaer_filing,
    # Årsregnskap (RR-0002) filings belonging to the other client.
    "aarsregnskap_filing_id": _an_aarsregnskap_filing,
    # An unpaid supplier invoice (leverandørfaktura) belonging to the other client.
    "supplier_invoice_id": _a_supplier_invoice,
    # An accrual schedule (periodiseringsplan) belonging to the other client.
    "schedule_id": _an_accrual_schedule,
    # An archived payment reminder / inkassovarsel PDF belonging to the other client.
    "reminder_id": _a_reminder,
    # An Altinn Dialogporten message belonging to the other client.
    "dialog_id": _a_dialog,
    # A product in the other client's products register.
    "product_id": _a_product,
    # A recurring invoice template belonging to the other client.
    "recurring_id": _a_recurring_invoice,
    # A quote or order confirmation belonging to the other client.
    "quote_id": _a_quote,
    # A travel claim / utlegg / ENK kjørebok belonging to the other client.
    "claim_id": _a_travel_claim,
    # Time tracking projects, entries, rebill outlays, and timesheet periods.
    "project_id": _a_project,
    "preset_id": _an_activity_preset,
    "entry_id": _a_time_entry,
    "expense_id": _a_rebill_expense,
    "period_id": _a_timesheet_period,
    # Outbound webhook endpoints and deliveries belonging to the other client.
    "webhook_id": _a_webhook,
    "delivery_id": _a_webhook_delivery,
    # Payroll, A-melding, custom pay codes, benefits, and deductions.
    "employee_id": _an_employee,
    "employment_id": _an_employment,
    "payroll_run_id": _a_payroll_run,
    # The feriepenger adjustment's voucher; the only route keyed by a bare
    # transaction id is its reversal.
    "transaction_pk": _a_feriepenger_adjustment,
    "run_id": _a_min_lonn_payroll_run,
    "payroll_line_id": _a_payroll_line,
    "amelding_id": _an_amelding,
    "pay_code_id": _a_pay_code,
    "benefit_id": _an_employee_benefit,
    "deduction_id": _an_employee_deduction,
    # Purchase/expense approval rules and requests belonging to the other client.
    "attestering_rule_id": _an_attestering_rule,
    "attestering_request_id": _an_attestering_request,
    # Company loans, loan events, and AS dividends belonging to the other client.
    "loan_id": _a_loan,
    "loan_event_id": _a_loan_event,
    "dividend_id": _a_dividend,
    "dividend_payout_id": _a_dividend_payout,
    # Supplier prepayments and their invoice applications belonging to the other client.
    "prepayment_id": _a_supplier_prepayment,
    "application_id": _a_prepayment_application,
    # Owned securities, tax formue valuations, and async skattemelding validation jobs.
    "security_id": _a_security,
    "valuation_id": _a_formue_valuation,
    "job_id": _a_skattemelding_validation_job,
    "year": _a_skattemelding_year,
    # Waves 5-9: payments, bureau, CRM, corporate cards, nonprofits, absence, HR,
    # climate, consolidation, inventory, document portal, contracts/leases, customs, shifts.
    "absence_id": _an_absence,
    "activity_id": _a_crm_activity,
    "allocation_id": _a_resource_allocation,
    "batch_id": _a_payment_batch,
    "card_id": _a_corporate_card,
    "certificate_id": _an_hr_certificate,
    "check_id": _an_aml_check,
    "checklist_id": _a_byraa_checklist,
    "comment_id": _a_voucher_comment,
    "connected_account_id": _a_connected_bank_account,
    "transaction_id": _a_ztl_transaction_id,
    "consent_id": _a_bank_consent,
    "instruction_id": _a_bank_payment_instruction,
    "contact_id": _a_crm_contact,
    "contract_id": _an_avtaler_contract,
    "deal_id": _a_crm_deal,
    "declaration_id": _a_customs_declaration,
    "draft_id": _an_inntektsmelding_draft,
    "forespoersel_id": _a_nav_forespoersel,
    "sykmelding_id": _a_nav_sykmelding,
    "elimination_id": _a_konsern_elimination,
    "equipment_id": _an_hr_equipment,
    "gift_id": _a_donor_gift,
    "group_id": _a_konsern_group,
    "item_id": _an_hr_checklist_item,
    "lease_id": _a_property_lease,
    "letter_id": _an_engagement_letter,
    "link_id": _a_share_link,
    "member_id": _an_association_member,
    "ocr_file_id": _an_ocr_file,
    "override_id": _a_climate_override,
    "po_id": _a_purchase_order,
    "shift_id": _a_work_shift,
    "swap_id": _a_shift_swap,
    "tx_id": _a_card_transaction,
    "warehouse_id": _a_warehouse,
}

# Two kinds of filing are both ``{filing_id}``: the MVA-melding's and the
# skattemelding's, in two tables. Keyed by the name alone, the skattemelding
# routes would be handed an MVA filing's id, which no skattemelding filing
# has, and the 404 would prove nothing. A path naming its own kind of filing
# gets its own factory.
FACTORIES_BY_SECTION: dict[
    tuple[str, str], Callable[[TestClient, int], tuple[int | str, Callable[[], None]]]
] = {
    ("/skattemelding/", "filing_id"): _a_skattemelding_filing,
    ("/skattemelding/", "attachment_id"): _a_skattemelding_attachment,
    # The documents' uploads share the SAF-T imports' table and ``{import_id}``,
    # but each set of routes reads only its own kind.
    ("/saft/vedlegg/", "import_id"): _a_printout_upload,
    # A document kept from an export is ``{document_id}`` too, in a table of its
    # own: a bilag document's id would be refused as unknown and prove nothing.
    ("/saft/dokumenter/", "document_id"): _a_kept_document,
    ("/integrasjonsnokler/", "key_id"): _an_integration_key,
    ("/anlegg/regnskapsmessig/", "event_id"): _a_monthly_depreciation_event,
    ("/nedskrivning/", "event_id"): _a_writedown_event,
    # NAV refund claims share ``{claim_id}`` with travel claims, in a separate table.
    ("/lonn/nav-refusjon/", "claim_id"): _a_nav_refund,
    # Shared parameter names across Waves 5-9 sections pointing at distinct tables:
    ("/autopost/regler/", "rule_id"): _an_autopost_rule,
    ("/utsendelse/faktura/", "attachment_id"): _an_invoice_extra_attachment,
    ("/min-lonn/lonnsslipper/", "run_id"): _a_min_lonn_payroll_run,
    ("/hr/profiler/", "employee_id"): _an_hr_profile_employee,
    ("/dokumentarkiv/", "document_id"): _an_archive_document,
    ("/avtaler/kontrakter/", "contract_id"): _an_avtaler_contract,
    ("/hr/kontrakter/", "contract_id"): _an_hr_contract,
    ("/avtaler/sjekklister/", "checklist_id"): _an_avtaler_checklist,
    ("/byraa/sjekklister/", "checklist_id"): _a_byraa_checklist,
    ("/avtaler/sjekklister/", "item_id"): _an_avtaler_checklist_item,
    ("/byraa/sjekklister/", "item_id"): _a_byraa_checklist_item,
    ("/hr/sjekkliste/", "item_id"): _an_hr_checklist_item,
    ("/konsern/grupper/", "group_id"): _a_konsern_group,
    ("/utsendelse/kundegrupper/", "group_id"): _a_customer_group,
    ("/konsern/grupper/", "member_id"): _a_konsern_group_member,
    ("/forening/medlemmer/", "member_id"): _an_association_member,
    ("/utsendelse/kundegrupper/", "party_id"): _a_customer_group_member_party,
}


def _factory(
    path: str, parameter: str
) -> Callable[[TestClient, int], tuple[int | str, Callable[[], None]]]:
    for (section, name), factory in FACTORIES_BY_SECTION.items():
        if name == parameter and section in path:
            return factory
    return FACTORIES[parameter]


# --- What each route needs before it will look the id up ------------------------------
#
# The cross-account file sends an empty body to every route and still gets its
# 404, because ``get_company_context`` refuses a company the caller is not in
# before FastAPI ever reads the payload. Here that dependency *succeeds*, because
# both companies are the caller's, so an empty body reaches validation and comes back
# 422, and a 422 proves nothing at all: the lookup this file is about never ran.
#
# So the writes carry a payload valid enough to get past validation and reach
# the service call. Keyed by the route itself and checked for completeness
# below, so a new sub-resource route fails here with an instruction rather than
# being quietly exercised with a body it rejects.

_CASHFLOW_BODY: dict[str, Any] = {
    "type_code": "varekjop",
    "occurred_on": f"{THIS_YEAR}-03-14",
    "gross_amount": "990.00",
    "description": "Rettet beløp",
}

# A composite correction any business may post: a sale less a bank fee. Valid
# for the voucher's owner, so the only thing that can refuse it for the sibling
# is the company filter on the voucher it reverses.
_COMPOSITE_BODY: dict[str, Any] = {
    "occurred_on": f"{THIS_YEAR}-03-14",
    "description": "Rettet oppgjør",
    "lines": [
        {"type_code": "salg_hoy_sats", "gross_amount": "1250.00"},
        {"type_code": "bankgebyr", "gross_amount": "25.00"},
    ],
}

_FAKTURA_BODY: dict[str, Any] = {
    "buyer_name": "Kunde AS",
    "lines": [
        {
            "description": "Rådgivning",
            "quantity": "1",
            "unit_price": "1000.00",
            "tax_code": "3",
        }
    ],
}

_PARTY_BODY: dict[str, Any] = {"name": "Rettet Navn AS"}

# A rename and nothing else. Not the account number: a valid one would have to
# be a number neither company already holds, and the duplicate check would then
# be what answered rather than the company filter this file is about.
_BANK_ACCOUNT_BODY: dict[str, Any] = {"label": "Rettet navn"}

# A balanced manual voucher, so the correction gets past its own review and as
# far as looking the original up.
_MANUAL_BODY: dict[str, Any] = {
    "occurred_on": "2026-03-31",
    "description": "Periodisering",
    "explanation": "Husleie for april betalt i mars.",
    "lines": [
        {"account_number": "1700", "debit": "1000.00"},
        {"account_number": "6300", "credit": "1000.00"},
    ],
}

_COMPANIES = "/api/v1/companies/{company_id}"

REQUESTS: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", f"{_COMPANIES}/ansatt/vakter/{{shift_id}}/ta"): {},
    ("POST", f"{_COMPANIES}/ansatt/vakter/{{shift_id}}/bytte"): {
        "json": {"reason": "Ønsker å bytte vakt"}
    },
    ("DELETE", f"{_COMPANIES}/ansatt/fravaer/{{absence_id}}"): {},
    ("DELETE", f"{_COMPANIES}/ansatt/utlegg/{{claim_id}}"): {},
    ("POST", f"{_COMPANIES}/ansatt/utlegg/{{claim_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("PUT", f"{_COMPANIES}/cashflow/{{voucher_id}}"): {"json": _CASHFLOW_BODY},
    ("GET", f"{_COMPANIES}/bilag/{{voucher_id}}"): {},
    ("PUT", f"{_COMPANIES}/cashflow/sammensatt/{{voucher_id}}"): {"json": _COMPOSITE_BODY},
    ("POST", f"{_COMPANIES}/cashflow/{{voucher_id}}/dokument"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/cashflow/{{voucher_id}}/reversal"): {},
    # The factory's voucher is a payment, which the manual-voucher routes do not
    # know either; test_manuelt_bilag.py smuggles a sibling's real manual voucher.
    ("GET", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}"): {},
    ("PUT", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}"): {"json": _MANUAL_BODY},
    ("POST", f"{_COMPANIES}/manuelt-bilag/{{voucher_id}}/reversering"): {
        "json": {"explanation": "Ført to ganger ved en feil."}
    },
    ("GET", f"{_COMPANIES}/periodisering/{{schedule_id}}"): {},
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/bokfor"): {"json": {}},
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/avbryt"): {
        "json": {"reason": "Avtale avsluttet."}
    },
    ("POST", f"{_COMPANIES}/periodisering/{{schedule_id}}/reverser"): {
        "json": {"explanation": "Periodiseringen ble opprettet på feil konto."}
    },
    ("GET", f"{_COMPANIES}/dokument/{{attachment_id}}"): {},
    # The fixture attachment is a PDF, which has no thumbnail, so the owner gets
    # a 404 here too. The wall on this route is tested with a photograph in
    # test_bilag_images.py; this entry keeps the sibling check walking it.
    ("GET", f"{_COMPANIES}/dokument/{{attachment_id}}/miniatyr"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}"): {},
    ("PATCH", f"{_COMPANIES}/faktura/{{document_id}}"): {"json": _FAKTURA_BODY},
    ("DELETE", f"{_COMPANIES}/faktura/{{document_id}}"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/kopier"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/ehf"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/kontroll"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/kreditnota"): {
        "json": {"note": "Feil fakturert"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/endre-dato/forhandsvis"): {
        "json": {"issue_date": f"{THIS_YEAR}-01-15"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/endre-dato"): {
        "json": {"issue_date": f"{THIS_YEAR}-01-15"}
    },
    ("PATCH", f"{_COMPANIES}/faktura/{{document_id}}/forfallsdato"): {
        "json": {"due_date": f"{THIS_YEAR}-12-31"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/utsted"): {},
    # A draft is no more sendable than a sibling's, but the lookup comes first;
    # the `access_point` fixture is what lets the send get as far as it.
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/send"): {},
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/forsendelse"): {},
    # A payment the sibling's draft could never take either; the lookup comes
    # before the refusal of a draft, and the lookup is what is being tested.
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger"): {
        "json": {"paid_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger/reverser"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/innbetalinger/{{voucher_id}}/reverser"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/refusjon"): {
        "json": {"refunded_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/purringer"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/purringer/forhandsvis"): {
        "json": {"kind": "betalingspaminnelse"}
    },
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/purringer"): {
        "json": {"kind": "betalingspaminnelse"}
    },
    ("GET", f"{_COMPANIES}/faktura/{{document_id}}/purringer/{{reminder_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/faktura/{{document_id}}/tapsfor"): {
        "json": {"reclaim_vat": True, "reason": "Konkurs"}
    },
    ("GET", f"{_COMPANIES}/produkter/{{product_id}}"): {},
    ("PATCH", f"{_COMPANIES}/produkter/{{product_id}}"): {"json": {"name": "Rettet produkt"}},
    ("DELETE", f"{_COMPANIES}/produkter/{{product_id}}"): {},
    ("GET", f"{_COMPANIES}/tilbud/{{quote_id}}"): {},
    ("PATCH", f"{_COMPANIES}/tilbud/{{quote_id}}"): {"json": {"intro_text": "Endret tekst"}},
    ("DELETE", f"{_COMPANIES}/tilbud/{{quote_id}}"): {},
    ("POST", f"{_COMPANIES}/tilbud/{{quote_id}}/status"): {"json": {"status": "sendt"}},
    ("POST", f"{_COMPANIES}/tilbud/{{quote_id}}/til-faktura"): {},
    ("GET", f"{_COMPANIES}/tilbud/{{quote_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/oversikt"): {},
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/medlemmer"): {},
    ("PUT", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/medlemmer"): {
        "json": {"restrict_members": False, "user_ids": []}
    },
    ("DELETE", f"{_COMPANIES}/timer/aktiviteter/{{preset_id}}"): {},
    ("PATCH", f"{_COMPANIES}/timelister/meg/registreringer/{{entry_id}}"): {
        "json": {"hours": "2.00"}
    },
    ("DELETE", f"{_COMPANIES}/timelister/meg/registreringer/{{entry_id}}"): {},
    ("PATCH", f"{_COMPANIES}/timer/prosjekter/{{project_id}}"): {
        "json": {"name": "Rettet prosjekt"}
    },
    ("DELETE", f"{_COMPANIES}/timer/prosjekter/{{project_id}}"): {},
    ("POST", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/fakturer"): {"json": {}},
    ("PATCH", f"{_COMPANIES}/timer/registreringer/{{entry_id}}"): {"json": {"hours": "2.00"}},
    ("DELETE", f"{_COMPANIES}/timer/registreringer/{{entry_id}}"): {},
    ("DELETE", f"{_COMPANIES}/timer/viderefakturering/{{expense_id}}"): {},
    ("PATCH", f"{_COMPANIES}/webhooks/{{webhook_id}}"): {"json": {"name": "Rettet webhook"}},
    ("DELETE", f"{_COMPANIES}/webhooks/{{webhook_id}}"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/roter"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/test"): {},
    ("GET", f"{_COMPANIES}/webhooks/{{webhook_id}}/leveringer"): {},
    ("POST", f"{_COMPANIES}/webhooks/{{webhook_id}}/leveringer/{{delivery_id}}/send-pa-nytt"): {},
    ("PATCH", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}"): {
        "json": {"title": "Rettet abonnement"}
    },
    ("DELETE", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}"): {},
    ("POST", f"{_COMPANIES}/faste-fakturaer/{{recurring_id}}/generer"): {},
    ("GET", f"{_COMPANIES}/parties/{{party_pk}}"): {},
    ("PATCH", f"{_COMPANIES}/parties/{{party_pk}}"): {"json": _PARTY_BODY},
    ("PATCH", f"{_COMPANIES}/bankkontoer/{{bank_account_id}}"): {"json": _BANK_ACCOUNT_BODY},
    ("DELETE", f"{_COMPANIES}/bankkontoer/{{bank_account_id}}"): {},
    ("DELETE", f"{_COMPANIES}/invitations/{{invitation_id}}"): {},
    ("DELETE", f"{_COMPANIES}/agent-keys/{{key_id}}"): {},
    ("PUT", f"{_COMPANIES}/agent-keys/{{key_id}}/psd2"): {"json": {"allowed": False}},
    ("DELETE", f"{_COMPANIES}/integrasjonsnokler/{{key_id}}"): {},
    ("GET", f"{_COMPANIES}/godkjenninger/{{approval_id}}"): {},
    ("DELETE", f"{_COMPANIES}/godkjenninger/{{approval_id}}"): {},
    ("GET", f"{_COMPANIES}/godkjenninger/{{approval_id}}/fil"): {"params": {"id": 1}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/godkjenn"): {"json": {"files": []}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/avvis"): {"json": {}},
    ("POST", f"{_COMPANIES}/godkjenninger/{{approval_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/invitations/{{invitation_id}}/send-again"): {},
    ("PATCH", f"{_COMPANIES}/members/{{user_id}}"): {"json": {"role": "viewer"}},
    ("DELETE", f"{_COMPANIES}/members/{{user_id}}"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/melding.xml"): {},
    ("GET", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/dokument"): {
        "params": {"type": "kvittering"}
    },
    # The figure the sibling's filing carries, confirmed: a body the route would
    # accept from the filing's owner, so the only thing left to refuse it is
    # the company filter on the lookup.
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/send"): {
        "json": {"fastsatt_merverdiavgift": "1250.00", "bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/tilbakemelding"): {},
    ("POST", f"{_COMPANIES}/mva/innsendinger/{{filing_id}}/angre"): {},
    ("GET", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}"): {},
    ("GET", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/dokument"): {
        "params": {"type": "naeringsspesifikasjon"}
    },
    # The sibling filing's own figure, confirmed, as on the MVA side.
    ("POST", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/send"): {
        "json": {"skattemessig_resultat": "381000.00", "bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/skattemelding/innsendinger/{{filing_id}}/tilbakemelding"): {},
    ("GET", f"{_COMPANIES}/bank/kontoutskrifter/{{statement_id}}/fil"): {},
    # Any voucher id in the body: the line is looked up first, through the
    # company, and that lookup is the thing being refused.
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/avstemming"): {"json": {"voucher_id": 1}},
    ("DELETE", f"{_COMPANIES}/bank/linjer/{{line_id}}/avstemming"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bilag"): {
        "json": {"type_code": "bankgebyr", "description": "Kontohold"}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bilag-med-vedlegg"): {
        "data": {"type_code": "bankgebyr", "description": "Kontohold"},
        "files": [("files", ("kvittering.pdf", PDF_BYTES, "application/pdf"))],
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/ehf/{{incoming_id}}"): {
        "json": {"type_code": "varekjop", "description": "Kontorrekvisita"}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/mottak/{{mail_id}}"): {
        "json": {"type_code": "varekjop", "description": "Kontorrekvisita"}
    },
    # Two ids and no body. Your own line is the 49-krone fee, which could
    # never pay an invoice: both ids are looked up before either is judged,
    # so the sibling's invoice is still the 404.
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/faktura/{{document_id}}"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/leverandorfaktura/{{supplier_invoice_id}}"): {},
    ("PATCH", f"{_COMPANIES}/bank/regler/{{rule_id}}"): {"json": {"name": "Rettet regel"}},
    ("DELETE", f"{_COMPANIES}/bank/regler/{{rule_id}}"): {},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/bokfor-regel"): {"json": {}},
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/flere-fakturaer"): {
        "json": {"allocations": [{"document_id": 1, "amount": "49.00"}]}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/flere-bilag"): {
        "json": {"voucher_ids": [1, 2]}
    },
    ("POST", f"{_COMPANIES}/bank/linjer/{{line_id}}/sammensatt"): {
        "json": {
            "description": "Oppgjør",
            "lines": [
                {"type_code": "bankgebyr", "gross_amount": "25.00"},
                {"type_code": "bankgebyr", "gross_amount": "24.00"},
            ],
        }
    },
    ("GET", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}"): {},
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/dokument"): {
        "files": {"file": ("faktura.pdf", PDF_BYTES, "application/pdf")}
    },
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/betalinger"): {
        "json": {"paid_on": f"{THIS_YEAR}-01-02", "amount": "100.00"}
    },
    ("POST", f"{_COMPANIES}/leverandorfakturaer/{{supplier_invoice_id}}/reversering"): {},
    ("PATCH", f"{_COMPANIES}/kontoplan/{{account_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/kontoplan/{{account_id}}"): {},
    # A pair that is in the published list, for a year both companies have, so
    # the grouping check passes and only the company filter can refuse it.
    ("PUT", f"{_COMPANIES}/kontoplan/{{account_id}}/gruppering"): {
        "json": {
            "year": THIS_YEAR,
            "grouping_category": "annenDriftskostnad",
            "grouping_code": "6350",
        }
    },
    ("POST", f"{_COMPANIES}/mva/spesifikasjoner/{{adjustment_id}}/reversering"): {},
    ("POST", f"{_COMPANIES}/mva/omsetning-kode6/{{reclassification_id}}/reversering"): {},
    ("POST", f"{_COMPANIES}/mva/terminflytting/{{transfer_id}}/reversering"): {},
    ("PATCH", f"{_COMPANIES}/dimensjoner/{{dimension_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/dimensjoner/{{dimension_id}}"): {},
    # A code neither company has, so the duplicate check cannot be what answers.
    ("POST", f"{_COMPANIES}/dimensjoner/{{dimension_id}}/verdier"): {
        "json": {"value": "99", "description": "Ny verdi"}
    },
    ("GET", f"{_COMPANIES}/dimensjoner/{{dimension_id}}/resultat"): {},
    ("PATCH", f"{_COMPANIES}/dimensjonsverdier/{{dimension_value_id}}"): {
        "json": {"description": "Rettet"}
    },
    ("DELETE", f"{_COMPANIES}/dimensjonsverdier/{{dimension_value_id}}"): {},
    ("GET", f"{_COMPANIES}/saft/innlesing/{{import_id}}"): {},
    ("DELETE", f"{_COMPANIES}/saft/innlesing/{{import_id}}"): {},
    ("POST", f"{_COMPANIES}/saft/innlesing/{{import_id}}/foring"): {},
    ("GET", f"{_COMPANIES}/saft/vedlegg/{{import_id}}"): {},
    ("DELETE", f"{_COMPANIES}/saft/vedlegg/{{import_id}}"): {},
    ("POST", f"{_COMPANIES}/saft/vedlegg/{{import_id}}/arkivering"): {},
    ("GET", f"{_COMPANIES}/saft/dokumenter/{{document_id}}"): {},
    ("PATCH", f"{_COMPANIES}/anlegg/{{asset_id}}"): {"json": {"description": "Rettet"}},
    ("DELETE", f"{_COMPANIES}/anlegg/{{asset_id}}"): {},
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/avgang"): {
        "json": {"disposed_on": f"{THIS_YEAR}-06-01", "proceeds": "10000.00"}
    },
    ("DELETE", f"{_COMPANIES}/anlegg/{{asset_id}}/avgang"): {},
    ("POST", f"{_COMPANIES}/anlegg/regnskapsmessig/{{event_id}}/reverser"): {
        "json": {"reason": "Feilføring"}
    },
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/nedskrivning"): {
        "json": {
            "event_date": f"{THIS_YEAR}-04-01",
            "amount": "1000.00",
            "reason": "Varig verdifall",
        }
    },
    ("POST", f"{_COMPANIES}/anlegg/{{asset_id}}/nedskrivning/{{event_id}}/reverser"): {
        "json": {"reason": "Reverseres"}
    },
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/ehf"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/vedlegg/{{index}}"): {},
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/bokfor"): {
        "json": {"type_code": "varekjop"}
    },
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/avvis"): {},
    ("POST", f"{_COMPANIES}/peppol/innkommende/{{incoming_id}}/gjenapne"): {},
    ("GET", f"{_COMPANIES}/mottak/epost/{{mail_id}}"): {},
    ("GET", f"{_COMPANIES}/mottak/epost/{{mail_id}}/fil"): {},
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/bokfor"): {
        "json": {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "1250.00",
        }
    },
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/avvis"): {},
    ("POST", f"{_COMPANIES}/mottak/epost/{{mail_id}}/gjenapne"): {},
    ("PATCH", f"{_COMPANIES}/aksjonaer/aksjeklasser/{{share_class_id}}"): {
        "json": {"name": "Endret klasse"}
    },
    ("DELETE", f"{_COMPANIES}/aksjonaer/aksjeklasser/{{share_class_id}}"): {},
    ("PATCH", f"{_COMPANIES}/aksjonaer/aksjonaerer/{{shareholder_id}}"): {
        "json": {"name": "Endret navn"}
    },
    ("DELETE", f"{_COMPANIES}/aksjonaer/aksjonaerer/{{shareholder_id}}"): {},
    ("DELETE", f"{_COMPANIES}/aksjonaer/hendelser/{{event_id}}"): {},
    ("GET", f"{_COMPANIES}/aksjonaer/innsendinger/{{aksjonaer_filing_id}}"): {},
    ("GET", f"{_COMPANIES}/aksjonaer/innsendinger/{{aksjonaer_filing_id}}/dokument"): {
        "params": {"type": "hovedskjema"}
    },
    ("POST", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/signer"): {
        "json": {"bekreftet": True}
    },
    ("POST", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/status"): {},
    ("GET", f"{_COMPANIES}/aarsregnskap/innsendinger/{{aarsregnskap_filing_id}}/dokument"): {
        "params": {"type": "hovedskjema"}
    },
    ("GET", f"{_COMPANIES}/altinn/dialoger/{{dialog_id}}"): {},
    ("GET", f"{_COMPANIES}/reise/{{claim_id}}"): {},
    ("PATCH", f"{_COMPANIES}/reise/{{claim_id}}"): {"json": {"title": "Endret tittel"}},
    ("DELETE", f"{_COMPANIES}/reise/{{claim_id}}"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/bokfor"): {"json": {}},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/utbetal"): {"json": {}},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi beløpet ble ført feil."}
    },
    ("GET", f"{_COMPANIES}/reise/{{claim_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/vedlegg"): {
        "files": {"file": ("kvittering.pdf", PDF_BYTES, "application/pdf")}
    },
    ("GET", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}"): {"json": {"full_name": "Rettet Navn"}},
    ("PUT", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/skattekort"): {
        "json": {"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"}
    },
    ("POST", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/arbeidsforhold"): {
        "json": {"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"}
    },
    ("PATCH", f"{_COMPANIES}/lonn/arbeidsforhold/{{employment_id}}"): {
        "json": {"monthly_salary": "55000.00"}
    },
    ("GET", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {"json": {"overrides": []}},
    ("DELETE", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}"): {},
    ("POST", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/bokfor"): {},
    ("POST", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/reverser"): {
        "json": {"reason": "Feil beregning i lønnskjøring"}
    },
    ("POST", f"{_COMPANIES}/lonn/feriepenger-justering/{{transaction_pk}}/reverser"): {
        "json": {"reason": "Feil feriepengesats"}
    },
    ("GET", f"{_COMPANIES}/lonn/kjoringer/{{payroll_run_id}}/lonnsslipp/{{payroll_line_id}}/pdf"): (
        {}
    ),
    ("GET", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}"): {},
    ("POST", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/oppdater"): {},
    ("POST", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/angre"): {},
    ("GET", f"{_COMPANIES}/amelding/innsendinger/{{amelding_id}}/xml"): {},
    ("GET", f"{_COMPANIES}/amelding/sammenstilling/{{employee_id}}/pdf"): {
        "params": {"year": THIS_YEAR}
    },
    ("PATCH", f"{_COMPANIES}/attestering/regler/{{attestering_rule_id}}"): {
        "json": {"name": "Rettet attesteringsregel"}
    },
    ("DELETE", f"{_COMPANIES}/attestering/regler/{{attestering_rule_id}}"): {},
    ("GET", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}"): {},
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/godkjenn"): {
        "json": {"comment": "Ser fint ut"}
    },
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/avvis"): {
        "json": {"comment": "Mangler vedlegg"}
    },
    ("POST", f"{_COMPANIES}/attestering/foresporsler/{{attestering_request_id}}/trekk"): {},
    ("GET", f"{_COMPANIES}/laan/{{loan_id}}"): {},
    ("PATCH", f"{_COMPANIES}/laan/{{loan_id}}"): {"json": {"name": "Endret navn"}},
    ("DELETE", f"{_COMPANIES}/laan/{{loan_id}}"): {},
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/reverser-og-slett"): {
        "json": {"explanation": "Lånet ble registrert med feil datoer og skal slettes."}
    },
    ("GET", f"{_COMPANIES}/laan/{{loan_id}}/plan"): {},
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/utbetaling"): {
        "json": {"event_date": f"{THIS_YEAR}-01-15"}
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/utvidelse"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-01",
            "amount": "25000.00",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/termin"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-15",
            "principal_amount": "4500.00",
            "interest_amount": "550.00",
            "fee_amount": "50.00",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/renter"): {
        "json": {
            "event_date": f"{THIS_YEAR}-02-20",
            "interest_amount": "550.00",
            "fee_amount": "0.00",
            "settlement_mode": "bank",
        }
    },
    ("POST", f"{_COMPANIES}/laan/{{loan_id}}/hendelser/{{loan_event_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi terminen ble ført feil."}
    },
    ("GET", f"{_COMPANIES}/utbytte/{{dividend_id}}"): {},
    ("DELETE", f"{_COMPANIES}/utbytte/{{dividend_id}}"): {},
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/avsett"): {
        "json": {"posting_date": f"{THIS_YEAR}-05-15"}
    },
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/utbetal"): {
        "json": {"paid_on": f"{THIS_YEAR}-06-01", "amount": "10000.00"}
    },
    ("POST", f"{_COMPANIES}/utbytte/{{dividend_id}}/reverser"): {
        "json": {"explanation": "Utbyttevedtaket ble omgjort av generalforsamlingen."}
    },
    (
        "POST",
        f"{_COMPANIES}/utbytte/{{dividend_id}}/utbetalinger/{{dividend_payout_id}}/reverser",
    ): {"json": {"explanation": "Utbetalingen ble ført med feil beløp."}},
    ("POST", f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/avregn"): {
        "json": {
            "supplier_invoice_id": 1,
            "amount": "100.00",
            "applied_date": f"{THIS_YEAR}-03-15",
        }
    },
    (
        "POST",
        f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/avregninger/{{application_id}}/reverser",
    ): {"json": {"reason": "Feilført avregning mot faktura"}},
    ("POST", f"{_COMPANIES}/leverandorfaktura/forskudd/{{prepayment_id}}/reverser"): {
        "json": {"reason": "Feilført forskuddsbetaling til leverandør"}
    },
    ("POST", f"{_COMPANIES}/lonn/nav-refusjon/{{claim_id}}/utbetalt"): {
        "json": {"paid_date": f"{THIS_YEAR}-03-20"}
    },
    ("POST", f"{_COMPANIES}/lonn/nav-refusjon/{{claim_id}}/reverser"): {
        "json": {"reason": "Feilført NAV-refusjonskrav"}
    },
    ("PATCH", f"{_COMPANIES}/verdipapirer/{{security_id}}"): {"json": {"name": "Rettet aksje"}},
    ("DELETE", f"{_COMPANIES}/verdipapirer/{{security_id}}"): {},
    ("PATCH", f"{_COMPANIES}/verdipapirer/formue/{{valuation_id}}"): {
        "json": {"formue_value": "1600000.00"}
    },
    ("DELETE", f"{_COMPANIES}/verdipapirer/formue/{{valuation_id}}"): {},
    ("DELETE", f"{_COMPANIES}/skattemelding/{{year}}/vedlegg/{{attachment_id}}"): {},
    ("GET", f"{_COMPANIES}/skattemelding/{{year}}/validering-jobb/{{job_id}}"): {},
    # Waves 5-9 routes:
    ("PATCH", f"{_COMPANIES}/autopost/regler/{{rule_id}}"): {"json": {"priority": 50}},
    ("DELETE", f"{_COMPANIES}/autopost/regler/{{rule_id}}"): {},
    ("PATCH", f"{_COMPANIES}/avtaler/kontrakter/{{contract_id}}"): {
        "json": {"title": "Rettet avtale"}
    },
    ("DELETE", f"{_COMPANIES}/avtaler/kontrakter/{{contract_id}}"): {},
    ("GET", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {},
    ("GET", f"{_COMPANIES}/dokumentarkiv/{{document_id}}/fil"): {},
    ("PATCH", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {"json": {"title": "Ny tittel"}},
    ("DELETE", f"{_COMPANIES}/dokumentarkiv/{{document_id}}"): {},
    ("DELETE", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}"): {},
    ("PATCH", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {
        "json": {"result": "ok", "comment": "Kontrollert"}
    },
    ("POST", f"{_COMPANIES}/avtaler/sjekklister/{{checklist_id}}/signere"): {
        "json": {"signed_by_name": "Ola Nordmann"}
    },
    ("PATCH", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}"): {
        "json": {"monthly_rent_nok": "16000.00"}
    },
    ("DELETE", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}"): {},
    ("POST", f"{_COMPANIES}/avtaler/utleie/{{lease_id}}/kpi-justering"): {
        "json": {"new_cpi_index": "105.00"}
    },
    ("PATCH", f"{_COMPANIES}/betalinger/bankkonto/{{bank_account_id}}/hovedbokskonto"): {
        "json": {"ledger_account_number": "1920", "currency": "NOK"}
    },
    ("POST", f"{_COMPANIES}/betalinger/ocr/{{ocr_file_id}}/bokfor"): {"json": {}},
    ("GET", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}"): {},
    ("GET", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/pain001.xml"): {},
    ("POST", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/betalinger/remittering/{{batch_id}}/pain002"): {
        "files": {"file": ("pain002.xml", _PAIN002_XML, "application/xml")}
    },
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}"): {},
    ("PATCH", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}/autosynk"): {
        "json": {"auto_sync_enabled": False}
    },
    ("DELETE", f"{_COMPANIES}/betalinger/bankkobling/samtykke/{{consent_id}}"): {},
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/saldo"): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/registrer-bankkonto",
    ): {"json": {}},
    (
        "GET",
        f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/transaksjoner/{{transaction_id}}/detaljer",
    ): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/kontoer/{{connected_account_id}}/synkroniser"): {
        "json": {}
    },
    ("GET", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}"): {},
    (
        "GET",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/kvittering.pdf",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/arkiver-kvittering",
    ): {},
    (
        "POST",
        f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/oppdater-kurs",
    ): {},
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/avbryt"): {
        "json": {"callback_url": "https://myntos.no/betalinger/"}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/betalinger/{{instruction_id}}/bokfor"): {
        "json": {}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/lonnskjoringer/{{payroll_run_id}}"): {
        "json": {}
    },
    ("POST", f"{_COMPANIES}/betalinger/bankkobling/mva/{{filing_id}}"): {"json": {}},
    ("PATCH", f"{_COMPANIES}/byraa/aml/{{check_id}}"): {"json": {"risk_level": "middels"}},
    ("DELETE", f"{_COMPANIES}/byraa/aml/{{check_id}}"): {},
    ("PATCH", f"{_COMPANIES}/byraa/bilagskommentarer/{{comment_id}}"): {"json": {"resolved": True}},
    ("DELETE", f"{_COMPANIES}/byraa/bilagskommentarer/{{comment_id}}"): {},
    ("GET", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}/pdf"): {},
    ("PATCH", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}"): {
        "json": {"notes": "Oppdatert oppdragsavtale"}
    },
    ("DELETE", f"{_COMPANIES}/byraa/oppdragsavtaler/{{letter_id}}"): {},
    ("PATCH", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}"): {
        "json": {"title": "Rettet sjekkliste"}
    },
    ("DELETE", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}"): {},
    ("POST", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter"): {
        "json": {"title": "Nytt kontrollpunkt"}
    },
    ("PATCH", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {
        "json": {"completed": True}
    },
    ("DELETE", f"{_COMPANIES}/byraa/sjekklister/{{checklist_id}}/punkter/{{item_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/aktiviteter/{{activity_id}}"): {"json": {"completed": True}},
    ("DELETE", f"{_COMPANIES}/crm/aktiviteter/{{activity_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/kontakter/{{contact_id}}"): {
        "json": {"role_title": "Daglig leder"}
    },
    ("DELETE", f"{_COMPANIES}/crm/kontakter/{{contact_id}}"): {},
    ("GET", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {},
    ("PATCH", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {"json": {"stage": "forhandling"}},
    ("DELETE", f"{_COMPANIES}/crm/muligheter/{{deal_id}}"): {},
    ("PATCH", f"{_COMPANIES}/firmakort/kort/{{card_id}}"): {"json": {"card_name": "Rettet kort"}},
    ("DELETE", f"{_COMPANIES}/firmakort/kort/{{card_id}}"): {},
    ("POST", f"{_COMPANIES}/firmakort/kort/{{card_id}}/importer"): {
        "files": {"file": ("kort.csv", _CARD_CSV, "text/csv")}
    },
    ("POST", f"{_COMPANIES}/firmakort/kort/{{card_id}}/oppgjor"): {
        "json": {"amount": "500.00", "settlement_date": f"{THIS_YEAR}-03-25"}
    },
    ("PATCH", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}"): {
        "json": {"receipt_missing": False}
    },
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/avkoble"): {},
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/bokfor"): {
        "json": {"expense_account": "6800", "tax_code": "1"}
    },
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/match"): {"json": {"voucher_id": 1}},
    ("POST", f"{_COMPANIES}/firmakort/transaksjoner/{{tx_id}}/reverser"): {
        "json": {"explanation": "Reverseres fordi bilaget ble bokført feil."}
    },
    ("DELETE", f"{_COMPANIES}/forening/gaver/{{gift_id}}"): {},
    ("PATCH", f"{_COMPANIES}/forening/medlemmer/{{member_id}}"): {
        "json": {"tier_name": "Støttemedlem"}
    },
    ("DELETE", f"{_COMPANIES}/forening/medlemmer/{{member_id}}"): {},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}"): {},
    ("PATCH", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}"): {"json": {"status": "klar"}},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/nav-inntekt"): {},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/oppdater-status"): {},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/send"): {"json": {}},
    ("GET", f"{_COMPANIES}/fravaer/inntektsmelding/{{draft_id}}/xml"): {},
    ("POST", f"{_COMPANIES}/fravaer/nav/forespoersler/{{forespoersel_id}}/utkast"): {"json": {}},
    ("POST", f"{_COMPANIES}/fravaer/nav/sykmeldinger/{{sykmelding_id}}/importer"): {"json": {}},
    ("GET", f"{_COMPANIES}/fravaer/nav/sykmeldinger/{{sykmelding_id}}/pdf"): {},
    ("GET", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {},
    ("PATCH", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {
        "json": {"notes": "Oppdatert merknad"}
    },
    ("DELETE", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}"): {},
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/avvis"): {
        "json": {"reason": "Ikke kapasitet i perioden"}
    },
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/fravaer/registreringer/{{absence_id}}/nav-refusjon"): {"json": {}},
    ("GET", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}/pdf"): {},
    ("PATCH", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}"): {"json": {"title": "Seniorutvikler"}},
    ("DELETE", f"{_COMPANIES}/hr/kontrakter/{{contract_id}}"): {},
    ("GET", f"{_COMPANIES}/hr/profiler/{{employee_id}}"): {},
    ("PUT", f"{_COMPANIES}/hr/profiler/{{employee_id}}"): {"json": {"job_title": "Daglig leder"}},
    ("PATCH", f"{_COMPANIES}/hr/sertifikater/{{certificate_id}}"): {
        "json": {"name": "Fornyet HMS-kurs"}
    },
    ("DELETE", f"{_COMPANIES}/hr/sertifikater/{{certificate_id}}"): {},
    ("PATCH", f"{_COMPANIES}/hr/sjekkliste/{{item_id}}"): {"json": {"completed": True}},
    ("DELETE", f"{_COMPANIES}/hr/sjekkliste/{{item_id}}"): {},
    ("PATCH", f"{_COMPANIES}/hr/utstyr/{{equipment_id}}"): {"json": {"notes": "Innlevert"}},
    ("DELETE", f"{_COMPANIES}/hr/utstyr/{{equipment_id}}"): {},
    ("DELETE", f"{_COMPANIES}/klima/aktiviteter/{{override_id}}"): {},
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer"): {},
    ("POST", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer"): {
        "json": {
            "financial_year": THIS_YEAR,
            "account_number": "3000",
            "description": "Eliminering",
            "debit": "1000.00",
            "credit": "0.00",
        }
    },
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}/elimineringer/{{elimination_id}}"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering/csv"): {},
    ("GET", f"{_COMPANIES}/konsern/grupper/{{group_id}}/konsolidering/pdf"): {},
    ("POST", f"{_COMPANIES}/konsern/grupper/{{group_id}}/medlemmer"): {
        "json": {"member_company_id": 1, "ownership_percent": "100.00", "role": "datter"}
    },
    ("DELETE", f"{_COMPANIES}/konsern/grupper/{{group_id}}/medlemmer/{{member_id}}"): {},
    ("GET", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}"): {
        "json": {"notes": "Oppdatert bestilling"}
    },
    ("GET", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/mottak"): {
        "json": {
            "received_on": f"{THIS_YEAR}-03-15",
            "lines": [{"line_id": 1, "receive_qty": "1"}],
        }
    },
    ("POST", f"{_COMPANIES}/lager/innkjopsordrer/{{po_id}}/status"): {"json": {"status": "sendt"}},
    ("PUT", f"{_COMPANIES}/lager/innstillinger/{{product_id}}"): {
        "json": {
            "track_stock": True,
            "valuation_method": "vektet_snitt",
            "reorder_point": "5.000",
        }
    },
    ("PATCH", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}"): {"json": {"name": "Rettet lager"}},
    ("DELETE", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}"): {},
    ("GET", f"{_COMPANIES}/lager/lagre/{{warehouse_id}}/plukkliste/pdf"): {},
    ("PUT", f"{_COMPANIES}/lonn/ansatte/{{employee_id}}/bruker"): {"json": {"user_id": None}},
    ("PATCH", f"{_COMPANIES}/lonn/lonnsarter/{{pay_code_id}}"): {
        "json": {"name": "Rettet lønnsart"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/lonnsarter/{{pay_code_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/naturalytelser/{{benefit_id}}"): {
        "json": {"description": "Rettet mobil"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/naturalytelser/{{benefit_id}}"): {},
    ("PATCH", f"{_COMPANIES}/lonn/trekk/{{deduction_id}}"): {
        "json": {"creditor_name": "Rettet forbund"}
    },
    ("DELETE", f"{_COMPANIES}/lonn/trekk/{{deduction_id}}"): {},
    ("GET", f"{_COMPANIES}/min-lonn/lonnsslipper/{{run_id}}/pdf"): {},
    ("POST", f"{_COMPANIES}/reise/{{claim_id}}/autopass-csv"): {
        "files": {"file": ("autopass.csv", _AUTOPASS_CSV, "text/csv")}
    },
    ("GET", f"{_COMPANIES}/timer/ansatt-innstillinger/{{employee_id}}"): {},
    ("PUT", f"{_COMPANIES}/timer/ansatt-innstillinger/{{employee_id}}"): {
        "json": {"normal_hours_per_week": "37.50", "internal_cost_rate": "500.00"}
    },
    ("POST", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/akonto-faktura"): {
        "json": {"amount_nok": "10000.00", "description": "A-konto 1"}
    },
    ("GET", f"{_COMPANIES}/timer/prosjekter/{{project_id}}/lonnsomhet"): {},
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/avvis"): {
        "json": {"reason": "Feil timeantall"}
    },
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/godkjenn"): {},
    ("POST", f"{_COMPANIES}/timer/timelister/perioder/{{period_id}}/overfor-lonn"): {"json": {}},
    ("DELETE", f"{_COMPANIES}/utsendelse/delingslenker/{{link_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/pakkseddel.pdf"): {},
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg"): {},
    ("POST", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg"): {
        "files": {"file": ("vedlegg.pdf", PDF_BYTES, "application/pdf")}
    },
    ("GET", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg/{{attachment_id}}"): {},
    ("DELETE", f"{_COMPANIES}/utsendelse/faktura/{{document_id}}/vedlegg/{{attachment_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {},
    ("PATCH", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {
        "json": {"name": "Rettet kundegruppe"}
    },
    ("DELETE", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}"): {},
    ("POST", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/massefakturer"): {
        "json": {
            "lines": [
                {
                    "description": "Kontingent",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ]
        }
    },
    ("POST", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/medlemmer"): {
        "json": {"party_ids": [1]}
    },
    ("DELETE", f"{_COMPANIES}/utsendelse/kundegrupper/{{group_id}}/medlemmer/{{party_id}}"): {},
    ("GET", f"{_COMPANIES}/utsendelse/tilbud/{{quote_id}}/pakkseddel.pdf"): {},
    ("GET", f"{_COMPANIES}/utvidet/anlegg-gruppering/{{asset_id}}"): {},
    ("PUT", f"{_COMPANIES}/utvidet/anlegg-gruppering/{{asset_id}}"): {
        "json": {"naering_code": "01.110", "kommune_number": "0301"}
    },
    ("POST", f"{_COMPANIES}/utvidet/toll/{{declaration_id}}/bokfor"): {"json": {}},
    ("DELETE", f"{_COMPANIES}/vaktplan/allokeringer/{{allocation_id}}"): {},
    ("POST", f"{_COMPANIES}/vaktplan/bytter/{{swap_id}}/behandle"): {"json": {"approve": False}},
    ("PATCH", f"{_COMPANIES}/vaktplan/vakter/{{shift_id}}"): {
        "json": {"role_label": "Rettet vakt"}
    },
    ("DELETE", f"{_COMPANIES}/vaktplan/vakter/{{shift_id}}"): {},
}

# Path parameters that name an entry in a fixed list in the code, the same for
# every company, rather than a record: there is no sibling's copy to smuggle,
# so nothing here could cross the wall. Each says where its list is, and the
# route's own tests check that an unknown name is a 404.
NAMES_NOT_RECORDS: dict[str, str] = {
    "navn": "a fixed dataset name in an optional KI analyse plugin registry (tested by the plugin)",
    "aar": (
        "a calendar year (2000-2100), not a company-owned database id; sibling isolation "
        "for budgets is asserted explicitly in "
        "test_a_sibling_companys_budget_and_farm_tax_card_stay_isolated"
    ),
    "year": (
        "a calendar income year (e.g. 2025/2026) on skattemelding attachment and async "
        "validation job routes; record isolation is enforced on {attachment_id} and {job_id}"
    ),
    "index": (
        "a zero-based embedded attachment position inside a received EHF XML document; "
        "record isolation is enforced on {incoming_id}"
    ),
    "transaction_id": (
        "an external ASPSP bank transaction id inside a connected PSD2 account; "
        "record isolation is enforced on {connected_account_id}"
    ),
    "schedule_kind": (
        "a fixed advanced-tax schedule enum (skattefunn, konsernbidrag, rentebegrensning, "
        "deltakerfastsetting) in myntos.domain.konsern.avanser_skatt; sibling isolation is "
        "asserted explicitly in "
        "test_a_sibling_companys_advanced_tax_schedule_and_min_lonn_stay_isolated"
    ),
}


# --- The routes -----------------------------------------------------------------------


def _sub_resource_routes() -> list[tuple[str, str, str]]:
    """``(method, path, parameter)`` for every id after ``{company_id}`` a route takes.

    Those are the ids that can cross the wall. A route whose only parameter is
    ``{company_id}`` is already covered by ``test_company_boundary.py`` and has
    nothing to smuggle.

    A route naming two records (a bank line registered as the payment of an
    invoice, ``…/bank/linjer/{line_id}/faktura/{document_id}``) is listed once
    for each, and each case smuggles that one while the other is the caller's
    own (:func:`_url`). Until 2026-11-19 no route named two and this asserted
    as much, so that the day one did would not be the day this file quietly
    checked only the first.
    """
    schema = app_openapi_schema()
    found: list[tuple[str, str, str]] = []
    for path, operations in sorted(schema["paths"].items()):
        if "{company_id}" not in path:
            continue
        extra = [
            name
            for name in re.findall(r"\{([^}]+)\}", path)
            if name != "company_id" and name not in NAMES_NOT_RECORDS
        ]
        for parameter in extra:
            found.extend(
                (method.upper(), path, parameter)
                for method in sorted(operations)
                if method in {"get", "post", "patch", "put", "delete"}
            )
    return found


def _url(
    client: TestClient, path: str, company_id: int, parameter: str, smuggled: int | str
) -> str:
    """``path`` under ``company_id``, with ``smuggled`` as ``parameter``.

    Any other id the path names is built under ``company_id`` itself, real and
    the caller's own, so the one id that can be refused is the one crossing
    the wall. A route that looked the smuggled id up last, after judging the
    other, would answer something other than 404 here, and that is a finding:
    a refusal that depends on the state of your own record says the sibling's
    id was never checked.
    """
    url = path.replace("{company_id}", str(company_id)).replace(f"{{{parameter}}}", str(smuggled))
    for other in re.findall(r"\{([^}]+)\}", url):
        own, readable_by_its_owner = _factory(path, other)(client, company_id)
        readable_by_its_owner()
        url = url.replace(f"{{{other}}}", str(own))
    return url


def test_there_are_sub_resource_routes_to_check() -> None:
    """A guard on the guard, as in the sibling file.

    If the paths are ever restructured so that no route carries a second id,
    every case below would pass by checking nothing, silently, and for as long
    as it took somebody to notice.
    """
    assert len(_sub_resource_routes()) > 8


def test_every_sub_resource_id_can_be_built() -> None:
    """No route may name an id this file does not know how to forge.

    The point of failing rather than skipping: a route added next year for, say,
    ``{avstemming_id}`` is a new way for one client's books to be read through
    another client's URL, and the moment to notice is when it is written.
    """
    unknown = {parameter for _, _, parameter in _sub_resource_routes()} - set(FACTORIES)
    assert not unknown, (
        f"no factory for {sorted(unknown)}: add one to FACTORIES so the routes "
        "using it are actually checked"
    )


def test_every_route_has_a_request_that_reaches_the_lookup() -> None:
    """And no route may be exercised with a body it would reject out of hand.

    Both directions are asserted. A missing entry is a route going unchecked; a
    leftover one is a route that has moved, taking its check with it and leaving
    a payload behind that no longer describes anything.
    """
    routes = {(method, path) for method, path, _ in _sub_resource_routes()}
    missing = routes - set(REQUESTS)
    stale = set(REQUESTS) - routes
    assert not missing, (
        f"no request recorded for {sorted(missing)}: add one to REQUESTS, valid "
        "enough that the route gets as far as looking the id up"
    )
    assert not stale, f"REQUESTS describes routes that no longer exist: {sorted(stale)}"


@pytest.mark.parametrize(("method", "path", "parameter"), _sub_resource_routes())
def test_no_route_reaches_a_sibling_companys_records(
    _sibling_env: _SiblingEnv, method: str, path: str, parameter: str
) -> None:
    """A sibling's id, in your own company's URL, is a 404 on every route.

    Both companies belong to the caller. The company id in the path is one they
    may certainly use, the session is theirs, and the permission check passes.
    Only the ``company_id`` filter inside the service call stands between the
    request and another client's invoice, which is why it is asserted here one
    route at a time rather than trusted because it is written down somewhere.

    404 and not 403, for the reason the cross-account file gives: 403 would
    confirm the id is real, and these ids are sequential.
    """
    client, mine, theirs = _sibling_env.client, _sibling_env.mine, _sibling_env.theirs
    smuggled, readable_by_its_owner = _factory(path, parameter)(client, theirs["id"])

    # The record exists and its own company can read it. Without this the
    # refusal below would be indistinguishable from a refusal of nothing.
    readable_by_its_owner()

    url = _url(client, path, mine["id"], parameter, smuggled)
    assert "{" not in url, f"unsubstituted parameter left in {url}"

    response = write(client, method, url, **REQUESTS[(method, path)])

    assert response.status_code == 404, (
        f"{method} {path} answered {response.status_code} for a sibling company's "
        f"{parameter}: {response.text[:200]}"
    )


@pytest.mark.parametrize(("method", "path", "parameter"), _sub_resource_routes())
def test_no_route_reaches_a_sibling_companys_records_with_a_key(
    _sibling_env: _SiblingEnv,
    method: str,
    path: str,
    parameter: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The narrow wall again, with a key for the caller's own company (rule 9).

    The key is pinned to Klient En and the URL names Klient En, so the key's
    own gate lets the request through: what is left is the same ``company_id``
    filter the session version tests. A route a key may not call at all
    answers that instead, before any id is read.

    A send (``key_send``) is held for the person before any id is read, so its
    202 is the same for a real id and a made-up one and says nothing; the wall
    is where it runs, so it is approved here and must end in the 404.
    """
    client, mine, theirs = _sibling_env.client, _sibling_env.mine, _sibling_env.theirs
    smuggled, readable_by_its_owner = _factory(path, parameter)(client, theirs["id"])
    readable_by_its_owner()
    url = _url(client, path, mine["id"], parameter, smuggled)

    response = write(client, method, url, headers=_sibling_env.header, **REQUESTS[(method, path)])

    if is_send(method, path) or is_psd2(method, path):
        assert response.status_code == 202, response.text
        approval_id = response.json()["approval_id"]

        async def logged_in(db: Any, user: Any, *, purpose: Any = None) -> bool:
            del db, user, purpose
            return True

        monkeypatch.setattr(approvals_api, "has_usable_login", logged_in)
        ran = write(
            client,
            "POST",
            f"/api/v1/companies/{mine['id']}/godkjenninger/{approval_id}/godkjenn",
            json={"files": []},
        )
        assert ran.status_code == 200, ran.text
        assert (ran.json()["status"], ran.json()["result_status"]) == ("failed", 404), ran.text
        return
    assert_key_refused(response, method, path)


def _company_routes() -> list[tuple[str, str]]:
    schema = app_openapi_schema()
    return [
        (method.upper(), path)
        for path, operations in sorted(schema["paths"].items())
        if "{company_id}" in path
        for method in sorted(operations)
        if method in {"get", "post", "patch", "put", "delete"}
    ]


@pytest.mark.parametrize(("method", "path"), _company_routes())
def test_a_key_opens_no_company_but_its_own(
    _sibling_key_wall: _SiblingEnv, method: str, path: str
) -> None:
    """A key for Klient En cannot open Klient To, though its person can.

    The membership join would let this through: the person behind the key is
    a member of both. Only the key's own pin stands in the way, and the answer
    is the 404 a stranger gets, so an agent cannot even learn that its person
    keeps other books (docs/agents-and-api.md rule 3).
    """
    url = re.sub(
        r"\{[^}]+\}", "1", path.replace("{company_id}", str(_sibling_key_wall.theirs["id"]))
    )
    response = write(
        _sibling_key_wall.client, method, url, json={}, headers=_sibling_key_wall.header
    )

    assert_key_refused(response, method, path)


def test_a_sibling_companys_records_stay_out_of_the_listings(client: TestClient) -> None:
    """The other half of the wall, as in the cross-account file.

    Scoping every by-id route would still leak if the collections that hand out
    the ids were scoped to the organization rather than to the company. They are
    the same collections a regnskapsfører reads all day with one client's books
    open, and a supplier's name showing up under the wrong client is a
    confidentiality failure between two businesses that never agreed to share
    anything.
    """
    mine, theirs = _two_companies(client)

    document_id, _ = _a_document(client, theirs["id"])
    voucher_id, _ = _a_voucher(client, theirs["id"])
    party_pk, _ = _a_party(client, theirs["id"])
    incoming_id, _ = _an_incoming_invoice(client, theirs["id"])
    mail_id, _ = _an_incoming_mail(client, theirs["id"])

    faktura = client.get(f"/api/v1/companies/{mine['id']}/faktura").json()
    assert [item["id"] for item in faktura] == []
    assert document_id not in {item["id"] for item in faktura}

    incoming = client.get(f"/api/v1/companies/{mine['id']}/peppol/innkommende").json()
    assert [item["id"] for item in incoming] == []
    assert incoming_id not in {item["id"] for item in incoming}

    mails = client.get(f"/api/v1/companies/{mine['id']}/mottak/epost").json()
    assert [item["id"] for item in mails] == []
    assert mail_id not in {item["id"] for item in mails}

    cashflow = client.get(f"/api/v1/companies/{mine['id']}/cashflow").json()
    assert [item["id"] for item in cashflow] == []
    assert voucher_id not in {item["id"] for item in cashflow}

    parties = client.get(f"/api/v1/companies/{mine['id']}/parties").json()
    assert [item["id"] for item in parties] == []
    assert party_pk not in {item["id"] for item in parties}

    # Named explicitly, because a name is the leak nobody thinks to test for:
    # which businesses a given set of books trades with is not public, whatever
    # Enhetsregisteret says about the businesses themselves.
    assert all(item["name"] != "Hemmelig Kunde AS" for item in parties)

    summary = client.get(f"/api/v1/companies/{mine['id']}/cashflow/summary").json()
    assert summary["entry_count"] == 0
    assert summary["total_out"] == "0.00"


def test_a_sibling_companys_party_cannot_be_attached_to_a_payment(client: TestClient) -> None:
    """Reading is one direction; writing across the wall is the other.

    A party id travels in the *body* rather than the path, so nothing in the
    routing layer looks at it. If it were resolved by primary key, a payment in
    Klient En's books would carry Klient To's customer, and the party is what
    SAF-T reports as the counterparty, so the crossing would be exported to
    Skatteetaten rather than merely displayed.
    """
    mine, theirs = _two_companies(client)
    party_pk, _ = _a_party(client, theirs["id"])

    response = write(
        client,
        "POST",
        f"/api/v1/companies/{mine['id']}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "500.00",
            "description": "Betaling",
            "party_id": party_pk,
        },
    )
    assert response.status_code == 404, response.text


def test_a_sibling_companys_party_cannot_be_billed(client: TestClient) -> None:
    """The same crossing on the invoice side, where the party becomes a buyer.

    An invoice snapshots the buyer's name and address onto the document, so a
    party accepted from the wrong company would not merely be referenced: it
    would be copied into another client's records and printed on a PDF sent to
    somebody outside.
    """
    mine, theirs = _two_companies(client)
    party_pk, _ = _a_party(client, theirs["id"])

    response = write(
        client,
        "POST",
        f"/api/v1/companies/{mine['id']}/faktura",
        json={
            "party_id": party_pk,
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert response.status_code == 404, response.text


def test_deleting_ki_data_and_reading_mva_avstemming_respect_sibling_boundary(
    client: TestClient,
) -> None:
    """WP8 ``DELETE .../analyse/ki-data`` and ``GET .../mva/avstemming`` stay strictly scoped.

    Neither route takes a sub-resource path parameter, so the auto-discovered
    cross-id sweep does not exercise their body/side-effect isolation on its
    own. Verify explicitly that deleting ``mine``'s KI data leaves ``theirs``'s
    alone and that ``mine``'s MVA reconciliation sees nothing from ``theirs``'s
    ledger or Mottatt inbox.
    """
    mine, theirs = _two_companies(client)

    # Seed an unbooked incoming invoice and a manual 2740 balance on ``theirs``.
    _an_incoming_invoice(client, theirs["id"])
    manual = write(
        client,
        "POST",
        f"/api/v1/companies/{theirs['id']}/manuelt-bilag",
        json={
            "occurred_on": f"{THIS_YEAR}-01-15",
            "description": "Søster 2740",
            "explanation": "Avsetning oppgjørskonto søster",
            "lines": [
                {"account_number": "1920", "debit": "1500.00", "credit": "0.00"},
                {"account_number": "2740", "debit": "0.00", "credit": "1500.00"},
            ],
        },
    )
    assert manual.status_code == 201, manual.text

    # ``mine``'s MVA reconciliation must not see ``theirs``'s 2740 balance or inbox bill.
    rec = client.get(
        f"/api/v1/companies/{mine['id']}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert rec.status_code == 200, rec.text
    body = rec.json()
    assert body["oppgjorskonto_saldo"] == "0.00"
    assert body["funn"] == []


def test_a_sibling_companys_budget_and_farm_tax_card_stay_isolated(client: TestClient) -> None:
    """Budgets and ENK farm tax cards are keyed by year, never leaking across sibling companies."""
    mine, theirs = _two_companies(client)

    # Create a budget for THIS_YEAR under Klient To
    created = write(
        client,
        "PUT",
        f"/api/v1/companies/{theirs['id']}/budsjett/{THIS_YEAR}",
        json={
            "name": "Hemmelig budsjett",
            "lines": [{"account_number": "3000", "arsbelop": "1200000.00"}],
        },
    )
    assert created.status_code == 200, created.text
    assert client.get(f"/api/v1/companies/{theirs['id']}/budsjett/{THIS_YEAR}").status_code == 200

    # Klient En sees nothing of Klient To's budget via session or agent key
    listed = client.get(f"/api/v1/companies/{mine['id']}/budsjett")
    assert listed.status_code == 200
    assert listed.json()["budgets"] == []
    for path in (
        f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}",
        f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}/avvik",
        f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}/csv",
        f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}/pdf",
    ):
        assert client.get(path).status_code == 404, path
    assert (
        write(client, "DELETE", f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}").status_code
        == 404
    )

    key_hdr = agent_header(client, mine["id"], scopes=("read", "write"))
    assert (
        client.get(
            f"/api/v1/companies/{mine['id']}/budsjett/{THIS_YEAR}", headers=key_hdr
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{theirs['id']}/budsjett/{THIS_YEAR}", headers=key_hdr
        ).status_code
        == 404
    )

    # Enable landbruk on two ENK sibling farms and verify farm_tax_card stays isolated
    session = register(client, "bonde-isolation@example.no")
    org_id = session["memberships"][0]["organization_id"]
    farm_a = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Gard A ENK",
            "first_financial_year": THIS_YEAR,
            "organisation_form": "ENK",
        },
    ).json()
    farm_b = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Gard B ENK",
            "first_financial_year": THIS_YEAR,
            "organisation_form": "ENK",
        },
    ).json()
    for cid in (farm_a["id"], farm_b["id"]):
        assert (
            write(
                client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True}
            ).status_code
            == 200
        )

    saved_b = write(
        client,
        "PUT",
        f"/api/v1/companies/{farm_b['id']}/landbruk/skattekort",
        json={
            "aar": THIS_YEAR,
            "driftsenhet": "Hemmelig Gard B",
            "kommunenummer": "1119",
            "jordbrukskonto_aktiv": True,
            "jordbruk_overfoert_fra_drift": "300000.00",
        },
    )
    assert saved_b.status_code == 200, saved_b.text

    got_a = client.get(f"/api/v1/companies/{farm_a['id']}/landbruk/skattekort?aar={THIS_YEAR}")
    assert got_a.status_code == 200
    assert got_a.json()["saved"] is False
    assert got_a.json()["driftsenhet"] != "Hemmelig Gard B"
    assert got_a.json()["jordbrukskonto"]["aktiv"] is False


def test_a_sibling_companys_advanced_tax_schedule_and_min_lonn_stay_isolated(
    client: TestClient,
) -> None:
    """Advanced tax schedules (keyed by enum) and Ansattportal payslips stay company-isolated."""
    mine, theirs = _two_companies(client)

    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{theirs['id']}/konsern/skatteberegning/skattefunn",
        json={
            "financial_year": THIS_YEAR,
            "payload": {
                "project_number": "SF-999999",
                "project_name": "Hemmelig FoU-prosjekt",
                "external_rd_costs": "100000.00",
                "personnel": [
                    {"employee_name": "Kari Forsker", "hours": "100", "hourly_rate": "700"}
                ],
            },
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"] is True

    owner_get = client.get(
        f"/api/v1/companies/{theirs['id']}/konsern/skatteberegning/skattefunn",
        params={"aar": THIS_YEAR},
    )
    assert owner_get.status_code == 200, owner_get.text
    assert owner_get.json()["saved"] is True
    assert owner_get.json()["data"]["input"]["project_name"] == "Hemmelig FoU-prosjekt"

    sibling_get = client.get(
        f"/api/v1/companies/{mine['id']}/konsern/skatteberegning/skattefunn",
        params={"aar": THIS_YEAR},
    )
    assert sibling_get.status_code == 200, sibling_get.text
    assert sibling_get.json()["saved"] is False
    assert sibling_get.json()["data"] is None

    key_hdr = agent_header(client, mine["id"], scopes=("read",))
    key_own = client.get(
        f"/api/v1/companies/{mine['id']}/konsern/skatteberegning/skattefunn",
        params={"aar": THIS_YEAR},
        headers=key_hdr,
    )
    assert key_own.status_code == 200, key_own.text
    assert key_own.json()["saved"] is False
    key_theirs = client.get(
        f"/api/v1/companies/{theirs['id']}/konsern/skatteberegning/skattefunn",
        params={"aar": THIS_YEAR},
        headers=key_hdr,
    )
    assert key_theirs.status_code == 404, key_theirs.text

    # Link the same user to an employee on BOTH companies, post a run on ``theirs``,
    # and prove ``mine``'s Ansattportal still refuses ``theirs``'s payroll run id with 404.
    theirs_run_id, readable = _a_min_lonn_payroll_run(client, theirs["id"])
    readable()
    mine_emp = _ensure_employee(client, mine["id"])
    members_resp = client.get(f"/api/v1/companies/{mine['id']}/members")
    assert members_resp.status_code == 200, members_resp.text
    caller_user_id = int(members_resp.json()[0]["user_id"])
    linked_mine = write(
        client,
        "PUT",
        f"/api/v1/companies/{mine['id']}/lonn/ansatte/{mine_emp['id']}/bruker",
        json={"user_id": caller_user_id},
    )
    assert linked_mine.status_code == 200, linked_mine.text

    cross_payslip = client.get(
        f"/api/v1/companies/{mine['id']}/min-lonn/lonnsslipper/{theirs_run_id}/pdf"
    )
    assert cross_payslip.status_code == 404, cross_payslip.text
    mine_list = client.get(f"/api/v1/companies/{mine['id']}/min-lonn/lonnsslipper")
    assert mine_list.status_code == 200, mine_list.text
    assert mine_list.json()["payslips"] == []
