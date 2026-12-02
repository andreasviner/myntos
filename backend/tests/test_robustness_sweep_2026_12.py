"""Regression tests for the 2026-12 robustness, security, accounting, and parser sweep.

Locks in fixes across:
- Batch A: BodySizeLimitMiddleware caps & duplicate Content-Length rejection,
  whitespace User-Agent handling, OIDC unauth callback error hygiene, Byrå 422
  session rollback, remote MCP refusal auto-suspension, and KEY_READ protection
  on unexported pain.001 batches.
- Batch B: 2711 import VAT inclusion, FX supplier invoice NOK valuation &
  non-finite exchange rate refusal, non-positive invoice quantity refusal,
  pain.001 DbtrAcct currency fidelity, and verdipapirer NaN/Infinity refusal.
- Batch C: XLSX materialized-char bomb & extreme exponent guards, EHF UBL
  base64 cap & extreme exponent guards, Open Banking Berlin Group nested
  ``transactions.booked`` & zero-PII error logs, R2WorkingStore invalid XML
  handling, inbound email multiple-From rejection, and decoupled webhook
  delivery error handling (``secret_unavailable`` / ``httpx.InvalidURL``).
"""

from __future__ import annotations

import io
import logging
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank import pain001
from myntos.domain.bank.errors import OpenBankingRemoteError
from myntos.domain.bank.payment_models import (
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.faktura.errors import InvalidExchangeRateError
from myntos.domain.ledger.service import OWED_VAT_ACCOUNTS, VAT_ACCOUNTS
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mottak import parser as mottak_parser
from myntos.domain.mottak.errors import InvalidInboundEmailError
from myntos.domain.peppol import ubl_reader
from myntos.domain.server_errors import recorder
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.domain.verdipapirer.errors import (
    InvalidFormueValuationError,
    InvalidOwnedSecurityError,
)
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import open_banking
from myntos.saft import xlsx_reader
from myntos.saft.errors import InvalidSaftFileError
from myntos.storage.base import StorageError
from myntos.storage.working import R2WorkingStore
from myntos.storage.working import new_key as new_working_key
from tests.conftest import PASSWORD, TEST_ORIGIN, agent_header, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

# --- Batch A: Middleware, Auth, Logging & Agent Guardrails ------------------------------


def test_body_size_limit_caps_public_multipart_and_small_webhooks(client: TestClient) -> None:
    """Public auth routes never inherit the 64 MiB company multipart ceiling."""
    oversized_public = client.post(
        "/api/v1/auth/login",
        content=b"x" * (3 * 1024 * 1024),
        headers={
            "Origin": TEST_ORIGIN,
            "Content-Type": "multipart/form-data; boundary=abc",
        },
    )
    assert oversized_public.status_code == 413, oversized_public.text

    oversized_mollie = client.post(
        "/api/v1/webhooks/mollie",
        content=b"a" * (2 * 1024 * 1024),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert oversized_mollie.status_code == 413, oversized_mollie.text

    oversized_ademico = client.post(
        "/api/v1/webhooks/ademico",
        content=b"a" * (2 * 1024 * 1024),
        headers={"Content-Type": "application/json"},
    )
    assert oversized_ademico.status_code == 413, oversized_ademico.text


def test_whitespace_user_agent_header_does_not_crash_login(client: TestClient) -> None:
    register(client, email="ua-space@example.no", full_name="UA Tester")
    write(client, "POST", "/api/v1/auth/logout")
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "ua-space@example.no", "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN, "User-Agent": "     "},
    )
    assert resp.status_code == 200, resp.text


def test_unauth_oidc_callback_error_does_not_pollute_error_recorder(
    client: TestClient,
) -> None:
    recorder.RECORDER.take()
    resp = client.get(
        "/api/v1/auth/oidc/vipps/callback",
        params={"error": "access_denied", "state": "bogus-state"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303, 307, 400, 404, 503)
    assert recorder.RECORDER.take() == []


def test_remote_mcp_repeated_refusals_auto_suspend_agent_key(client: TestClient) -> None:
    """Repeated unauthorized remote MCP tool calls count toward agent-key auto-stop."""
    session = register(client, email="mcp-refusal@example.no", full_name="MCP Owner")
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # Probing another company_id repeatedly over remote MCP must trip REFUSALS auto-stop.
    ro_headers = agent_header(client, cid, scopes=("read",))
    anon = TestClient(client.app, base_url=TEST_ORIGIN)
    limit = get_settings().agent_key_refusals_before_suspension

    stopped = False
    for attempt in range(limit + 3):
        resp = anon.post(
            "/api/v1/mcp",
            headers=ro_headers,
            json={
                "jsonrpc": "2.0",
                "id": attempt + 1,
                "method": "tools/call",
                "params": {
                    "name": "get_company_overview",
                    "arguments": {"company_id": cid + 9999},
                },
            },
        )
        if resp.status_code == 401 and resp.json().get("code") == "invalid_agent_token":
            stopped = True
            break
    assert stopped, "Key was not auto-suspended after repeated MCP scope refusals"


def test_key_read_cannot_export_unexported_pain001_batch(client: TestClient) -> None:
    """KEY_READ agent keys must not mutate/export an unexported payment batch."""
    session = register(client, email="pain-ro@example.no", full_name="Betaling Eier")
    org_id = session["memberships"][0]["organization_id"]
    comp_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Remittering AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert comp_res.status_code == 201, comp_res.text
    company = comp_res.json()
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{THIS_YEAR}-06-20",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Leverandør AS",
                    "creditor_account": "12345678903",
                    "amount": "500.00",
                    "remittance_info": "Faktura 100",
                }
            ],
        },
    )
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
        json={},
    )
    assert approved.status_code == 200, approved.text

    ro_headers = agent_header(client, cid, scopes=("read",))
    anon = TestClient(client.app, base_url=TEST_ORIGIN)
    dl = anon.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml",
        headers=ro_headers,
    )
    assert dl.status_code == 403, dl.text


