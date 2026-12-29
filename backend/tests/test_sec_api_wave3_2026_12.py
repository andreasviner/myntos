"""Wave 3 security and clean-code regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
import inspect
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import (
    anlegg,
    arsoppgjor,
    bank_payments,
    bank_payments_schemas,
    landbruk_arsoppgjor,
    manuelt_bilag,
    parties,
    saft,
)
from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.api.v1._findings import FindingResponse, localize_findings
from myntos.api.v1.bank.helpers import _parse_csv_mapping_json, _parse_dimension_ids_form
from myntos.api.v1.bank.pdf_statements import _parse_transactions_override
from myntos.api.v1.open_banking_ztl import reset_entry_details_cooldown
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today
from myntos.core.config import get_settings
from myntos.core.i18n import _current_lang
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.ledger.dimensions import InvalidDimensionError
from myntos.integrations import open_banking
from myntos.main import create_app
from tests._fake_bank import FAKE_BANK, register_fake_bank
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    insert_skattemelding_validation_job,
    register,
    write,
)
from tests.test_cashflow_api import create_company
from tests.test_fravaer import FNR_YOUNG
from tests.test_ztl_partner_apis import PartnerFakeZtlServer
from tests.test_ztl_partner_apis import partner_ztl as partner_ztl
from tests.test_ztl_psd2 import _setup_ready_account

ORG_A = "910000012"
BANK_ACCT = "15062033158"
DEEP_JSON = "[" * 10_000 + "]" * 10_000


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _setup_as(client: TestClient, *, email: str) -> tuple[int, int]:
    session = register(client, email=email, full_name="Wave3 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave3 Sikkerhet AS")
    return org_id, int(company["id"])


def test_digit_bearing_prefix_kid_previews_strip_prefix(client: TestClient) -> None:
    """Item 7(b): digit-bearing non-hyphen prefixes (e.g. B2B1) never leak digits into KIDs."""
    _, cid = _setup_as(client, email="prefix-kid@example.no")
    today = oslo_today()

    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": BANK_ACCT,
            "label": "OCR driftskonto",
            "is_primary": True,
            "ocr_enabled": True,
            "ocr_kid_format": "faktura",
            "ocr_kid_modulus": "mod10",
        },
    )
    assert acct.status_code == 201, acct.text

    series_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "sequential",
            "prefix": "B2B1",
            "sequence_digits": 1,
            "next_number": 42,
        },
    )
    assert series_res.status_code == 200, series_res.text
    expected_kid = faktura_kid.preview_for_next(
        "B2B142",
        issue_date=today,
        config=faktura_kid.KidConfig(kid_format="faktura", kid_length=10, modulus="mod10"),
        prefix="B2B1",
    )
    leaked_kid = faktura_kid.preview_for_next(
        "B2B142",
        issue_date=today,
        config=faktura_kid.KidConfig(kid_format="faktura", kid_length=10, modulus="mod10"),
        prefix="",
    )
    assert expected_kid != leaked_kid
    assert series_res.json()["next_document_number"] == "B2B142"
    assert series_res.json()["next_payment_reference"] == expected_kid

    next_res = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer")
    assert next_res.status_code == 200, next_res.text
    assert next_res.json()["document_number"] == "B2B142"
    assert next_res.json()["payment_reference"] == expected_kid

    email_preview = client.get(f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel")
    assert email_preview.status_code == 200, email_preview.text
    assert expected_kid in email_preview.json()["text_body"]
    assert leaked_kid not in email_preview.json()["text_body"]

    pdf_preview = client.get(f"/api/v1/companies/{cid}/faktura/utseende/eksempel")
    assert pdf_preview.status_code == 200, pdf_preview.text
    assert pdf_preview.content.startswith(b"%PDF-")


def test_party_update_locks_recurring_invoices_in_deterministic_id_order(
    client: TestClient,
) -> None:
    """Item 9: parties.update_party orders FOR UPDATE locks by RecurringInvoice.id ASC."""
    source = inspect.getsource(parties.update_party)
    rec_start = source.index("select(RecurringInvoice)")
    plan_start = source.index("select(AutoPurringPlan)")
    rec_slice = source[rec_start:plan_start]
    assert ".order_by(RecurringInvoice.id.asc())" in rec_slice
    assert ".with_for_update()" in rec_slice
    assert rec_slice.index(".order_by(RecurringInvoice.id.asc())") < rec_slice.index(
        ".with_for_update()"
    )
    assert source.index("select(Company.id)") < rec_start < plan_start

    _, cid = _setup_as(client, email="party-lock@example.no")
    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": BANK_ACCT, "label": "Driftskonto", "is_primary": True},
    )
    assert acct.status_code == 201, acct.text
    setup_rec = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"email": "faktura@example.no", "complete_recurring_setup": True},
    )
    assert setup_rec.status_code == 200, setup_rec.text
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Opprinnelig AS", "orgnr": "910000020"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    for idx in (1, 2):
        rec = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json={
                "title": f"Abonnement {idx}",
                "party_id": party_id,
                "interval": "maanedlig",
                "next_issue_date": (oslo_today() + timedelta(days=5)).isoformat(),
                "lines": [
                    {
                        "description": "Fast tjeneste",
                        "quantity": "1",
                        "unit_price": "1000.00",
                        "tax_code": "3",
                    }
                ],
            },
        )
        assert rec.status_code == 201, rec.text

    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Oppdatert AS"},
    )
    assert patched.status_code == 200, patched.text

    recs = client.get(f"/api/v1/companies/{cid}/faste-fakturaer").json()
    assert len(recs) == 2
    assert all(r["party_name"] == "Kunde Oppdatert AS" for r in recs)


def test_deeply_nested_json_returns_4xx_never_500_across_api_v1(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 11: RecursionError on deeply nested JSON returns 400/422/JSON-RPC -32700, never 500."""
    _, cid = _setup_as(client, email="deep-json@example.no")

    def _raise_recursion(_raw: Any) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    with monkeypatch.context() as mp:
        mp.setattr("myntos.api.v1.client_errors.json.loads", _raise_recursion)
        r_err = client.post(
            "/api/v1/klientfeil",
            content=b"{}",
            headers={"Content-Type": "application/json", "Origin": TEST_ORIGIN},
        )
        assert r_err.status_code == 400, r_err.text

    r_agent = client.post(
        "/api/v1/agent/revoke",
        content=DEEP_JSON.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert r_agent.status_code == 422, r_agent.text

    r_reg = client.post(
        "/api/v1/oauth/register",
        content=DEEP_JSON.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert r_reg.status_code == 400, r_reg.text
    assert r_reg.json()["error"] == "invalid_client_metadata"

    r_tok = client.post(
        "/api/v1/oauth/token",
        content=DEEP_JSON.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert r_tok.status_code == 400, r_tok.text
    assert r_tok.json()["error"] == "invalid_request"

    r_mcp = client.post(
        "/api/v1/mcp",
        content=DEEP_JSON.encode("utf-8"),
        headers={"Content-Type": "application/json", **agent_header(client, cid, scopes=["read"])},
    )
    assert r_mcp.status_code == 200, r_mcp.text
    assert r_mcp.json()["error"]["code"] == -32700

    with pytest.raises(InvalidBankStatementError):
        _parse_transactions_override(DEEP_JSON)
    with pytest.raises(InvalidBankStatementError):
        _parse_csv_mapping_json(DEEP_JSON)
    with pytest.raises(InvalidDimensionError):
        _parse_dimension_ids_form(DEEP_JSON)


def test_skattemelding_async_job_get_is_readonly_and_post_oppdater_requires_send(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 12(a): GET validering-jobb is DB-only (KEY_READ); POST .../oppdater is key_send."""
    schema = create_app().openapi()["paths"]
    get_op = schema["/api/v1/companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}"][
        "get"
    ]
    post_op = schema[
        "/api/v1/companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}/oppdater"
    ]["post"]
    assert get_op.get("x-myntos-key-scope") == "read"
    assert not get_op.get("x-myntos-key-send")
    assert post_op.get("x-myntos-key-send") is True
    assert post_op.get("x-myntos-key-id-porten") is True

    _, cid = _setup_as(client, email="skatt-job@example.no")
    year = oslo_today().year - 1
    job_id = insert_skattemelding_validation_job(client, cid, year=year, status="running")

    def _boom() -> Any:
        raise AssertionError("GET validering-jobb must never call Skatteetaten")

    monkeypatch.setattr(skattemelding_api, "_client", _boom)

    read_headers = agent_header(client, cid, scopes=["read"])
    get_res = client.get(
        f"/api/v1/companies/{cid}/skattemelding/{year}/validering-jobb/{job_id}",
        headers=read_headers,
    )
    assert get_res.status_code == 200, get_res.text
    body = get_res.json()
    assert body["status"] == "running"
    assert body["poll_url"].endswith(f"/validering-jobb/{job_id}/oppdater")

    post_headers = agent_header(client, cid, scopes=["read", "write", "post"])
    post_res = client.post(
        f"/api/v1/companies/{cid}/skattemelding/{year}/validering-jobb/{job_id}/oppdater",
        headers=post_headers,
    )
    assert post_res.status_code == 202, post_res.text
    assert post_res.json()["code"] == "approval_pending"


def test_ztl_kvittering_pdf_get_does_not_mutate_ztl_request_id(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    """Item 12(b): GET .../kvittering.pdf never mutates instruction.last_ztl_request_id in DB."""
    _, cid = _setup_as(client, email="fx-pdf-ro@example.no")

    async def _seed_instruction() -> int:
        async with _sessions(client)() as db:
            row = BankPaymentInstruction(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=BankPaymentKind.CROSS_BORDER.value,
                external_payment_id="ztl-pay-fx-1",
                end_to_end_id="E2E-FX-1",
                source_account=BANK_ACCT,
                source_currency="NOK",
                status="Completed",
                creditor_name="Berlin GmbH",
                creditor_account="DE89370400440532013000",
                creditor_bic="COBADEFFXXX",
                creditor_country="DE",
                amount=Decimal("150.00"),
                currency="EUR",
                due_date=oslo_today(),
                remittance_type="cross_border",
                message="Invoice 88",
                purpose_code="SUPP",
                last_ztl_request_id="req-original-123",
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return int(row.id)

    instr_id = asyncio.run(_seed_instruction())

    res = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/kvittering.pdf"
    )
    assert res.status_code == 200, res.text
    assert res.content == partner_ztl.progress_pdf_bytes

    async def _read_request_id() -> str | None:
        async with _sessions(client)() as db:
            return await db.scalar(
                select(BankPaymentInstruction.last_ztl_request_id).where(
                    BankPaymentInstruction.id == instr_id
                )
            )

    assert asyncio.run(_read_request_id()) == "req-original-123"


def test_ztl_entry_details_get_is_db_only_and_post_oppdater_enforces_cooldown(
    client: TestClient, partner_ztl: PartnerFakeZtlServer
) -> None:
    """Item 12(c): GET .../detaljer is DB/archive-only; POST .../detaljer/oppdater has cooldown."""
    reset_entry_details_cooldown()
    _, cid = _setup_as(client, email="ztl-det-ro@example.no")
    reg_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": BANK_ACCT, "label": "Driftskonto", "is_primary": True},
    )
    assert reg_acct.status_code == 201, reg_acct.text
    _, acct_id = _setup_ready_account(client, partner_ztl, company_id=cid)

    # Before syncing, GET .../detaljer MUST NOT call ZTL live (returns 404).
    calls_before = list(partner_ztl.recorded_requests)
    r_missing = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
        "/transaksjoner/tx-104/detaljer"
    )
    assert r_missing.status_code == 404, r_missing.text
    assert partner_ztl.recorded_requests == calls_before

    # Sync transactions into DB + archived snapshot, then verify GET reads DB without ZTL calls.
    partner_ztl.entries = [
        {
            "transactionId": "tx-synced-1",
            "postedAmount": {"amount": "4500.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{oslo_today().isoformat()}T08:15:00Z",
            "valueDateTime": f"{oslo_today().isoformat()}T08:15:00Z",
            "purposeText": "Faktura 2026-104",
            "remittanceInformation": {
                "reference": "2026112512",
                "unstructured": "Innbetaling kunde AS",
            },
            "debtor": {"name": "Kunde AS", "bban": "12345678903"},
            "endToEndId": "E2E-SYNCED-1",
        }
    ]
    r_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_sync.status_code == 200, r_sync.text
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    assert lines
    synced_tx_id = lines[0]["bank_reference"]

    calls_after_sync = list(partner_ztl.recorded_requests)
    r_stored = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
        f"/transaksjoner/{synced_tx_id}/detaljer"
    )
    assert r_stored.status_code == 200, r_stored.text
    assert r_stored.json()["transaction_id"] == synced_tx_id
    assert partner_ztl.recorded_requests == calls_after_sync

    # POST .../detaljer/oppdater calls live ZTL once, then serves the 2nd call from 60s cooldown.
    refresh_url = (
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
        "/transaksjoner/tx-104/detaljer/oppdater"
    )
    r_live_1 = write(client, "POST", refresh_url)
    assert r_live_1.status_code == 200, r_live_1.text
    calls_after_first = len(partner_ztl.recorded_requests)

    r_live_2 = write(client, "POST", refresh_url)
    assert r_live_2.status_code == 200, r_live_2.text
    assert r_live_2.json()["transaction_id"] == "tx-104"
    assert len(partner_ztl.recorded_requests) == calls_after_first

    reset_entry_details_cooldown()


def test_koblinger_bank_sync_holds_ask_first_post_key_and_replays_on_approval(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 13: ask-first POST keys hold 202 on BankConnectorAdapter sync and succeed on replay."""
    register_fake_bank(monkeypatch)
    day = oslo_today()

    def _bank_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        if path == "/accounts":
            return httpx.Response(200, json=[{"number": BANK_ACCT}])
        if path == f"/{BANK_ACCT}/booked":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "BK-1",
                        "date": day.isoformat(),
                        "amount": "1500.00",
                        "text": "Kundebetaling",
                    }
                ],
            )
        return httpx.Response(200, json={"date": day.isoformat(), "booked": "1500.00"})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_bank_handler)),
    )

    _, cid = _setup_as(client, email="bank-ask-post@example.no")
    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": BANK_ACCT, "label": "Driftskonto", "is_primary": True},
    )
    assert acct.status_code == 201, acct.text

    conn_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={"provider": FAKE_BANK.manifest.slug, "credentials": {"api_key": "placeholder"}},
    )
    assert conn_res.status_code == 201, conn_res.text
    conn_id = int(conn_res.json()["connection"]["id"])
    sync_url = f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser"

    # Write-only key without post (direct or approval) is refused with 403 missing_scope.
    write_only = agent_header(client, cid, scopes=["read", "write"])
    r_denied = client.post(sync_url, json={}, headers=write_only)
    assert r_denied.status_code == 403, r_denied.text
    assert r_denied.json()["code"] == "missing_scope"

    # Ask-first POST key is held with 202 approval_pending, then succeeds on approval replay.
    ask_post = agent_header(client, cid, scopes=["read", "write"], approval_scopes=["post"])
    r_held = client.post(sync_url, json={}, headers=ask_post)
    assert r_held.status_code == 202, r_held.text
    assert r_held.json()["code"] == "approval_pending"
    approval_id = r_held.json()["approval_id"]

    r_approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert r_approved.status_code == 200, r_approved.text
    assert r_approved.json()["status"] == "done"
    assert r_approved.json()["result"]["connection_id"] == conn_id


