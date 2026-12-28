"""Wave 2 security, parser-hardening, locking, and integrity regression tests for domain-core."""

from __future__ import annotations

import gzip
import io
import json
import time
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.xmlwriter.prefill import _split_skjema_roots
from myntos.core.config import get_settings
from myntos.domain.bank import csv_import as bank_csv
from myntos.domain.bank import pain001
from myntos.domain.bank import pdf_import as bank_pdf
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.byraa.models import AmlKycCheck
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.service import list_documents
from myntos.domain.faktura.service.numbering import strip_document_prefix
from myntos.domain.firmakort import parsers as card_parsers
from myntos.domain.fravaer.models import InntektsmeldingDraft
from myntos.domain.hr import service as hr_service
from myntos.domain.hr.errors import HrContractStateError
from myntos.domain.hr.models import HrContractStatus
from myntos.domain.identity import erasure
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import opening_pdf
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.opening_pdf import InvalidOpeningPdfError
from myntos.domain.lonn.models import Employee
from myntos.domain.oppgjor.errors import UnsupportedSettlementFormatError
from myntos.domain.oppgjor.parsers import primitives as oppgjor_primitives
from myntos.domain.oppgjor.parsers.settlement_csv import parse_settlement_csv
from myntos.domain.reise import autopass
from myntos.domain.verdipapirer import _csv_parser as broker_csv
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError
from myntos.integrations import ademico, open_banking
from myntos.integrations.ztl import ZtlClient
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats import tripletex_csv


@pytest.fixture
async def db_session(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def _minimal_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 760 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [4 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >> endobj\n",
        b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode() + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


# --- Item 3: Gzip streaming decompression header stripping ----------------------------


async def test_ademico_and_ztl_handle_gzip_encoded_responses_without_double_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ubl_xml = b'<?xml version="1.0" encoding="UTF-8"?><Invoice><ID>2026-0001</ID></Invoice>'
    gz_ubl = gzip.compress(ubl_xml)

    def _ademico_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(
            200,
            content=gz_ubl,
            headers={
                "Content-Type": "application/xml",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(gz_ubl)),
            },
        )

    monkeypatch.setenv("ADEMICO_TOKEN", "env-token")
    monkeypatch.setenv("ADEMICO_CLIENT_ID", "cid")
    monkeypatch.setenv("ADEMICO_CLIENT_SECRET", "sec")
    monkeypatch.setenv("ADEMICO_OAUTH2_TOKEN_URL", "https://auth.example.test/oauth2/token")
    get_settings.cache_clear()
    monkeypatch.setattr(
        ademico,
        "_client",
        lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(_ademico_handler)),
    )
    assert await ademico.get_invoice_ubl("tx-123") == ubl_xml

    ztl_body = json.dumps({"status": "Active", "accounts": []}).encode()
    gz_ztl = gzip.compress(ztl_body)

    def _ztl_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=gz_ztl,
            headers={
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(gz_ztl)),
            },
        )

    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_CLIENT_ID", "zcid")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "zsec")
    get_settings.cache_clear()
    ztl = ZtlClient()
    monkeypatch.setattr(
        ztl,
        "_api_client",
        lambda base_url, timeout=None: httpx.AsyncClient(
            base_url=base_url, transport=httpx.MockTransport(_ztl_handler)
        ),
    )
    monkeypatch.setattr(ztl, "_get_access_token", AsyncMock(return_value="ztok"))
    resp, _, _ = await ztl._send_request(
        "GET", "/v2/consents/abc", action_nb="hente samtykke", max_bytes=1024 * 1024
    )
    assert resp.json() == {"status": "Active", "accounts": []}
    get_settings.cache_clear()


# --- Item 4: Greedy prefix stripping in numbering & KID -------------------------------


def test_unhyphenated_and_alphanumeric_prefixes_preserve_year_and_sequence_in_kid() -> None:
    assert strip_document_prefix("INV2026-0001") == "2026-0001"
    assert strip_document_prefix("INV2027-0001") == "2027-0001"
    assert strip_document_prefix("B2B10001", prefix="B2B1") == "0001"
    assert strip_document_prefix("B2B-2026-0042") == "2026-0042"

    aar_cfg = faktura_kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod10")
    kid_2026 = faktura_kid.for_document_number(
        "INV2026-0001", issue_date=date(2026, 5, 1), config=aar_cfg
    )
    kid_2027 = faktura_kid.for_document_number(
        "INV2027-0001", issue_date=date(2027, 5, 1), config=aar_cfg
    )
    plain_2026 = faktura_kid.for_document_number(
        "2026-0001", issue_date=date(2026, 5, 1), config=aar_cfg
    )
    assert kid_2026 == plain_2026
    assert kid_2026 != kid_2027

    dato_cfg = faktura_kid.KidConfig(kid_format="dato_faktura", kid_length=12, modulus="mod10")
    assert faktura_kid.for_document_number(
        "B2B10042", issue_date=date(2026, 5, 1), config=dato_cfg, prefix="B2B1"
    ) == faktura_kid.for_document_number("42", issue_date=date(2026, 5, 1), config=dato_cfg)