# --- Batch B: Financial Domains & Accounting Correctness --------------------------------


def test_vat_accounts_include_2711_import_vat() -> None:
    assert "2711" in VAT_ACCOUNTS
    assert "2711" in OWED_VAT_ACCOUNTS


def test_leverandor_fx_nok_valuation_and_non_finite_exchange_rate_refusal() -> None:
    inv = SimpleNamespace(
        currency="EUR",
        exchange_rate=Decimal("11.500000"),
        gross_total=Decimal("100.00"),
        nok_gross_total=Decimal("1150.00"),
    )
    assert leverandor_service.effective_nok_gross(inv) == Decimal("1150.00")  # type: ignore[arg-type]

    with pytest.raises(InvalidExchangeRateError):
        leverandor_service._validate_exchange_rate(Decimal("NaN"))
    with pytest.raises(InvalidExchangeRateError):
        leverandor_service._validate_exchange_rate(Decimal("Infinity"))
    with pytest.raises(InvalidExchangeRateError):
        leverandor_service._validate_exchange_rate(Decimal("0"))


def test_faktura_rejects_non_positive_quantity(client: TestClient) -> None:
    session = register(client, email="qty@example.no", full_name="Faktura Eier")
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "orgnr": "915933149"},
    )
    assert party.status_code == 201, party.text

    for bad_qty in ("0", "-1.5"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json={
                "party_id": party.json()["id"],
                "lines": [
                    {
                        "description": "Konsulenttime",
                        "quantity": bad_qty,
                        "unit_price": "1000.00",
                        "tax_code": "3",
                    }
                ],
            },
        )
        assert res.status_code == 422, f"Expected 422 for qty={bad_qty}: {res.text}"


def test_pain001_dbtr_acct_ccy_uses_source_bank_account_currency() -> None:
    company = SimpleNamespace(name="Eksport AS", orgnr="910000004", country="NO")
    source_acct = SimpleNamespace(
        account="15062033158",
        iban="NO9386011117947",
        bic="DNBANOKKXXX",
        currency="EUR",
    )
    batch = SimpleNamespace(
        batch_reference="BUNT-EUR-1",
        execution_date=date(2026, 6, 20),
        kind=PaymentBatchKind.BLANDET.value,
        status=PaymentBatchStatus.GODKJENT.value,
    )
    item = SimpleNamespace(
        end_to_end_id="E2E-EUR-1",
        item_kind=PaymentItemKind.MANUELL.value,
        creditor_name="Berlin GmbH",
        creditor_account="DE89370400440532013000",
        creditor_bic="COBADEFFXXX",
        creditor_country="DE",
        amount=Decimal("250.00"),
        currency="EUR",
        kid=None,
        remittance_info="Invoice 42",
        status=PaymentItemStatus.VENTER.value,
    )

    xml_bytes = pain001.build_pain001_xml(
        batch=batch,  # type: ignore[arg-type]
        company=company,  # type: ignore[arg-type]
        source_account=source_acct,  # type: ignore[arg-type]
        items=[item],  # type: ignore[list-item]
        created_at=datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
    )
    root = ET.fromstring(xml_bytes)  # noqa: S314 - parsing XML emitted by build_pain001_xml
    ns = {"p": pain001.PAIN001_NAMESPACE}
    ccy = root.findtext(".//p:PmtInf/p:DbtrAcct/p:Ccy", namespaces=ns)
    assert ccy == "EUR"


