"""Regression tests for Phase 2 backend integration & filing parser hardening."""

from __future__ import annotations

import gzip
import io
import json
import traceback
import zipfile
from collections.abc import AsyncIterator, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingDocument
from myntos.amelding.models import AmeldingSubmission
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.base import Base
from myntos.domain.bank.errors import OpenBankingRemoteError
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger.models import Company
from myntos.integrations import ademico, open_banking, ztl
from myntos.integrations.ademico.types import AdemicoUnavailableError
from myntos.integrations.altinn.instances import (
    AltinnInstanceError,
    AppInstanceClient,
    InstanceRef,
)
from myntos.integrations.skatteetaten import amelding, mva_lookup
from myntos.integrations.skatteetaten.amelding import a03_parser, a07_parser
from myntos.integrations.skatteetaten.client import SkatteetatenError, SkattemeldingClient
from myntos.integrations.ztl_service.webhooks import process_ztl_webhook_event
from myntos.saft import dump_export, intake, repatriation, xlsx_export
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.jobs.ledger_worker import _inspect_stored
from myntos.skattemelding.models import SkattemeldingFiling
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore


class _StubTokenProvider:
    async def get_access_token(
        self,
        scopes: Sequence[str],
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del scopes, consumer_org, systemuser_org, external_ref
        return "stub-token"


# --- 1. SAF-T META_PREFIX spoofing & bounded header readline / non-SAF-T cap ---


async def _single_chunk(data: bytes) -> AsyncIterator[bytes]:
    yield data


@pytest.mark.asyncio
async def test_saft_meta_header_always_emitted_and_unterminated_header_rejected(
    tmp_path: Path,
) -> None:
    # Even auto/None emits a trusted header so user payloads starting with
    # META_PREFIX can never spoof format/software hints.
    hdr = intake._meta_header("auto", None)
    assert hdr.startswith(intake.META_PREFIX)
    assert hdr.endswith(b"\n")
    parsed = json.loads(hdr[len(intake.META_PREFIX) : -1].decode("utf-8"))
    assert parsed == {"format": "auto", "software": None}

    # A working-store blob beginning with META_PREFIX and >4 KB without newline
    # fails fast without unbounded readline OOM.
    store = LocalWorkingStore(tmp_path / "working")
    raw_bad = intake.META_PREFIX + (b"x" * 10_000)
    stored_bad = await store.save(_single_chunk(gzip.compress(raw_bad)))

    with pytest.raises(InvalidSaftFileError):
        _inspect_stored(
            store,
            stored_bad.key,
            filename="evil.csv",
            company_orgnr="910000004",
            company_name="Test AS",
        )

    # Valid JSON that is not a dict is also cleanly rejected.
    stored_non_dict = await store.save(_single_chunk(gzip.compress(intake.META_PREFIX + b"[]\n")))
    with pytest.raises(InvalidSaftFileError):
        _inspect_stored(
            store,
            stored_non_dict.key,
            filename="evil.csv",
            company_orgnr="910000004",
            company_name="Test AS",
        )


@pytest.mark.asyncio
async def test_saft_gzipped_into_enforces_custom_max_bytes(tmp_path: Path) -> None:
    store = LocalWorkingStore(tmp_path / "working")
    with pytest.raises(InvalidSaftFileError):
        await intake._gzipped_into(
            store,
            io.BytesIO(b"A" * 2048),
            "big.csv",
            prefix=intake._meta_header("auto", None),
            max_bytes=1024,
        )


# --- 2. A07 XML/JSON recursion DoS & A03 nested avvik depth limit ---


def test_a07_and_a03_deep_nesting_raises_domain_error_not_recursion_error() -> None:
    deep_xml = (b"<a>" * 100) + b"x" + (b"</a>" * 100)
    with pytest.raises(amelding.SkatteetatenAmeldingError, match="dypt"):
        a07_parser.parse_a07_xml(deep_xml)

    deep_json = (b'{"a":' * 1500) + b"1" + (b"}" * 1500)
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        a07_parser.parse_a07_file(deep_json)

    nested_avvik: dict[str, Any] = {}
    cur = nested_avvik
    for _ in range(90):
        nxt: dict[str, Any] = {}
        cur["child"] = nxt
        cur = nxt
    with pytest.raises(amelding.SkatteetatenAmeldingError, match="dypt"):
        a03_parser._collect_nested_avvik(nested_avvik, [], set())


# --- 3. Skatteetaten client & mva_lookup path validation + no fnr cause leak ---


@pytest.mark.asyncio
async def test_skatteetaten_client_validates_paths_and_redacts_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = SkattemeldingClient(
        token_provider=_StubTokenProvider(),
        base_url="https://api.skatteetaten.test",
        app=AppInstanceClient("https://skd.apps.altinn.test/skd/formueinntekt-skattemelding-v2"),
    )

    for bad_job in ("abc?foo=1", "abc#frag", "abc\\def", "abc%2fdef", "a b", "a..b", ""):
        with pytest.raises(SkatteetatenError, match="invalid async validation job id"):
            await client.validate_async_status(job_id=bad_job)

    for bad_ident in ("910000004?x=1", "../910000004", "12345", "abcdefghi"):
        with pytest.raises(SkatteetatenError, match="identifikator"):
            await client.fetch(inntektsaar=2025, identifier=bad_ident)

    # Network error on an 11-digit ENK fnr URL must not chain raw httpx.HTTPError
    # containing the fnr in its exception message or traceback.
    enk_fnr = "12038549912"

    def fail_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed to reach {request.url}", request=request)

    monkeypatch.setattr(
        "myntos.integrations.skatteetaten.client._client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_transport)),
    )
    with pytest.raises(SkatteetatenError) as exc_info:
        await client.fetch(inntektsaar=2025, identifier=enk_fnr)

    assert exc_info.value.__cause__ is None
    formatted = "".join(traceback.format_exception(exc_info.value))
    assert enk_fnr not in formatted


@pytest.mark.asyncio
async def test_mva_lookup_validates_orgnr_and_parses_json_as_decimal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.test")
    for bad_orgnr in ("910000004?x=1", "../other", "12345"):
        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError, match="9-sifret"):
            await mva_lookup.fetch_mva_register_status("tok", orgnr=bad_orgnr, settings=cfg)
        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError, match="9-sifret"):
            await mva_lookup.fetch_mva_submission_status(
                "tok", orgnr=bad_orgnr, year=2025, settings=cfg
            )
        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError, match="9-sifret"):
            await mva_lookup.fetch_filed_mva_melding(
                "tok",
                orgnr=bad_orgnr,
                year=2025,
                termin=1,
                period_type="toMaaneder",
                settings=cfg,
            )

    # Monetary JSON parses directly to Decimal (and rejects NaN/Infinity).
    def nan_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"fastsattMerverdiavgift": NaN}',
            headers={"content-type": "application/json"},
            request=request,
        )

    monkeypatch.setattr(
        mva_lookup,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(nan_handler)),
    )
    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError):
        await mva_lookup.fetch_filed_mva_melding(
            "tok",
            orgnr="910000004",
            year=2025,
            termin=1,
            period_type="toMaaneder",
            settings=cfg,
        )

    captured_types: list[type] = []
    orig_parse = mva_lookup.melding._parse_filed_return_json

    def spy_parse(payload: Any, **kwargs: Any) -> mva_lookup.FiledMvaReturn:
        captured_types.append(type(payload["fastsattMerverdiavgift"]))
        return orig_parse(payload, **kwargs)

    monkeypatch.setattr(mva_lookup.melding, "_parse_filed_return_json", spy_parse)

    def dec_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"fastsattMerverdiavgift": 12345.67, "linjer": []}',
            headers={"content-type": "application/json"},
            request=request,
        )

    monkeypatch.setattr(
        mva_lookup,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(dec_handler)),
    )
    res = await mva_lookup.fetch_filed_mva_melding(
        "tok",
        orgnr="910000004",
        year=2025,
        termin=1,
        period_type="toMaaneder",
        settings=cfg,
    )
    assert res is not None
    assert res.fastsatt_merverdiavgift == Decimal("12345.67")
    assert captured_types == [Decimal]