# --- Item 5: SEC-28 isolated child process for opening_pdf ----------------------------


async def test_opening_pdf_extracts_text_in_isolated_child_process() -> None:
    pdf_bytes = _minimal_pdf("Saldobalanse 31.12.2025 1920 Bankinnskudd 12 500,00")
    extracted, page_count = await opening_pdf.extract_pdf_text_isolated(pdf_bytes)
    assert page_count == 1
    assert "Saldobalanse" in extracted
    assert "1920" in extracted

    with pytest.raises(InvalidOpeningPdfError):
        await opening_pdf.extract_pdf_text_isolated(b"%PDF-1.7\nnot-valid-xref")


# --- Item 6 & 19 & 35: ReDoS linear-time bounds & parser hardening --------------------


def test_all_amount_and_xml_parsers_reject_oversized_whitespace_in_linear_time() -> None:
    pad_amount = "1" + (" " * 20_000) + "X"
    pad_pdf_line = "2026-01-15 " + (" " * 20_000) + "1 234,50"
    pad_xml = "<?xml " + (" " * 40_000)

    t0 = time.monotonic()
    with pytest.raises(ValueError):
        opening_pdf.parse_norwegian_amount(pad_amount)
    assert broker_csv._parse_dec(pad_amount) is None
    assert card_parsers.parse_decimal_amount(pad_amount) is None
    with pytest.raises(UnsupportedSettlementFormatError):
        oppgjor_primitives.parse_decimal(pad_amount, row_number=1, field="amount")
    assert autopass._parse_amount(pad_amount) is None
    assert bank_csv._parse_decimal(pad_amount) is None
    _prefix, tokens = bank_pdf._pop_right_tokens(pad_pdf_line, 0, prefer_comma=True)
    assert tokens and tokens[-1][0] == "1 234,50"
    with pytest.raises(InvalidAksjonaerDataError):
        _split_skjema_roots(pad_xml)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, f"Parser ReDoS regression: took {elapsed:.2f}s"


def test_verdipapirer_bank_pdf_and_tripletex_enforce_numeric_and_archive_bounds() -> None:
    # Item 19: verdipapirer exponent cap + truncated UTF-16 BOM -> domain error, not 500.
    assert broker_csv._parse_dec("1e30") is None
    assert broker_csv._parse_dec("99999999999999999999") is None
    with pytest.raises(InvalidOwnedSecurityError):
        broker_csv.parse_broker_csv(b"\xff\xfe\x41")

    # Item 35: bank PDF AI JSON rejects NaN/Infinity and extreme exponents.
    assert (
        bank_pdf._parse_ai_json(
            '{"currency":"NOK","opening_balance":NaN,"transactions":[]}',
            bank="DNB",
            acct=None,
            ccy_fb="NOK",
            page_count=1,
        )
        is None
    )
    assert bank_pdf._dec_value(Decimal("1e30")) is None

    # Item 19: Tripletex ZIP member-count cap & CSV row cap.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(tripletex_csv.MAX_ZIP_MEMBERS + 1):
            zf.writestr(f"f{i}.csv", "a;b\n1;2\n")
    raw_zip = buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        assert tripletex_csv.is_tripletex_dump_zip(zf) is False
    with pytest.raises(InvalidSaftFileError):
        tripletex_csv.parse_tripletex_zip(
            raw_zip, company_orgnr="910000004", company_name="Test AS"
        )
    with pytest.raises(InvalidSaftFileError):
        tripletex_csv._parse_dict_rows(b"a;b\n1;2\n3;4\n5;6\n", max_rows=2)


# --- Item 21: Rule 13 Open Banking capability helpers ---------------------------------


def test_open_banking_statement_format_capabilities() -> None:
    formats = open_banking.psd2_statement_formats()
    assert "ztl-v2" in formats
    assert open_banking.is_psd2_statement_format("ztl-v2") is True
    assert open_banking.is_psd2_statement_format("camt.053") is False
    assert open_banking.default_psd2_statement_format() == "ztl-v2"