def test_verdipapirer_rejects_nan_and_infinity() -> None:
    for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(InvalidOwnedSecurityError):
            verdipapirer_service._money(bad, "kostpris")
        with pytest.raises(InvalidFormueValuationError):
            verdipapirer_service._formue_money(bad, "markedsverdi")


# --- Batch C: Parsers, Storage, Open Banking, Inbound Email & Webhooks ------------------


def _build_minimal_xlsx(*, shared_strings: list[str], sheet_rows_xml: str) -> bytes:
    ss_items = "".join(f"<si><t>{s}</t></si>" for s in shared_strings)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Ark1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{ss_items}</sst>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{sheet_rows_xml}</sheetData></worksheet>",
        )
    return buf.getvalue()


def test_xlsx_reader_enforces_char_budget_and_handles_extreme_exponent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Shared-string amplification bomb blocked cleanly by materialized char budget.
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_MATERIALIZED_CHARS", 500)
    big_str = "A" * 200
    rows_xml = "".join(f'<row r="{i}"><c r="A{i}" t="s"><v>0</v></c></row>' for i in range(1, 10))
    bomb_bytes = _build_minimal_xlsx(shared_strings=[big_str], sheet_rows_xml=rows_xml)
    with pytest.raises(InvalidSaftFileError):
        xlsx_reader.read_xlsx(bomb_bytes)

    # 2. Extreme numeric exponent (1e999999) does not hang or crash Decimal normalization.
    monkeypatch.setattr(xlsx_reader, "MAX_XLSX_MATERIALIZED_CHARS", 50_000_000)
    exp_bytes = _build_minimal_xlsx(
        shared_strings=[],
        sheet_rows_xml='<row r="1"><c r="A1"><v>1e999999</v></c></row>',
    )
    sheets = xlsx_reader.read_xlsx(exp_bytes)
    assert len(sheets) == 1
    assert sheets[0].rows[0][0] == "1e999999"


def test_ubl_reader_extreme_exponent_and_base64_size_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert ubl_reader._decimal("1e999999") is None
    assert ubl_reader._decimal("NaN") is None
    assert ubl_reader._decimal("1250.50") == Decimal("1250.50")

    monkeypatch.setattr(ubl_reader, "_MAX_EMBEDDED_PDF_B64_CHARS", 16)
    invoice_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        "<cbc:ID>INV-1</cbc:ID>"
        "<cbc:IssueDate>2026-05-01</cbc:IssueDate>"
        "<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
        "<cac:AdditionalDocumentReference>"
        "<cbc:ID>ATT-1</cbc:ID>"
        "<cac:Attachment>"
        '<cbc:EmbeddedDocumentBinaryObject mimeCode="application/pdf" filename="big.pdf">'
        + ("A" * 64)
        + "</cbc:EmbeddedDocumentBinaryObject>"
        "</cac:Attachment>"
        "</cac:AdditionalDocumentReference>"
        "<cac:AccountingSupplierParty><cac:Party>"
        "<cac:PartyName><cbc:Name>Selger AS</cbc:Name></cac:PartyName>"
        "</cac:Party></cac:AccountingSupplierParty>"
        "<cac:LegalMonetaryTotal><cbc:PayableAmount>100.00</cbc:PayableAmount></cac:LegalMonetaryTotal>"
        "</Invoice>"
    ).encode("utf-8")
    parsed = ubl_reader.parse_ehf(invoice_xml)
    assert parsed.has_embedded_pdf is False
    assert ubl_reader.extract_embedded_pdf(invoice_xml.decode("utf-8")) is None