def test_sql_backed_pagination_on_timer_produkter_firmakort_and_fravaer(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 15: all 5 list endpoints enforce bounded limit/offset (max 500) in SQL."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    _, cid = _setup_as(client, email="paginate-sql@example.no")
    today = oslo_today()

    # 1. Produkter
    for i in range(3):
        p = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/produkter",
            json={"name": f"Produkt {i}", "unit_price": "100.00"},
        )
        assert p.status_code == 201, p.text
    assert len(client.get(f"/api/v1/companies/{cid}/produkter?limit=2&offset=1").json()) == 2
    assert client.get(f"/api/v1/companies/{cid}/produkter?limit=501").status_code == 422

    # 2. Timer registreringer & viderefakturering
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"name": "Prosjekt Paginering", "default_hourly_rate": "1000.00"},
    )
    assert proj.status_code == 201, proj.text
    proj_id = int(proj.json()["id"])
    for i in range(3):
        te = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": proj_id,
                "worked_on": (today - timedelta(days=i)).isoformat(),
                "hours": "1.00",
                "activity": "Utvikling",
                "description": f"Arbeid {i}",
            },
        )
        assert te.status_code == 201, te.text
        re_exp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/viderefakturering",
            json={
                "project_id": proj_id,
                "description": f"Utlegg {i}",
                "cost_amount": "100.00",
            },
        )
        assert re_exp.status_code == 201, re_exp.text

    r_te = client.get(f"/api/v1/companies/{cid}/timer/registreringer?limit=2&offset=1")
    assert r_te.status_code == 200 and len(r_te.json()) == 2
    assert client.get(f"/api/v1/companies/{cid}/timer/registreringer?limit=501").status_code == 422

    r_re = client.get(f"/api/v1/companies/{cid}/timer/viderefakturering?limit=2&offset=1")
    assert r_re.status_code == 200 and len(r_re.json()) == 2
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/viderefakturering?limit=501").status_code == 422
    )

    # 3. Firmakort transaksjoner
    card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Eurocard Test",
            "last_four": "4821",
            "issuer": "eurocard",
            "holder_name": "Kari Leder",
        },
    )
    assert card.status_code == 201, card.text
    card_id = int(card.json()["id"])
    csv_payload = (
        "Eurocard Bedrift - Kontoutskrift\r\n"
        "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\r\n"
        "14.03.2026;SAS Airlines;Fly Oslo-Bergen;;NOK;1 250,00\r\n"
        "15.03.2026;Kaffebrenneriet;Kaffe møte;;NOK;45,00\r\n"
        "16.03.2026;OpenAI;ChatGPT Team;20,00;USD;220,50\r\n"
    ).encode("cp1252")
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("eurocard.csv", csv_payload, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    r_fk = client.get(f"/api/v1/companies/{cid}/firmakort/transaksjoner?limit=2&offset=1")
    assert r_fk.status_code == 200 and len(r_fk.json()["transactions"]) == 2
    assert (
        client.get(f"/api/v1/companies/{cid}/firmakort/transaksjoner?limit=501").status_code == 422
    )

    # 4. Fravær registreringer: paginated items with exact full-set pending/active_sick counts
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Ola Ansatt",
            "fnr": FNR_YOUNG,
            "email": "ola.ansatt@example.no",
        },
    )
    assert emp.status_code == 201, emp.text
    emp_id = int(emp.json()["id"])
    for kind, d_start, d_end in (
        ("egenmelding", today, today),
        ("ferie", today + timedelta(days=10), today + timedelta(days=12)),
        ("ferie", today + timedelta(days=20), today + timedelta(days=22)),
    ):
        ab = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/registreringer",
            json={
                "employee_id": emp_id,
                "kind": kind,
                "start_date": d_start.isoformat(),
                "end_date": d_end.isoformat(),
            },
        )
        assert ab.status_code == 201, ab.text

    r_fr = client.get(f"/api/v1/companies/{cid}/fravaer/registreringer?limit=1&offset=1")
    assert r_fr.status_code == 200, r_fr.text
    fr_body = r_fr.json()
    assert len(fr_body["items"]) == 1
    assert fr_body["pending_count"] == 3
    assert fr_body["active_sick_count"] == 1
    assert (
        client.get(f"/api/v1/companies/{cid}/fravaer/registreringer?limit=501").status_code == 422
    )