# --- 4. ZTL Decimal JSON, per-loop lock, secret digest cache key, PDF cap ---


@pytest.mark.asyncio
async def test_ztl_decimal_json_secret_cache_key_and_pdf_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = ztl.ZtlClient()
    monkeypatch.setenv("ZTL_ENVIRONMENT", "production")
    monkeypatch.setenv("ZTL_CLIENT_ID", "cid-1")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "secret-v1")

    token_calls = 0

    def oidc_handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        token_calls += 1
        return httpx.Response(
            200,
            json={"access_token": f"tok-{token_calls}", "expires_in": 3600},
            request=request,
        )

    def api_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/progress-pdf"):
            return httpx.Response(200, content=b"%PDF-" + (b"0" * 512), request=request)
        if request.url.path.endswith("/nan"):
            return httpx.Response(200, content=b'{"amount": NaN}', request=request)
        return httpx.Response(200, content=b'{"amount": 99.95}', request=request)

    monkeypatch.setattr(
        client,
        "_oidc_client",
        lambda base: httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(oidc_handler)),
    )
    monkeypatch.setattr(
        client,
        "_api_client",
        lambda base: httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(api_handler)),
    )

    body, _ = await client._request("GET", "/api/v2/test", action_nb="test")
    assert isinstance(body["amount"], Decimal)
    assert body["amount"] == Decimal("99.95")
    assert token_calls == 1

    # Rotating client_secret must invalidate cached OAuth2 token.
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "secret-v2")
    await client._request("GET", "/api/v2/test", action_nb="test")
    assert token_calls == 2

    # Non-finite JSON constants are refused.
    with pytest.raises(OpenBankingRemoteError):
        await client._request("GET", "/api/v2/nan", action_nb="test")

    # Oversized progress-pdf stream is aborted past cap.
    monkeypatch.setattr("myntos.integrations.ztl.payments.MAX_PROGRESS_PDF_BYTES", 128)
    with pytest.raises(OpenBankingRemoteError, match="for stort"):
        await client.get_payment_progress_pdf("pay-123")