# --- Item 35: Declarative ProviderSpec in oppgjor/parsers/settlement_csv.py -----------


def test_oppgjor_declarative_provider_specs_handle_rebates_split_fees_and_skips() -> None:
    stripe_csv = (
        "id,Type,Created (UTC),Available On (UTC),Amount,Fee,Net,Currency,Description\n"
        "txn_1,charge,2026-04-01,2026-04-03,1000.00,25.00,975.00,NOK,Order 1\n"
        "txn_2,refund,2026-04-02,2026-04-03,-200.00,-5.00,-195.00,NOK,Refund 1\n"
        "txn_3,payout,2026-04-03,2026-04-03,-780.00,0.00,-780.00,NOK,Payout\n"
    )
    res_stripe = parse_settlement_csv(stripe_csv)
    assert res_stripe.gross_sales == Decimal("1000.00")
    assert res_stripe.refunds == Decimal("200.00")
    assert res_stripe.fees == Decimal("20.00")
    assert res_stripe.net_payout == Decimal("780.00")
    assert res_stripe.discrepancy == Decimal("0.00")

    klarna_csv = (
        "sale_date;payout_date;type;amount;fixed_fee;variable_fee;currency;klarna_reference\n"
        "2026-04-01;2026-04-03;SALE;500,00;3,50;12,50;NOK;K-1\n"
    )
    res_klarna = parse_settlement_csv(klarna_csv)
    assert res_klarna.fees == Decimal("16.00")
    assert res_klarna.net_payout == Decimal("484.00")

    sumup_csv = (
        "Date;Transaction Code;Type;Status;Amount;Fee;Net;Currency\n"
        "2026-04-01;SU1;SALE;SUCCESSFUL;300,00;6,00;294,00;NOK\n"
        "2026-04-01;SU2;SALE;FAILED;999,00;0,00;999,00;NOK\n"
    )
    res_sumup = parse_settlement_csv(sumup_csv)
    assert res_sumup.gross_sales == Decimal("300.00")
    assert any("FAILED" in w for w in res_sumup.warnings)


# --- DB-backed regression tests (Items 18, 20, 34, 35) --------------------------------


async def _make_company_and_user(db: AsyncSession, suffix: str) -> tuple[Company, User]:
    user = User(
        email=f"wave2-{suffix}@example.no",
        full_name="Wave Two Tester",
        is_active=True,
    )
    org = Organization(name=f"Wave2 Org {suffix}", slug=f"wave2-org-{suffix}")
    db.add_all([user, org])
    await db.flush()
    company = Company(
        organization_id=org.id,
        name=f"Wave2 {suffix} AS",
        orgnr=f"91000{suffix[:4].ljust(4, '0')}",
        organisation_form="AS",
        country="NO",
    )
    db.add(company)
    await db.flush()
    return company, user


async def test_pain002_refuses_downgrading_terminal_item_statuses(
    db_session: AsyncSession,
) -> None:
    company, user = await _make_company_and_user(db_session, "1011")
    acct = CompanyBankAccount(
        company_id=company.id,
        account="12345678903",
        label="Driftskonto",
        is_primary=True,
    )
    db_session.add(acct)
    await db_session.flush()

    batch = PaymentBatch(
        company_id=company.id,
        source_bank_account_id=acct.id,
        batch_reference="BATCH-WAVE2-001",
        batch_kind=PaymentBatchKind.LEVERANDOR.value,
        status=PaymentBatchStatus.EKSPORTERT.value,
        execution_date=date(2026, 4, 15),
        currency="NOK",
        total_amount=Decimal("1000.00"),
        item_count=1,
        created_by_user_id=user.id,
    )
    batch.items = [
        PaymentBatchItem(
            company_id=company.id,
            end_to_end_id="E2E-WAVE2-1",
            item_kind="leverandorfaktura",
            creditor_name="Leverandør AS",
            creditor_account="12345678903",
            amount=Decimal("1000.00"),
            currency="NOK",
            status=PaymentItemStatus.AKSEPTERT.value,
        )
    ]
    db_session.add(batch)
    await db_session.flush()

    def _pain002(sts: str) -> bytes:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
            "<CstmrPmtStsRpt>"
            "<OrgnlGrpInfAndSts><OrgnlMsgId>BATCH-WAVE2-001</OrgnlMsgId>"
            f"<GrpSts>{sts}</GrpSts></OrgnlGrpInfAndSts>"
            "<OrgnlPmtInfAndSts><TxInfAndSts>"
            "<OrgnlEndToEndId>E2E-WAVE2-1</OrgnlEndToEndId>"
            f"<TxSts>{sts}</TxSts>"
            "</TxInfAndSts></OrgnlPmtInfAndSts>"
            "</CstmrPmtStsRpt></Document>"
        ).encode()

    settled = await pain001.apply_pain002_status_report(
        db_session, company=company, batch_id=batch.id, content=_pain002("ACSC")
    )
    assert settled.status == PaymentBatchStatus.BETALT.value
    assert settled.items[0].status == PaymentItemStatus.BETALT.value

    # Delayed/out-of-order intermediate status report must NOT downgrade BETALT -> AKSEPTERT.
    stale = await pain001.apply_pain002_status_report(
        db_session, company=company, batch_id=batch.id, content=_pain002("ACCP")
    )
    assert stale.status == PaymentBatchStatus.BETALT.value
    assert stale.items[0].status == PaymentItemStatus.BETALT.value