def test_open_banking_schemas_and_status_are_provider_agnostic(client: TestClient) -> None:
    """Item 21: bank_payments routes/schemas use open_banking registry, never hardcoded ztl."""
    assert not hasattr(bank_payments, "ztl")
    req = bank_payments_schemas.InitiateConsentRequest(redirect_uri="https://myntos.no/cb")
    assert req.provider == open_banking.default_provider_code()

    _, cid = _setup_as(client, email="ob-agnostic@example.no")
    status_res = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert status_res.status_code == 200, status_res.text
    assert status_res.json()["ztl_environment"] == open_banking.resolve_environment()

    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ukjent_leverandor",
            "redirect_uri": "https://myntos.no/cb",
        },
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "invalid_open_banking_request"


def test_shared_findings_helper_localizes_nb_and_en() -> None:
    """Item 27: all five audit-finding routers share myntos.api.v1._findings."""
    for mod in (anlegg, arsoppgjor, landbruk_arsoppgjor, manuelt_bilag, saft):
        assert mod.FindingResponse is FindingResponse

    sample = [Finding(severity=Severity.FEIL, code="test_code", message="Ubalansert bilag")]
    tok_nb = _current_lang.set("nb")
    try:
        nb_out = localize_findings(sample)
    finally:
        _current_lang.reset(tok_nb)
    assert nb_out == [
        FindingResponse(severity="feil", code="test_code", message="Ubalansert bilag")
    ]
    tok_en = _current_lang.set("en")
    try:
        en_out = localize_findings(sample)
    finally:
        _current_lang.reset(tok_en)
    assert len(en_out) == 1
    assert en_out[0].severity == "feil"
    assert en_out[0].code == "test_code"
