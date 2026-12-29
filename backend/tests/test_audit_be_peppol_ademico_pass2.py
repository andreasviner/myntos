"""Regression tests for be-peppol-ademico Pass 2 audit fixes."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1 import peppol_helpers
from myntos.api.v1.peppol_schemas import BookIncomingRequest, SettleTransmissionRequest
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import clock as clock_mod
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import incoming_pdf, incoming_service, ubl_reader
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import (
    IncomingStatus,
    PeppolIncomingDocument,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.integrations import ademico, peppol_smp
from myntos.integrations.ademico import documents as ademico_documents
from myntos.integrations.ademico import transport as ademico_transport
from tests.conftest import agent_header, insert_incoming_ehf, write
from tests.test_faktura_api import ORGNR
from tests.test_peppol import (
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

_OVER_INT32 = 2_147_483_648


# --- 1. Post-I/O TOCTOU on register_peppol & set_peppol_receiving -------------------


def test_register_peppol_refuses_revoked_session_and_changed_orgnr_after_io(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    # Case A: session revoked while Ademico HTTP is in flight -> 401, no local registration.
    comp_a = books(client, database, email="toctou-reg-a@example.no", orgnr=ORGNR)
    cid_a = comp_a["id"]
    orig_find = ademico.find_legal_entity

    async def _revoke_session_during_find(orgnr: str) -> ademico.RemoteEntity | None:
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE user_session SET revoked_at = :now"),
                {"now": clock_mod.utc_now()},
            )
        return await orig_find(orgnr)

    monkeypatch.setattr(ademico, "find_legal_entity", _revoke_session_during_find)
    res = write(client, "POST", f"/api/v1/companies/{cid_a}/peppol")
    assert res.status_code == 401, res.text
    with database.connect() as conn:
        count = conn.execute(
            sa.text("SELECT COUNT(*) FROM peppol_registration WHERE company_id = :c"),
            {"c": cid_a},
        ).scalar_one()
        assert count == 0

    # Case B: company orgnr changed while Ademico HTTP is in flight -> 409, no local registration.
    client_b = TestClient(client.app, base_url=str(client.base_url))
    comp_b = books(client_b, database, email="toctou-reg-b@example.no", orgnr="915933149")
    cid_b = comp_b["id"]

    async def _mutate_orgnr_during_find(orgnr: str) -> ademico.RemoteEntity | None:
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE company SET orgnr = '910000012' WHERE id = :c"),
                {"c": cid_b},
            )
        return await orig_find(orgnr)

    monkeypatch.setattr(ademico, "find_legal_entity", _mutate_orgnr_during_find)
    res_b = write(client_b, "POST", f"/api/v1/companies/{cid_b}/peppol")
    assert res_b.status_code == 409, res_b.text
    assert res_b.json()["code"] == "company_orgnr_locked"
    with database.connect() as conn:
        count_b = conn.execute(
            sa.text("SELECT COUNT(*) FROM peppol_registration WHERE company_id = :c"),
            {"c": cid_b},
        ).scalar_one()
        assert count_b == 0


def test_set_receiving_refuses_closed_company_after_io_and_rechecks_sibling_claim(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    # Case A: company closed mid-ademico.set_receiving -> 404, receiving_enabled stays False.
    comp_a = books(client, database, email="toctou-recv-a@example.no", orgnr=ORGNR)
    cid_a = comp_a["id"]
    orig_set_receiving = ademico.set_receiving

    async def _close_during_set_receiving(*args: Any, **kwargs: Any) -> None:
        await orig_set_receiving(*args, **kwargs)
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE company SET closed_at = :now WHERE id = :c"),
                {"now": clock_mod.utc_now(), "c": cid_a},
            )

    monkeypatch.setattr(ademico, "set_receiving", _close_during_set_receiving)
    res = set_receiving(client, cid_a, enabled=True)
    assert res.status_code == 404, res.text
    with database.connect() as conn:
        row = conn.execute(
            sa.text("SELECT receiving_enabled FROM peppol_registration WHERE company_id = :c"),
            {"c": cid_a},
        ).first()
        assert row is not None
        assert bool(row[0]) is False

    # Case B: sibling claims receiving while caller is in ensure_remote_entity -> 409 before
    # ademico.set_receiving is ever called.
    monkeypatch.setattr(ademico, "set_receiving", orig_set_receiving)
    client_b = TestClient(client.app, base_url=str(client.base_url))
    comp_b = books(client_b, database, email="toctou-recv-b@example.no", orgnr="915933149")
    client_c = TestClient(client.app, base_url=str(client.base_url))
    comp_c = books(client_c, database, email="toctou-recv-c@example.no", orgnr="915933149")
    cid_b = comp_b["id"]
    cid_c = comp_c["id"]
    # Pre-register comp_b (send-only) so we can flip its receiving_enabled mid-flight.
    assert write(client_b, "POST", f"/api/v1/companies/{cid_b}/peppol").status_code == 200

    orig_find = ademico.find_legal_entity
    set_receiving_called = [False]

    async def _sibling_claims_during_find(orgnr: str) -> ademico.RemoteEntity | None:
        res_entity = await orig_find(orgnr)
        with database.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE peppol_registration SET receiving_enabled = 1 WHERE company_id = :c"
                ),
                {"c": cid_b},
            )
        return res_entity

    async def _fail_if_called(*args: Any, **kwargs: Any) -> None:
        set_receiving_called[0] = True
        await orig_set_receiving(*args, **kwargs)

    monkeypatch.setattr(ademico, "find_legal_entity", _sibling_claims_during_find)
    monkeypatch.setattr(ademico, "set_receiving", _fail_if_called)
    res_c = set_receiving(client_c, cid_c, enabled=True)
    assert res_c.status_code == 409, res_c.text
    assert res_c.json()["code"] == "receiving_already_claimed"
    assert set_receiving_called[0] is False


# --- 2. Post-I/O TOCTOU on refresh_faktura_transmission -----------------------------


def test_refresh_transmission_refuses_demoted_member_after_io(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    company = books(client, database, email="toctou-refresh@example.no")
    cid = company["id"]
    assert write(client, "POST", f"/api/v1/companies/{cid}/peppol").status_code == 200
    inv = issued_invoice(client, cid)
    sent = send(client, cid, inv["id"])
    assert sent.status_code == 201, sent.text

    async def _demote_during_delivery(_tx_id: str) -> ademico.Delivery:
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE company_membership SET role = 'viewer' WHERE company_id = :c"),
                {"c": cid},
            )
        return ademico.Delivery(status="delivered")

    monkeypatch.setattr(ademico, "delivery", _demote_during_delivery)
    res = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{inv['id']}/forsendelse/oppdater")
    assert res.status_code == 403, res.text

    # Stored transmission must NOT have been mutated to delivered.
    with database.connect() as conn:
        status_val = conn.execute(
            sa.text("SELECT status FROM peppol_transmission WHERE document_pk = :d"),
            {"d": inv["id"]},
        ).scalar_one()
        assert status_val == "pending"


def test_refresh_transmission_refuses_revoked_integration_key_after_io(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
    stand_in: AdemicoStandIn,
) -> None:
    company = books(client, database, email="toctou-ik-refresh@example.no")
    cid = company["id"]
    assert write(client, "POST", f"/api/v1/companies/{cid}/peppol").status_code == 200
    inv = issued_invoice(client, cid)
    sent = send(client, cid, inv["id"])
    assert sent.status_code == 201, sent.text

    ik_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "ERP", "purpose": "faktura", "allowed_ips": ["203.0.113.10"]},
    )
    assert ik_resp.status_code == 201, ik_resp.text
    ik_secret = ik_resp.json()["secret"]
    ik_id = ik_resp.json()["key"]["id"]

    async def _revoke_ik_during_delivery(_tx_id: str) -> ademico.Delivery:
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_key SET revoked_at = :now WHERE id = :id"),
                {"now": clock_mod.utc_now(), "id": ik_id},
            )
        return ademico.Delivery(status="delivered")

    monkeypatch.setattr(ademico, "delivery", _revoke_ik_during_delivery)
    ik_client = TestClient(
        client.app, base_url=str(client.base_url), client=("203.0.113.10", 50000)
    )
    res = ik_client.post(
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/forsendelse/oppdater",
        headers={"Authorization": f"Bearer {ik_secret}"},
    )
    assert res.status_code == 401, res.text
    assert res.json()["code"] == "integration_key_stopped"

    with database.connect() as conn:
        status_val = conn.execute(
            sa.text("SELECT status FROM peppol_transmission WHERE document_pk = :d"),
            {"d": inv["id"]},
        ).scalar_one()
        assert status_val == "pending"


# --- 3. Post-I/O TOCTOU on book_incoming_ehf (R2/FX I/O + orphan blob cleanup) ------


def test_book_incoming_ehf_refuses_closed_company_after_io_and_cleans_blobs(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = books(client, database, email="toctou-book@example.no")
    cid = company["id"]
    doc_id = insert_incoming_ehf(
        client, cid, raw_xml=build_incoming_ubl(invoice_number="TOCTOU-BOOK-1")
    )

    from myntos.domain.peppol import _incoming_attachments

    orig_prepare = _incoming_attachments.prepare_incoming_ehf_attachments
    uploaded_keys: list[str] = []

    async def _close_after_prepare(storage: Any, *, document: PeppolIncomingDocument) -> Any:
        prepared = await orig_prepare(storage, document=document)
        uploaded_keys.extend(item.storage_key for item in prepared)
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE company SET closed_at = :now WHERE id = :c"),
                {"now": clock_mod.utc_now(), "c": cid},
            )
        return prepared

    monkeypatch.setattr(incoming_service, "prepare_incoming_ehf_attachments", _close_after_prepare)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "datakostnad"},
    )
    assert res.status_code == 404, res.text
    assert uploaded_keys, "Expected pre-upload to run before post-I/O check"

    # Zero vouchers posted and incoming doc remains ny.
    with database.connect() as conn:
        doc_status = conn.execute(
            sa.text("SELECT status FROM peppol_incoming_document WHERE id = :id"),
            {"id": doc_id},
        ).scalar_one()
        assert doc_status == "ny"
        voucher_count = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM gl_transaction t "
                "JOIN journal j ON j.id = t.journal_id WHERE j.company_id = :c"
            ),
            {"c": cid},
        ).scalar_one()
        assert voucher_count == 0


def test_book_incoming_ehf_refuses_revoked_mottak_mail_read_after_io(
    client: TestClient,
    database: sa.Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = books(client, database, email="toctou-book-key@example.no")
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read", "write", "post"))
    # Enable ongoing mottak_mail_read_allowed on the agent key before the call.
    with database.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_key SET mottak_mail_read_allowed = 1 WHERE company_id = :c"),
            {"c": cid},
        )
    doc_id = insert_incoming_ehf(
        client, cid, raw_xml=build_incoming_ubl(invoice_number="TOCTOU-KEY-1")
    )
    # Create an inbox document via direct upload so extra_mail_ids is valid pre-I/O.
    upload = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[
            ("files", ("kvittering.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF", "application/pdf"))
        ],
    )
    assert upload.status_code == 201, upload.text
    mail_id = upload.json()[0]["id"]

    from myntos.domain.peppol import _incoming_attachments

    orig_prepare = _incoming_attachments.prepare_incoming_ehf_attachments

    async def _revoke_mail_read_during_prepare(
        storage: Any, *, document: PeppolIncomingDocument
    ) -> Any:
        prepared = await orig_prepare(storage, document=document)
        with database.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_key SET mottak_mail_read_allowed = 0 WHERE company_id = :c"),
                {"c": cid},
            )
        return prepared

    monkeypatch.setattr(
        incoming_service, "prepare_incoming_ehf_attachments", _revoke_mail_read_during_prepare
    )

    res = client.post(
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        headers=headers,
        json={"type_code": "datakostnad", "extra_mail_ids": [mail_id]},
    )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "not_for_agent_keys"


# --- 4. Unicode digits in orgnr query / SMP / Ademico / UBL -------------------------


def test_unicode_digits_rejected_without_500_across_peppol_and_smp(
    client: TestClient,
    database: sa.Engine,
    stand_in: AdemicoStandIn,
) -> None:
    company = books(client, database, email="unicode-orgnr@example.no")
    cid = company["id"]
    arabic_digits = "١٢٣٤٥٦٧٨٩"

    r1 = client.get(f"/api/v1/peppol/status?orgnr={arabic_digits}")
    assert r1.status_code == 422, r1.text

    r2 = client.get(f"/api/v1/companies/{cid}/peppol/mottaker?orgnr={arabic_digits}")
    assert r2.status_code == 422, r2.text

    with pytest.raises(peppol_smp.SmpLookupError):
        peppol_smp.bdxl_hostname(arabic_digits)

    assert ademico.parse_norwegian_orgnr(f"0192:{arabic_digits}") is None
    assert ademico.parse_norwegian_orgnr("0192:12345678\u00b2") is None

    xml_unicode_orgnr = build_incoming_ubl(invoice_number="UNI-1", seller_orgnr=arabic_digits)
    parsed = ubl_reader.parse_ehf(xml_unicode_orgnr)
    assert parsed.seller_orgnr is None


# --- 5. PostgreSQL int32 bounds across routes & BookIncomingRequest -----------------


def test_int32_overflow_ids_rejected_with_422(
    client: TestClient,
    database: sa.Engine,
    stand_in: AdemicoStandIn,
) -> None:
    company = books(client, database, email="int32-bounds@example.no")
    cid = company["id"]

    for method, path in (
        ("POST", f"/api/v1/companies/{cid}/faktura/{_OVER_INT32}/send"),
        ("GET", f"/api/v1/companies/{cid}/faktura/{_OVER_INT32}/forsendelse"),
        ("POST", f"/api/v1/companies/{cid}/faktura/{_OVER_INT32}/forsendelse/oppdater"),
        ("POST", f"/api/v1/companies/{cid}/peppol/sendinger/{_OVER_INT32}/avklar"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende?offset={_OVER_INT32}"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}/ehf"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}/pdf"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}/vedlegg/0"),
        ("POST", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}/avvis"),
        ("POST", f"/api/v1/companies/{cid}/peppol/innkommende/{_OVER_INT32}/gjenapne"),
        ("GET", f"/api/v1/companies/{cid}/peppol/innkommende/0"),
    ):
        resp = (
            client.get(path)
            if method == "GET"
            else write(client, method, path, json={"outcome": "failed"})
        )
        assert resp.status_code == 422, (method, path, resp.status_code, resp.text)

    for bad_body in (
        {"type_code": "varekjop", "party_id": _OVER_INT32},
        {"type_code": "varekjop", "party_id": 0},
        {"type_code": "varekjop", "project_id": _OVER_INT32},
        {"type_code": "varekjop", "dimension_value_ids": [_OVER_INT32]},
        {"type_code": "varekjop", "extra_mail_ids": [_OVER_INT32]},
        {"type_code": "varekjop", "extra_mail_ids": [-1]},
    ):
        with pytest.raises(ValueError):
            BookIncomingRequest.model_validate(bad_body)


# --- 6. NUL bytes, UTF-16 incoming XML, Decimal exponents, PDF _safe_fmt_dec --------


def test_nul_bytes_utf16_xml_tiny_exponents_pdf_and_whitespace_description(
    client: TestClient,
    database: sa.Engine,
) -> None:
    company = books(client, database, email="nul-dec@example.no")
    cid = company["id"]

    # sok with NUL byte does not crash and returns 200.
    resp = client.get(f"/api/v1/companies/{cid}/peppol/innkommende", params={"sok": "abc\x00def"})
    assert resp.status_code == 200, resp.text

    # Schemas reject NUL bytes and tiny-exponent / excessive-precision decimals.
    with pytest.raises(ValueError):
        SettleTransmissionRequest.model_validate({"outcome": "failed", "note": "bad\x00note"})
    for bad_payload in (
        {"type_code": "varekjop", "description": "foo\x00bar"},
        {"type_code": "varekjop", "payment_reference": "123\x0045"},
        {"type_code": "varekjop", "supplier_bank_account": "12345678903\x00"},
        {"type_code": "varekjop", "gross_amount": "1e-100000"},
        {"type_code": "varekjop", "gross_amount": "100.005"},
        {"type_code": "varekjop", "gross_amount": "100.00", "vat_amount": "1e-100000"},
        {"type_code": "varekjop", "as_supplier_invoice": True, "exchange_rate": "1e-100000"},
        {"type_code": "varekjop", "as_supplier_invoice": True, "exchange_rate": "11.1234567"},
        {
            "lines": [
                {"type_code": "varekjop", "gross_amount": "900000000000.00"},
                {"type_code": "varekjop", "gross_amount": "900000000000.00"},
            ]
        },
    ):
        with pytest.raises(ValueError):
            BookIncomingRequest.model_validate(bad_payload)

    # UTF-16 incoming XML (contains NUL bytes) is rejected cleanly by ubl_reader.
    utf16_xml = build_incoming_ubl(invoice_number="UTF16-1").decode("utf-8").encode("utf-16")
    with pytest.raises(ubl_reader.InvalidEhfXmlError):
        ubl_reader.parse_ehf(utf16_xml)

    # Zero with 16+ decimal places parses as ZERO, not None.
    assert ubl_reader._decimal("0.0000000000000000") == Decimal("0")

    # Ademico JSON parsers strip NUL bytes from untrusted external payloads.
    notif = ademico_documents._notification(
        {
            "notificationId": 7,
            "eventType": "DOCUMENT_SEND_FAILED",
            "transmissionId": "tx\x00-123",
            "sbdhInstanceIdentifier": "sbdh\x00-1",
            "details": [{"code": "ERR\x001", "message": "bad\x00msg"}],
        }
    )
    assert notif is not None
    assert notif.transmission_id == "tx-123"
    assert notif.sbdh_transmission_id == "sbdh-1"
    assert notif.details == ("ERR1: badmsg",)
    # Negative notificationId is ignored when require_id=True.
    assert (
        ademico_documents._notification({"notificationId": -1, "eventType": "DOCUMENT_SENT"})
        is None
    )
    err_code, err_problems = ademico_transport._error_details(
        {"code": "BAD\x00CODE", "message": "oops\x00here"}
    )
    assert err_code == "BADCODE"
    assert err_problems == ["oopshere"]

    # incoming_pdf.render_summary survives corrupted NaN/Infinity/huge-exponent quantities & rates.
    raw_xml = build_incoming_ubl(invoice_number="PDF-CORRUPT-1")
    parsed = ubl_reader.parse_ehf(raw_xml)
    corrupted_doc = PeppolIncomingDocument(
        id=99,
        company_id=cid,
        transmission_id="tx-pdf-corrupt",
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
        buyer_reference=None,
        order_reference=None,
        payment_reference=None,
        seller_bank_account=None,
        note=None,
        lines_json='[{"description":"Test","quantity":"NaN","vat_percent":"1e100000","net_amount":"100.00"}]',
        tax_subtotals_json='[{"percent":"Infinity","category":"S","taxable_amount":"100","tax_amount":"25"}]',
        ehf_xml=raw_xml.decode("utf-8"),
        ehf_sha256="a" * 64,
        has_embedded_pdf=False,
        status=IncomingStatus.NY,
        received_at=clock_mod.utc_now(),
    )
    pdf_bytes = incoming_pdf.render_summary(corrupted_doc)
    assert pdf_bytes.startswith(b"%PDF-")

    # Whitespace-only description falls back to default description instead of empty text.
    doc_id = insert_incoming_ehf(client, cid, raw_xml=build_incoming_ubl(invoice_number="WS-1"))
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "datakostnad", "description": "   "},
    )
    assert booked.status_code == 201, booked.text
    voucher_id = booked.json()["voucher_id"]
    with database.connect() as conn:
        desc = conn.execute(
            sa.text("SELECT description FROM gl_transaction WHERE id = :id"),
            {"id": voucher_id},
        ).scalar_one()
        assert "WS-1" in desc


# --- 7. Peppol SMP SSRF parser-differential & host hardening ------------------------


async def test_peppol_smp_rejects_local_obfuscated_idna_and_traversal_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dns_called = [False]

    async def _forbid_dns(hostname: str, port: int) -> list[Any]:
        dns_called[0] = True
        raise AssertionError(f"DNS should not have been queried for blocked host {hostname}:{port}")

    monkeypatch.setattr(peppol_smp, "_resolve_host_ips", _forbid_dns)

    blocked_urls = (
        "https://localhost/",
        "https://foo.localhost/",
        "https://metadata.internal/",
        "https://printer.local/",
        "https://metadata/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "https://127.0\u30020.1/",
        "https://[fe80::1%25eth0]/",
        "https://smp.example.no../",
        "https://smp.example.no/a/../b",
        "https://smp.example.no/?a=1",
        "https://smp.example.no/#frag",
    )
    for bad_url in blocked_urls:
        assert peppol_smp._extract_smp_url("Meta:SMP", f"!.*!{bad_url}!") is None, bad_url
        with pytest.raises(peppol_smp.SmpLookupError):
            await peppol_smp._validate_smp_target(bad_url)

    assert dns_called[0] is False
    # Legitimate public SMP URLs still parse cleanly.
    assert (
        peppol_smp._extract_smp_url("Meta:SMP", "!.*!https://smp.elma-smp.no/!")
        == "https://smp.elma-smp.no"
    )
    assert (
        peppol_smp._extract_smp_url("Meta:SMP", "!.*!http://smp.elma-smp.no/!")
        == "http://smp.elma-smp.no"
    )


# --- 8. State-machine race on settled FAILED transmission & auth header bound -------


def test_settled_failed_transmission_not_reverted_or_deleted_and_auth_header_bounded(
    client: TestClient,
    database: sa.Engine,
    stand_in: AdemicoStandIn,
) -> None:
    # Oversized Basic auth header fails closed immediately.
    assert peppol_helpers.is_ademico("Basic " + ("A" * 5000), "secret") is False

    company = books(client, database, email="state-race@example.no")
    cid = company["id"]
    assert write(client, "POST", f"/api/v1/companies/{cid}/peppol").status_code == 200
    inv = issued_invoice(client, cid)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _exercise() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            reserved = await peppol_service.reserve_send(db, company=comp, document_pk=inv["id"])
            # Age the reservation past IN_PROGRESS_SETTLE_MIN_AGE_SECONDS and settle as failed.
            row = await db.get(PeppolTransmission, reserved.transmission_id)
            assert row is not None
            row.sent_at = clock_mod.utc_now() - timedelta(minutes=5)
            await db.flush()
            settled = await peppol_service.settle_uncertain_transmission(
                db,
                company=comp,
                transmission_id=reserved.transmission_id,
                outcome="failed",
                note="Ikke mottatt av kunde",
            )
            assert settled.status == TransmissionStatus.FAILED
            await db.commit()

            # A late abort or unreachable error from the first request MUST NOT revert
            # the settled FAILED row back to PENDING or delete the audit row.
            after_uncertain = await peppol_service.mark_reserved_send_uncertain(
                db,
                company_id=cid,
                transmission_id=reserved.transmission_id,
                document_id=inv["id"],
                failure_message="Late timeout",
            )
            assert after_uncertain is not None
            assert after_uncertain.status == TransmissionStatus.FAILED
            assert after_uncertain.failure_category == "manual_failed"

            await peppol_service.discard_reserved_send(
                db, company_id=cid, transmission_id=reserved.transmission_id
            )
            still_there = await db.scalar(
                select(PeppolTransmission).where(PeppolTransmission.id == reserved.transmission_id)
            )
            assert still_there is not None
            assert still_there.status == TransmissionStatus.FAILED

    asyncio.run(_exercise())


async def test_ademico_send_with_nul_in_transmission_id_raises_send_uncertain(
    monkeypatch: pytest.MonkeyPatch, stand_in: AdemicoStandIn
) -> None:
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, json={"transmissionId": "tx-\x00-bad"})
            )
        ),
    )
    with pytest.raises(ademico.SendUncertainError):
        await ademico.send(xml="<Invoice/>", filename="faktura-1.xml")