async def test_erasure_keeps_statutory_audit_trail_actor_fks_and_triggers_tombstone(
    db_session: AsyncSession,
) -> None:
    company, user = await _make_company_and_user(db_session, "2022")
    aml = AmlKycCheck(
        company_id=company.id,
        risk_level="lav",
        reviewed_by_user_id=user.id,
        reviewed_at=datetime.now(UTC),
        next_review_due=date(2027, 4, 1),
    )
    db_session.add(aml)
    emp = Employee(
        company_id=company.id,
        employee_number="1",
        full_name="Ansatt Test",
        fnr_encrypted=b"enc-test-1",
        fnr_hmac="hmac-test-1",
        fnr_masked="010190 *****",
    )
    db_session.add(emp)
    await db_session.flush()
    im = InntektsmeldingDraft(
        company_id=company.id,
        employee_id=emp.id,
        ytelse="sykepenger",
        status="sendt_nav",
        first_absence_day=date(2026, 3, 1),
        calculated_monthly_income=Decimal("50000.00"),
        submitted_by_user_id=user.id,
    )
    db_session.add(im)
    await db_session.flush()

    assert await erasure.is_named_by_records(db_session, user.id) is True
    await erasure.strip_personal_data(db_session, user)
    await db_session.flush()

    reloaded_aml = await db_session.scalar(select(AmlKycCheck).where(AmlKycCheck.id == aml.id))
    reloaded_im = await db_session.scalar(
        select(InntektsmeldingDraft).where(InntektsmeldingDraft.id == im.id)
    )
    assert reloaded_aml is not None and reloaded_aml.reviewed_by_user_id == user.id
    assert reloaded_im is not None and reloaded_im.submitted_by_user_id == user.id


async def test_hr_avsluttet_contract_without_signed_at_blocks_term_edits(
    db_session: AsyncSession,
) -> None:
    company, user = await _make_company_and_user(db_session, "3033")
    emp = Employee(
        company_id=company.id,
        employee_number="2",
        full_name="Kari Kontrakt",
        fnr_encrypted=b"enc-test-2",
        fnr_hmac="hmac-test-2",
        fnr_masked="020290 *****",
    )
    db_session.add(emp)
    await db_session.flush()

    contract = await hr_service.create_contract(
        db_session,
        company=company,
        employee_id=emp.id,
        user_id=user.id,
        contract_type="fast",
        title="Utvikler",
        start_date=date(2026, 1, 1),
        workplace="Oslo",
        weekly_hours=Decimal("37.50"),
        monthly_salary=Decimal("60000.00"),
    )
    # Mark terminated without setting signed_at (e.g. legacy or direct termination).
    contract.status = HrContractStatus.AVSLUTTET.value
    contract.signed_at = None
    await db_session.flush()

    with pytest.raises(HrContractStateError):
        await hr_service.update_contract(
            db_session,
            company=company,
            contract_id=contract.id,
            monthly_salary=Decimal("75000.00"),
            update_monthly_salary=True,
        )


async def test_faktura_search_escapes_sql_like_wildcards(
    db_session: AsyncSession,
) -> None:
    company, _ = await _make_company_and_user(db_session, "4044")
    doc_pct = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name="Acme 100% AS",
        seller_name=company.name,
    )
    doc_other = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name="Acme 1000 AS",
        seller_name=company.name,
    )
    db_session.add_all([doc_pct, doc_other])
    await db_session.flush()

    matches = await list_documents(db_session, company=company, search="100%")
    assert [doc.buyer_name for doc in matches] == ["Acme 100% AS"]