# --- 5. Open Banking retired legacy surface ---


def test_open_banking_retired_dead_symbols() -> None:
    assert not hasattr(open_banking, "register_provider")
    assert not hasattr(open_banking, "_BaseHttpOpenBankingProvider")
    provider = open_banking.get_provider("ztl")
    assert isinstance(provider, open_banking.ZtlOpenBankingProvider)
    assert [s.code for s in open_banking.list_provider_statuses()] == ["ztl", "aritma", "neonomics"]


# --- 6. Streamed byte caps in Altinn instances & Ademico UBL ---


@pytest.mark.asyncio
async def test_altinn_download_data_and_ademico_ubl_enforce_streaming_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def altinn_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"X" * 512, request=request)

    monkeypatch.setattr(
        "myntos.integrations.altinn.instances._client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(altinn_handler)),
    )
    app_client = AppInstanceClient("https://skd.apps.altinn.test/skd/app")
    ref = InstanceRef(party_id=12345, instance_guid="12345678-1234-1234-1234-1234567890ab")
    with pytest.raises(AltinnInstanceError, match="exceeded"):
        await app_client.download_data(ref, token="tok", element_id="el-1", max_bytes=128)

    # Ademico get_invoice_ubl aborts oversized responses while streaming.
    monkeypatch.setenv("ADEMICO_API_BASE_URL", "https://ademico.test")
    monkeypatch.setenv("ADEMICO_TOKEN", "env-tok")
    monkeypatch.setenv("ADEMICO_USER", "user")
    monkeypatch.setenv("ADEMICO_PASSWORD", "pass")
    monkeypatch.setenv("ADEMICO_CLIENT_ID", "")
    monkeypatch.setenv("ADEMICO_CLIENT_SECRET", "")
    get_settings.cache_clear()
    monkeypatch.setattr("myntos.domain.peppol.ubl_reader.MAX_UBL_XML_BYTES", 128)

    def ademico_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<Invoice>" + (b"a" * 512) + b"</Invoice>")

    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout: httpx.AsyncClient(
            timeout=timeout, transport=httpx.MockTransport(ademico_handler)
        ),
    )
    try:
        with pytest.raises(AdemicoUnavailableError, match="for stor"):
            await ademico.get_invoice_ubl("tx-oversized")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# --- 7. XLSX XML control/surrogate/nonchar stripping ---


def test_xlsx_sanitize_cell_text_strips_surrogates_and_nonchars() -> None:
    assert xlsx_export.sanitize_cell_text("abc\ud800def\ufffeghi\uffff\x00!") == "abcdefghi!"
    assert xlsx_export.sanitize_cell_text("=SUM(A1:A2)") == "'=SUM(A1:A2)"


