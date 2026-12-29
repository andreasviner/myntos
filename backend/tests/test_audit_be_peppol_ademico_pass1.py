"""Regression tests for be-peppol-ademico Pass 1 audit fixes."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import dns.asyncresolver
import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import peppol_helpers
from myntos.api.v1.peppol_schemas import BookIncomingRequest
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import clock as clock_mod
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.errors import DuplicatePartyError
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.peppol import incoming_pdf, incoming_service, ubl_reader
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import AlreadySentError
from myntos.domain.peppol.models import (
    IncomingStatus,
    PeppolIncomingDocument,
    PeppolRegistration,
)
from myntos.integrations import ademico, peppol_smp, peppol_sync
from myntos.integrations.ademico import auth as ademico_auth
from myntos.integrations.ademico import transport as ademico_transport
from myntos.integrations.ademico.types import _OAuth2Credentials
from tests.conftest import agent_header, insert_incoming_ehf, write
from tests.test_faktura_api import ORGNR
from tests.test_peppol import (
    SAMPLE_PDF,
    WEBHOOK_SECRET,
    AdemicoStandIn,
    books,
    build_incoming_ubl,
    database,
    issued_invoice,
    send,
    set_receiving,
    stand_in,
    webhook,
)

__all__ = ["database", "stand_in", "webhook"]


def _entity_for(stand_in: AdemicoStandIn, orgnr: str) -> dict[str, Any] | None:
    for entity in stand_in.entities.values():
        for reg in entity.get("peppolRegistrations", []):
            ident = reg.get("peppolRegistrationDetails", {}).get("peppolIdentifier", {})
            if ident.get("scheme") == "0192" and ident.get("identifier") == orgnr:
                return entity
    return None


# --- 1. Webhook BasicAuth non-ASCII & empty-secret safety ----------------------------


def test_webhook_basic_auth_handles_non_ascii_and_empty_secret_without_500(
    client: TestClient, webhook: AdemicoStandIn
) -> None:
    assert peppol_helpers.is_ademico("Basic \xe6\xf8\xe5", "secret") is False
    assert peppol_helpers.is_ademico("Basic YWRlbWljbzpzZWNyZXQ=", "") is False
    assert peppol_helpers.is_ademico("Basic not-valid-base64!!!", "secret") is False
    assert peppol_helpers.is_ademico("Bearer token", "secret") is False

    # Unauthenticated request with Latin-1 non-ASCII bytes must answer 401, never 500.
    resp = client.post(
        "/api/v1/webhooks/ademico",
        headers=[(b"authorization", b"Basic \xe6\xf8\xe5")],
        json={"eventType": "DOCUMENT_SENT"},
    )
    assert resp.status_code == 401


# --- 2. Ademico malformed-payload 500 resilience ------------------------------------


def test_webhook_and_ademico_parsers_survive_malformed_json_shapes(
    client: TestClient, webhook: AdemicoStandIn
) -> None:
    auth = (ademico.WEBHOOK_USER, WEBHOOK_SECRET)
    for bad_body in (
        {"eventType": "DOCUMENT_SENT", "transmissionId": "unknown-tx", "details": 123},
        {"eventType": "DOCUMENT_SEND_FAILED", "transmissionId": "unknown-tx", "details": True},
        {
            "eventType": "DOCUMENT_SEND_FAILED",
            "transmissionId": "unknown-tx",
            "details": [{"code": {"nested": 1}, "message": "oops"}],
        },
        {"eventType": "DOCUMENT_SENT", "transmissionId": "   ", "details": 42},
    ):
        resp = client.post("/api/v1/webhooks/ademico", auth=auth, json=bad_body)
        assert resp.status_code == 200, (bad_body, resp.status_code, resp.text)

    # _error_details must survive non-list validation report fields without TypeError.
    code, problems = ademico_transport._error_details(
        {
            "code": "BAD",
            "validationReport": {
                "validationErrors": 123,
                "xmlValidationReport": {"xmlValidationMessages": True},
                "xsdValidationReport": {"xsdValidationMessages": 42},
                "schematronValidationReport": 99,
            },
        }
    )
    assert code == "BAD"
    assert problems == []
    code2, problems2 = ademico_transport._error_details(
        {
            "validationReport": {
                "schematronValidationReport": [{"schematronValidationMessages": 123}]
            }
        }
    )
    assert code2 is None
    assert problems2 == []


async def test_ademico_pagination_null_count_and_deep_json_and_bad_entity_id(
    monkeypatch: pytest.MonkeyPatch, stand_in: AdemicoStandIn
) -> None:
    def _null_count_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/notifications"):
            return httpx.Response(200, json={"notifications": [], "pagination": {"count": None}})
        if request.url.path.endswith("/documents"):
            return httpx.Response(200, json={"documents": [], "pagination": {"count": "bad"}})
        if request.url.path.endswith("/legal-entities") and request.method == "POST":
            return httpx.Response(200, json={"legalEntityId": True})
        return httpx.Response(200, json={})

    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(_null_count_handler)),
    )
    notifs, n_count = await ademico.list_notifications()
    assert notifs == [] and n_count == 0
    docs, d_count = await ademico.list_documents(direction="RECEIVING", since=datetime.now(UTC))
    assert docs == [] and d_count == 0
    with pytest.raises(ademico.AdemicoUnavailableError):
        await ademico.create_legal_entity(
            orgnr=ORGNR, name="Test AS", address="Gate 1", postal_code="0150", city="Oslo"
        )

    # Deeply nested JSON causing RecursionError is mapped to AdemicoUnavailableError.
    deep_json = (b'{"a":' * 2000) + b"1" + (b"}" * 2000)
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200, content=deep_json, headers={"Content-Type": "application/json"}
                )
            )
        ),
    )
    with pytest.raises(ademico.AdemicoUnavailableError):
        await ademico.list_notifications()


# --- 3. Cross-company isolation: sibling company disabling receiving ----------------


def test_sibling_company_disabling_receiving_never_unpublishes_owner_inbox(
    client: TestClient, database: sa.Engine, stand_in: AdemicoStandIn
) -> None:
    comp_a = books(client, database, email="owner-a@example.no", orgnr=ORGNR)
    client_b = TestClient(client.app, base_url=str(client.base_url))
    comp_b = books(
        client_b,
        database,
        email="owner-b@example.no",
        orgnr=ORGNR,
        name="Søsterselskap B AS",
    )

    # Company A claims receiving on the shared orgnr -> Ademico publishes ELMA/SMP.
    res_a = set_receiving(client, comp_a["id"], enabled=True)
    assert res_a.status_code == 200, res_a.text
    assert res_a.json()["can_receive"] is True
    entity = _entity_for(stand_in, ORGNR)
    assert entity is not None
    assert (
        entity["peppolRegistrations"][0]["peppolRegistrationDetails"]["peppolRegistration"] is True
    )

    # Company B (same orgnr, send-only) calls enabled=False -> MUST NOT unpublish Company A!
    res_b_off = set_receiving(client_b, comp_b["id"], enabled=False)
    assert res_b_off.status_code == 200, res_b_off.text
    assert res_b_off.json()["can_receive"] is False
    entity_after_b = _entity_for(stand_in, ORGNR)
    assert entity_after_b is not None
    assert (
        entity_after_b["peppolRegistrations"][0]["peppolRegistrationDetails"]["peppolRegistration"]
        is True
    )
    assert entity_after_b["legalEntityDetails"]["publishInPeppolDirectory"] is True

    # Company A still has can_receive=True and still receives incoming EHFs.
    standing_a = client.get(f"/api/v1/companies/{comp_a['id']}/peppol").json()
    assert standing_a["can_receive"] is True

    # When Company A itself disables receiving, Ademico IS unpublished.
    res_a_off = set_receiving(client, comp_a["id"], enabled=False)
    assert res_a_off.status_code == 200, res_a_off.text
    assert res_a_off.json()["can_receive"] is False
    entity_after_a = _entity_for(stand_in, ORGNR)
    assert entity_after_a is not None
    assert (
        entity_after_a["peppolRegistrations"][0]["peppolRegistrationDetails"]["peppolRegistration"]
        is False
    )


# --- 4. 2xx UBL submission missing transmissionId is SendUncertainError -------------


def test_2xx_ubl_submission_missing_transmission_id_blocks_blind_retry(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    company = books(client, database)
    cid = company["id"]
    assert write(client, "POST", f"/api/v1/companies/{cid}/peppol").status_code == 200
    inv = issued_invoice(client, cid)

    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={}))
        ),
    )

    resp = send(client, cid, inv["id"])
    assert resp.status_code == 502, resp.text
    assert resp.json()["code"] == "send_uncertain"

    # Transmission stays pending/uncertain and blind retry is blocked with 409 already_sent.
    tx = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/forsendelse").json()
    assert tx["status"] == "pending"
    assert tx["failure_category"] == "send_uncertain"

    retry = send(client, cid, inv["id"])
    assert retry.status_code == 409
    assert retry.json()["code"] == "already_sent"


# --- 5. Decimal bounds, trailing-zero bombs, PDF _amount, long attachment names -----


def test_booking_schema_and_ubl_decimal_bounds_and_long_csv_filename(
    client: TestClient,
) -> None:
    # BookIncomingRequest rejects huge exponents and non-finite decimals at schema validation.
    for bad_payload in (
        {"type_code": "varekjop", "gross_amount": "1e100000"},
        {"type_code": "varekjop", "gross_amount": "Infinity"},
        {"type_code": "varekjop", "gross_amount": "NaN"},
        {"type_code": "varekjop", "gross_amount": "100", "vat_amount": "1e100000"},
        {"type_code": "varekjop", "as_supplier_invoice": True, "exchange_rate": "1e100000"},
        {"type_code": "varekjop", "as_supplier_invoice": True, "exchange_rate": "100000000.00"},
    ):
        with pytest.raises(ValueError):
            BookIncomingRequest.model_validate(bad_payload)

    # Trailing-zero bomb in UBL XML is bounded before Decimal() parsing.
    trailing_bomb = "1." + ("0" * 50000)
    assert ubl_reader._decimal(trailing_bomb) is None
    with pytest.raises(ubl_reader.InvalidEhfXmlError):
        ubl_reader._decimal_total(trailing_bomb)

    # incoming_pdf._amount never crashes on NaN, Infinity, or huge exponent strings.
    assert incoming_pdf._amount("NaN") == "-"
    assert incoming_pdf._amount("Infinity") == "-"
    assert incoming_pdf._amount("1e100") == "-"
    assert incoming_pdf._amount(Decimal("NaN")) == "-"
    assert incoming_pdf._amount(Decimal("Infinity")) == "-"

    # Long attachment filename preserves .csv extension so MIME sniffing succeeds.
    long_csv = ("a" * 240) + ".csv"
    sanitised = ubl_reader._sanitise_attachment_name(long_csv, doc_id=None, mime="text/csv")
    assert len(sanitised) <= 200
    assert sanitised.endswith(".csv")

    csv_b64 = base64.b64encode(b"dato,belop\n2026-10-01,100\n").decode("ascii")
    base_xml = build_incoming_ubl(invoice_number="2026-LONG-CSV").decode("utf-8")
    att_xml = (
        "<cac:AdditionalDocumentReference>"
        "<cbc:ID>VEDLEGG-1</cbc:ID>"
        "<cac:Attachment>"
        f'<cbc:EmbeddedDocumentBinaryObject mimeCode="text/csv" filename="{long_csv}">'
        f"{csv_b64}</cbc:EmbeddedDocumentBinaryObject>"
        "</cac:Attachment>"
        "</cac:AdditionalDocumentReference>"
    )
    full_xml = base_xml.replace(
        "<cac:AccountingSupplierParty>", att_xml + "<cac:AccountingSupplierParty>"
    )
    extracted = ubl_reader.extract_embedded_attachments(full_xml)
    assert len(extracted) == 1
    assert extracted[0].filename.endswith(".csv")
    assert len(extracted[0].filename) <= 200


# --- 6. Truncation & invalid country fallback on incoming EHF -----------------------


def test_incoming_ehf_long_sbdh_address_and_invalid_country_book_cleanly(
    client: TestClient, database: sa.Engine
) -> None:
    company = books(client, database)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    long_street = "Storgata " + ("x" * 300)
    long_zip = "0" * 40
    long_city = "Oslo " + ("y" * 200)
    raw_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"'
        b' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
        b' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        b"<cbc:ID>EHF-LONG-ADDR-1</cbc:ID>"
        b"<cbc:IssueDate>2026-10-10</cbc:IssueDate>"
        b"<cbc:DueDate>2026-10-24</cbc:DueDate>"
        b"<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
        b"<cac:AccountingSupplierParty><cac:Party>"
        b'<cbc:EndpointID schemeID="0192">915933149</cbc:EndpointID>'
        b"<cac:PostalAddress>"
        + f"<cbc:StreetName>{long_street}</cbc:StreetName>".encode()
        + f"<cbc:CityName>{long_city}</cbc:CityName>".encode()
        + f"<cbc:PostalZone>{long_zip}</cbc:PostalZone>".encode()
        + b"<cac:Country><cbc:IdentificationCode>12</cbc:IdentificationCode></cac:Country>"
        b"</cac:PostalAddress>"
        b"<cac:PartyLegalEntity>"
        b"<cbc:RegistrationName>Lang Adresse Leverandor AS</cbc:RegistrationName>"
        b'<cbc:CompanyID schemeID="0192">915933149</cbc:CompanyID>'
        b"</cac:PartyLegalEntity>"
        b"</cac:Party></cac:AccountingSupplierParty>"
        b'<cac:TaxTotal><cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
        b"<cac:TaxSubtotal>"
        b'<cbc:TaxableAmount currencyID="NOK">1000.00</cbc:TaxableAmount>'
        b'<cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
        b"<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
        b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
        b"</cac:TaxSubtotal></cac:TaxTotal>"
        b"<cac:LegalMonetaryTotal>"
        b'<cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>'
        b'<cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>'
        b'<cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>'
        b"</cac:LegalMonetaryTotal>"
        b"<cac:InvoiceLine><cbc:ID>1</cbc:ID>"
        b'<cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>'
        b'<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
        b"<cac:Item><cbc:Name>Tjeneste</cbc:Name>"
        b"<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
        b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory>"
        b"</cac:Item>"
        b'<cac:Price><cbc:PriceAmount currencyID="NOK">1000.00</cbc:PriceAmount></cac:Price>'
        b"</cac:InvoiceLine></Invoice>"
    )

    async def _store() -> int:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            doc, created = await incoming_service.store_incoming(
                db,
                company=comp,
                transmission_id="tx-long-sbdh",
                sbdh_transmission_id="sbdh-" + ("z" * 200),
                raw_xml=raw_xml,
                received_at=clock_mod.utc_now(),
            )
            assert created is True
            assert doc.sbdh_transmission_id is not None
            assert len(doc.sbdh_transmission_id) == 128
            await db.commit()
            return doc.id

    doc_id = asyncio.run(_store())
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "datakostnad", "create_supplier": True},
    )
    assert booked.status_code == 201, booked.text

    async def _check_party() -> None:
        async with sessions() as db:
            party = await db.scalar(
                select(Party).where(
                    Party.company_id == cid,
                    Party.party_type == PartyType.LEVERANDOR,
                    Party.orgnr == "915933149",
                )
            )
            assert party is not None
            assert party.country == "NO"
            assert party.address_line is not None and len(party.address_line) == 255
            assert party.postal_code is not None and len(party.postal_code) == 16
            assert party.city is not None and len(party.city) == 128

    asyncio.run(_check_party())


# --- 7. Concurrent registration, supplier creation, and send reservation races ------


def test_record_registration_and_supplier_creation_and_reserve_send_savepoint_recovery(
    client: TestClient, database: sa.Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = books(client, database)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _test_races() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            # Seed an existing registration, then simulate a racing caller that saw None.
            first = await peppol_service.record_registration(
                db,
                company=comp,
                registration=None,
                remote_company_id="le-first",
                remote_registration_id="reg-first",
            )
            recovered = await peppol_service.record_registration(
                db,
                company=comp,
                registration=None,
                remote_company_id="le-updated",
                remote_registration_id="reg-updated",
            )
            assert recovered.id == first.id
            assert recovered.remote_company_id == "le-updated"
            assert recovered.remote_registration_id == "reg-updated"

            # Simulate DuplicatePartyError on first create_party attempt -> retries and succeeds.
            raw_xml = build_incoming_ubl(invoice_number="2026-RACE-1")
            doc, _ = await incoming_service.store_incoming(
                db,
                company=comp,
                transmission_id="tx-party-race",
                sbdh_transmission_id=None,
                raw_xml=raw_xml,
                received_at=clock_mod.utc_now(),
            )
            real_create_party = party_service.create_party
            attempts = [0]

            async def _flaky_create_party(session: AsyncSession, **kwargs: Any) -> Party:
                attempts[0] += 1
                if attempts[0] == 1:
                    raise DuplicatePartyError("nummeret 20001 er allerede i bruk")
                return await real_create_party(session, **kwargs)

            monkeypatch.setattr(party_service, "create_party", _flaky_create_party)
            party_id = await incoming_service._resolve_or_create_supplier(
                db, company=comp, document=doc
            )
            assert party_id is not None
            assert attempts[0] == 2
            await db.commit()

    asyncio.run(_test_races())

    # Simulate IntegrityError on reserve_send -> cleanly raises AlreadySentError (409).
    inv = issued_invoice(client, cid)

    async def _test_reserve_race() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            first_reserved = await peppol_service.reserve_send(
                db, company=comp, document_pk=inv["id"]
            )
            assert first_reserved.document_id == inv["id"]
            await db.commit()

        # Now force prepare_send's earlier check to be bypassed (simulating race) so
        # record_transmission hits uq_peppol_transmission_live.
        orig_record = peppol_service.record_transmission

        async def _force_integrity_error(*args: Any, **kwargs: Any) -> Any:
            raise IntegrityError("INSERT", {}, Exception("uq_peppol_transmission_live"))

        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            sendable_doc = await db.scalar(
                select(PeppolRegistration).where(PeppolRegistration.company_id == cid)
            )
            assert sendable_doc is not None
            # Direct call to reserve_send already sees the live row -> AlreadySentError.
            with pytest.raises(AlreadySentError):
                await peppol_service.reserve_send(db, company=comp, document_pk=inv["id"])

            # Even if prepare_send were mocked to miss it, savepoint translates IntegrityError.
            async def _fake_prepare(*_a: Any, **_kw: Any) -> Any:
                from myntos.domain.faktura.models import SalesDocument

                doc_row = await db.get(SalesDocument, inv["id"])
                assert doc_row is not None
                return peppol_service.Sendable(
                    document=doc_row,
                    registration=sendable_doc,
                    xml="<Invoice/>",
                    buyer_orgnr="910000012",
                )

            monkeypatch.setattr(peppol_service, "prepare_send", _fake_prepare)
            monkeypatch.setattr(peppol_service, "record_transmission", _force_integrity_error)
            with pytest.raises(AlreadySentError):
                await peppol_service.reserve_send(db, company=comp, document_pk=inv["id"])
            monkeypatch.setattr(peppol_service, "record_transmission", orig_record)

    asyncio.run(_test_reserve_race())


# --- 8. Agent key cannot wipe supplier_bank_account via empty/whitespace string -----


def test_agent_key_cannot_clear_supplier_bank_account_with_empty_string(
    client: TestClient, database: sa.Engine
) -> None:
    company = books(client, database)
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read", "write", "post"))
    doc_id = insert_incoming_ehf(client, cid, raw_xml=build_incoming_ubl(invoice_number="AK-1"))

    for blank_override in ("", "   "):
        resp = client.post(
            f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
            headers=headers,
            json={
                "type_code": "datakostnad",
                "as_supplier_invoice": True,
                "supplier_bank_account": blank_override,
            },
        )
        assert resp.status_code == 403, (blank_override, resp.status_code, resp.text)
        assert resp.json()["code"] == "not_for_agent_keys"


# --- 9. Ademico OAuth2 token cache hardening ----------------------------------------


async def test_oauth2_token_cache_rejects_inf_nan_control_chars_and_hashes_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    creds = _OAuth2Credentials(
        client_id="cid",
        client_secret="super-secret-value",
        token="env-tok",
        token_url="https://auth.example/oauth2/token",
        scope="peppol/document",
    )

    # 1. Control chars in access_token are refused.
    ademico.reset_token_cache()
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200, json={"access_token": "jwt\r\nX-Injected: 1", "expires_in": 3600}
                )
            )
        ),
    )
    with pytest.raises(ademico.AdemicoUnavailableError):
        await ademico_auth._get_oauth2_token(creds)

    # 2. expires_in="inf" and "nan" never cache infinitely.
    for raw_exp in ("inf", "nan"):
        ademico.reset_token_cache()
        monkeypatch.setattr(
            ademico,
            "_client",
            lambda timeout=None, exp=raw_exp: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _req, e=exp: httpx.Response(
                        200, json={"access_token": "jwt-ok", "expires_in": e}
                    )
                )
            ),
        )
        tok = await ademico_auth._get_oauth2_token(creds)
        assert tok == "jwt-ok"
        assert ademico_auth._cached_oauth2_token is None

    # 3. Huge finite expires_in is clamped to 24h and cache_key hashes client_secret.
    ademico.reset_token_cache()
    monkeypatch.setattr(ademico, "_monotonic", lambda: 1000.0)
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200, json={"access_token": "jwt-clamped", "expires_in": 10**12}
                )
            )
        ),
    )
    tok = await ademico_auth._get_oauth2_token(creds)
    assert tok == "jwt-clamped"
    cached = ademico_auth._cached_oauth2_token
    assert cached is not None
    assert cached.usable_until <= 1000.0 + 86400.0
    assert "super-secret-value" not in repr(cached.cache_key)
    ademico.reset_token_cache()


# --- 10. Peppol SMP URL/DNS/HTTP hardening ------------------------------------------


async def test_peppol_smp_url_dns_and_content_length_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Backslashes, semicolon params, and >500-char URLs are rejected.
    assert peppol_smp._extract_smp_url("Meta:SMP", r"!.*!https://smp.elma-smp.no\foo!") is None
    assert peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.elma-smp.no/;param!") is None
    long_url = "https://smp.elma-smp.no/" + ("a" * 500)
    assert peppol_smp._extract_smp_url("Meta:SMP", f"!.*!{long_url}!") is None

    # OS socket error in DNS resolver maps cleanly to SmpLookupError.
    class _BrokenResolver:
        lifetime: float = 5.0

        async def resolve(self, _name: str, _rdtype: str) -> Any:
            raise OSError("network unreachable")

    monkeypatch.setattr(dns.asyncresolver, "Resolver", _BrokenResolver)
    with pytest.raises(peppol_smp.SmpLookupError):
        await peppol_smp._resolve_smp_url("test.example")

    # Negative / non-ASCII Content-Length and 302 redirects raise SmpLookupError.
    async def _stub_smp_url(_orgnr: str) -> str:
        return "https://smp.example.no"

    async def _stub_validate(_url: str) -> None:
        return None

    monkeypatch.setattr(peppol_smp, "registered_smp_url", _stub_smp_url)
    monkeypatch.setattr(peppol_smp, "_validate_smp_target", _stub_validate)

    for response in (
        httpx.Response(302, headers={"Location": "http://169.254.169.254/"}),
        httpx.Response(200, content=b"<ServiceGroup/>", headers={"Content-Length": "-5"}),
        httpx.Response(
            200,
            content=b"<ServiceGroup/>",
            headers=[(b"content-length", b"123\xe6")],
        ),
    ):
        monkeypatch.setattr(
            peppol_smp,
            "_client",
            lambda r=response: httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: r)),
        )
        with pytest.raises(peppol_smp.SmpLookupError):
            await peppol_smp.can_receive(ORGNR, credit_note=False)


# --- 11. Single-parse XML for summary, detail, and PDF summary ----------------------


def test_incoming_summary_detail_and_pdf_parse_xml_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_xml = build_incoming_ubl(invoice_number="SINGLE-PARSE-1", embedded_pdf=SAMPLE_PDF)
    parsed = ubl_reader.parse_ehf(raw_xml)
    doc = PeppolIncomingDocument(
        id=1,
        company_id=1,
        transmission_id="tx-single",
        sbdh_transmission_id=None,
        document_type=parsed.document_type,
        invoice_number=parsed.invoice_number,
        issue_date=parsed.issue_date,
        due_date=parsed.due_date,
        currency=parsed.currency,
        net_amount=parsed.net_amount,
        vat_amount=parsed.vat_amount,
        gross_amount=parsed.gross_amount,
        seller_name=parsed.seller_name,
        seller_orgnr=parsed.seller_orgnr,
        seller_peppol_id=parsed.seller_peppol_id,
        buyer_reference=parsed.buyer_reference,
        order_reference=parsed.order_reference,
        payment_reference=parsed.payment_reference,
        seller_bank_account=parsed.seller_bank_account,
        note=parsed.note,
        lines_json=parsed.lines_json(),
        tax_subtotals_json=parsed.tax_subtotals_json(),
        ehf_xml=raw_xml.decode("utf-8"),
        ehf_sha256="0" * 64,
        has_embedded_pdf=parsed.has_embedded_pdf,
        status=IncomingStatus.NY,
        received_at=clock_mod.utc_now(),
    )

    calls = [0]
    real_parse = ubl_reader._parse_xml

    def _counting_parse(content: bytes) -> Any:
        calls[0] += 1
        return real_parse(content)

    monkeypatch.setattr(ubl_reader, "_parse_xml", _counting_parse)

    peppol_helpers.incoming_summary(doc, vat_registered=True, supplier_by_orgnr={})
    assert calls[0] == 1

    calls[0] = 0
    peppol_helpers.incoming_detail(doc, vat_registered=True, supplier_by_orgnr={})
    assert calls[0] == 1

    calls[0] = 0
    incoming_pdf.render_summary(doc)
    assert calls[0] == 1

    # Also verify _is_our_send skips local placeholder prefixes without DB/Ademico churn.
    assert asyncio.run(peppol_sync._is_our_send(None, "sending-1-abc")) is False  # type: ignore[arg-type]
    assert asyncio.run(peppol_sync._is_our_send(None, "uncertain-1-2")) is False  # type: ignore[arg-type]