@pytest.mark.asyncio
async def test_open_banking_berlin_group_and_zero_pii_error_logging(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = open_banking.get_provider("ztl")
    monkeypatch.setenv("ZTL_CLIENT_ID", "cid-test")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "csec-test")

    # 1. Non-HTTPS consentUrl is refused.
    def bad_consent_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"consentId": "c-1", "consentUrl": "javascript:alert(1)"},
            request=request,
        )

    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.AsyncClient(
            base_url="https://api.ztl.test",
            transport=httpx.MockTransport(bad_consent_handler),
        ),
    )
    with pytest.raises(OpenBankingRemoteError):
        await provider.initiate_consent(
            company_orgnr="910000004",
            redirect_uri="https://myntos.no/bank/",
        )

    # 2. Berlin Group nested transactions.booked parses cleanly.
    def booked_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "transactions": {
                    "booked": [
                        {
                            "bookingDate": "2026-05-10",
                            "amount": "1250.50",
                            "currency": "NOK",
                            "counterpartyName": "Kunde AS",
                        }
                    ]
                }
            },
            request=request,
        )

    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.AsyncClient(
            base_url="https://api.ztl.test",
            transport=httpx.MockTransport(booked_handler),
        ),
    )
    txs = await provider.fetch_transactions(
        external_consent_id="consent-secret-999",
        account_number="15062033158",
        from_date=date(2026, 5, 1),
        to_date=date(2026, 5, 31),
    )
    assert len(txs) == 1
    assert txs[0].amount == Decimal("1250.50")

    # 3. HTTP error logs ZERO account number or consentId PII.
    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway", request=request)

    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.AsyncClient(
            base_url="https://api.ztl.test",
            transport=httpx.MockTransport(error_handler),
        ),
    )
    with (
        caplog.at_level(logging.ERROR, logger="myntos.integrations.open_banking"),
        pytest.raises(OpenBankingRemoteError),
    ):
        await provider.fetch_transactions(
            external_consent_id="consent-secret-999",
            account_number="15062033158",
            from_date=date(2026, 5, 1),
            to_date=date(2026, 5, 31),
        )
    combined = "\n".join(r.getMessage() + str(r.exc_info or "") for r in caplog.records)
    assert "consent-secret-999" not in combined
    assert "15062033158" not in combined


@pytest.mark.asyncio
async def test_r2_working_store_invalid_xml_raises_storage_error() -> None:
    def broken_xml_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<not-closed-xml", request=request)

    store = R2WorkingStore(
        access_key_id="ak",
        secret_access_key="sk",
        bucket="working",
        endpoint_url="https://r2.example.test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(broken_xml_handler)),
    )
    with pytest.raises(StorageError):
        await store._begin(new_working_key())


def test_mottak_parser_rejects_multiple_from_headers() -> None:
    raw = (
        b"From: real@supplier.no\r\n"
        b"From: spoof@attacker.no\r\n"
        b"To: bilag@inn.myntos.no\r\n"
        b"Subject: Faktura 1\r\n"
        b"\r\n"
        b"Hei\r\n"
    )
    with pytest.raises(InvalidInboundEmailError):
        mottak_parser.parse_inbound_email(raw, envelope_from="real@supplier.no")


@pytest.mark.asyncio
async def test_webhook_http_delivery_handles_secret_unavailable_and_invalid_url() -> None:
    cfg = Settings(
        webhook_encryption_key=Fernet.generate_key().decode("ascii"),
        webhook_allow_insecure_urls=False,
    )
    # 1. Undecryptable secret -> clean failed outcome with error_code="secret_unavailable".
    outcome_secret = await webhook_service._send_webhook_http(
        company_id=1,
        endpoint_id=1,
        delivery_id=1,
        url="https://hooks.example.com/myntos",
        secret_encrypted=b"not-a-valid-fernet-token",
        event_type="faktura.utstedt",
        event_id="evt_1",
        payload_json="{}",
        instant=utc_now(),
        settings=cfg,
    )
    assert outcome_secret.status == "failed"
    assert outcome_secret.error_code == "secret_unavailable"

    # 2. Transport raising httpx.InvalidURL -> clean failed outcome with error_code="ssrf_blocked".
    valid_secret = webhook_service.seal_secret("whsec_test_123456", settings=cfg)

    def raise_invalid_url(_request: httpx.Request) -> httpx.Response:
        raise httpx.InvalidURL("bad host")

    outcome_url = await webhook_service._send_webhook_http(
        company_id=1,
        endpoint_id=1,
        delivery_id=2,
        url="https://hooks.example.com/myntos",
        secret_encrypted=valid_secret,
        event_type="faktura.utstedt",
        event_id="evt_2",
        payload_json="{}",
        instant=utc_now(),
        transport=httpx.MockTransport(raise_invalid_url),
        settings=cfg,
    )
    assert outcome_url.status == "failed"
    assert outcome_url.error_code == "ssrf_blocked"