# --- 8. ZTL webhooks ignore closed companies for PAYMENT_STATUS / PAYROLL_STATUS ---


@pytest.mark.asyncio
async def test_ztl_webhook_ignores_closed_company_payment_and_payroll(
    tmp_path: Path,
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ztl_wh.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            org = Organization(slug="test-org", name="Test Org")
            db.add(org)
            await db.flush()
            closed_company = Company(
                organization_id=org.id,
                name="Avsluttet AS",
                orgnr="910000012",
                closed_at=utc_now(),
            )
            db.add(closed_company)
            await db.flush()

            pay_instr = BankPaymentInstruction(
                company_id=closed_company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=BankPaymentKind.DOMESTIC.value,
                external_payment_id="ztl-pay-closed-1",
                end_to_end_id="pay-e2e-1",
                source_account="15062033158",
                creditor_name="Leverandør AS",
                creditor_account="15062033166",
                due_date=date(2026, 6, 1),
                status="PendingApproval",
                amount=Decimal("500.00"),
                currency="NOK",
            )
            payroll_instr = BankPaymentInstruction(
                company_id=closed_company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=BankPaymentKind.PAYROLL.value,
                external_payment_id="ztl-payroll-closed-1",
                end_to_end_id="payroll-e2e-1",
                source_account="15062033158",
                creditor_name="Ansatt Test",
                creditor_account="15062033174",
                due_date=date(2026, 6, 1),
                status="PendingApproval",
                amount=Decimal("25000.00"),
                currency="NOK",
                payroll_transactions_json=[{"endToEndId": "e2e-1", "status": "PendingApproval"}],
            )
            db.add_all([pay_instr, payroll_instr])
            await db.flush()

            res_pay = await process_ztl_webhook_event(
                db,
                payload={
                    "id": "evt-closed-pay-1",
                    "type": "PAYMENT_STATUS_CHANGED",
                    "data": {"paymentId": "ztl-pay-closed-1", "status": "Executed"},
                },
            )
            assert res_pay.updated is False
            refreshed_pay = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == pay_instr.id)
            )
            assert refreshed_pay is not None
            assert refreshed_pay.status == "PendingApproval"

            res_payroll = await process_ztl_webhook_event(
                db,
                payload={
                    "id": "evt-closed-payroll-1",
                    "type": "PAYROLL_STATUS_CHANGED",
                    "data": {
                        "payrollId": "ztl-payroll-closed-1",
                        "endToEndId": "e2e-1",
                        "status": "Executed",
                    },
                },
            )
            assert res_payroll.updated is False
            refreshed_pr = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == payroll_instr.id)
            )
            assert refreshed_pr is not None
            assert refreshed_pr.status == "PendingApproval"
    finally:
        await engine.dispose()


# --- 9. Repatriation & dump_export include_unmasked_fnr_filings=False ---


@pytest.mark.asyncio
async def test_repatriation_and_dump_omit_unmasked_fnr_filings_when_disabled(
    tmp_path: Path,
) -> None:
    storage = LocalDocumentStorage(tmp_path / "docs")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'repat.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            org = Organization(slug="enk-org", name="ENK Org")
            user = User(email="eier@example.no", full_name="Eier Test")
            db.add_all([org, user])
            await db.flush()
            company = Company(
                organization_id=org.id,
                name="Enkeltpersonsforetak Test",
                orgnr="910000020",
                organisation_form="ENK",
            )
            db.add(company)
            await db.flush()

            a02_key = await storage.save(
                content=b"<melding><fnr>12038549912</fnr></melding>",
                filename="a02.xml",
                content_type="application/xml",
            )
            a03_key = await storage.save(
                content=b'{"status":"godkjent"}',
                filename="a03.json",
                content_type="application/json",
            )
            rf_hoved_key = await storage.save(
                content=b"<hovedskjema/>",
                filename="hovedskjema.xml",
                content_type="application/xml",
            )
            rf_under_key = await storage.save(
                content=b"<underskjema><fnr>12038549912</fnr></underskjema>",
                filename="underskjema_1.xml",
                content_type="application/xml",
            )

            db.add(
                SkattemeldingFiling(
                    company_id=company.id,
                    year=2025,
                    status="sendt",
                    melding_id="melding-1",
                    partsnummer="123456",
                    content_hash="a" * 64,
                    answers="{}",
                    has_auditor=False,
                    aarsresultat=Decimal("100000.00"),
                    skattemessig_resultat=Decimal("100000.00"),
                    findings="[]",
                    validation_status="validert",
                    request_xml="<skattemelding><fnr>12038549912</fnr></skattemelding>",
                    validation_xml="<validering><fnr>12038549912</fnr></validering>",
                )
            )
            rf = AksjonaerFiling(
                company_id=company.id,
                year=2025,
                share_class_code="01",
                status="sendt",
                content_hash="d" * 64,
                idempotency_key="rf-idem-1",
                findings="[]",
                hovedskjema_xml="<hovedskjema/>",
            )
            db.add(rf)
            await db.flush()
            db.add_all(
                [
                    AksjonaerFilingDocument(
                        filing_id=rf.id,
                        document_type="hovedskjema",
                        filename="hovedskjema.xml",
                        content_type="application/xml",
                        byte_size=14,
                        sha256="b" * 64,
                        storage_key=rf_hoved_key,
                    ),
                    AksjonaerFilingDocument(
                        filing_id=rf.id,
                        document_type="underskjema_1",
                        filename="underskjema_1.xml",
                        content_type="application/xml",
                        byte_size=49,
                        sha256="c" * 64,
                        storage_key=rf_under_key,
                    ),
                ]
            )
            db.add(
                AmeldingSubmission(
                    company_id=company.id,
                    year=2025,
                    month=1,
                    period="2025-01",
                    idempotency_key="am-idem-1",
                    opplysningspliktig_orgnr="910000020",
                    virksomhet_orgnr="910000020",
                    status="godkjent",
                    a02_xml_storage_key=a02_key,
                    a03_storage_key=a03_key,
                )
            )
            await db.commit()
            company_id = company.id
            user_id = user.id

        async with sessions() as db:
            company_loaded = await db.get(Company, company_id)
            user_loaded = await db.get(User, user_id)
            assert company_loaded is not None
            assert user_loaded is not None

            # Default True includes raw-fnr filing XMLs.
            full_rep = await repatriation.build_complete_export(
                db, storage, company=company_loaded, exported_by=user_loaded
            )
            try:
                with zipfile.ZipFile(full_rep.spool) as zf:
                    full_names = set(zf.namelist())
            finally:
                full_rep.spool.close()
            assert any(n.endswith("/skattemelding.xml") for n in full_names)
            assert any("underskjema_1" in n for n in full_names)
            assert any(n.endswith("/a02.xml") for n in full_names)
            assert any(n.endswith("/a03.json") for n in full_names)

            # include_unmasked_fnr_filings=False omits ENK skattemelding, RF-1086 underskjema,
            # a02.xml, and a03.json (verbatim Skatteetaten feedback carries raw employee fnr).
            redacted_rep = await repatriation.build_complete_export(
                db,
                storage,
                company=company_loaded,
                exported_by=user_loaded,
                include_unmasked_fnr_filings=False,
            )
            try:
                with zipfile.ZipFile(redacted_rep.spool) as zf:
                    redacted_names = set(zf.namelist())
            finally:
                redacted_rep.spool.close()
            assert not any("/skattemelding/" in n for n in redacted_names)
            assert not any("underskjema_1" in n for n in redacted_names)
            assert not any(n.endswith("/a02.xml") for n in redacted_names)
            assert not any(n.endswith("/a03.json") for n in redacted_names)
            assert any(n.endswith("/hovedskjema.xml") for n in redacted_names)

            # Same guarantee for regnskap-dump v1.0.
            redacted_dump = await dump_export.build_regnskap_dump(
                db,
                storage,
                company=company_loaded,
                include_unmasked_fnr_filings=False,
            )
            try:
                with zipfile.ZipFile(redacted_dump.spool) as zf:
                    dump_names = set(zf.namelist())
            finally:
                redacted_dump.spool.close()
            assert not any(n.endswith("/skattemelding.xml") for n in dump_names)
            assert not any("underskjema_1" in n for n in dump_names)
            assert not any(n.endswith("/a02.xml") for n in dump_names)
            assert not any(n.endswith("/a03.json") for n in dump_names)
            assert any(n.endswith("/hovedskjema.xml") for n in dump_names)
    finally:
        await engine.dispose()
