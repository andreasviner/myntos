"""Regression tests for Pass 1 audit of ``be-bank-payments-pain``.

Covers:
1. Decimal bounds & whole-øre validation on pain.001 API schemas and domain builders
   (rejects NaN, ±Infinity, extreme exponents like 1e30/1e1000, negative/zero, sub-øre).
2. Non-ASCII Unicode digit rejection in KID validation (superscript crash & Arabic bypass).
3. Globally unique ``InstrId`` across multiple ``PmtInf`` blocks for long/test batch refs.
4. ISO 20022 XML sanitization, Norwegian IBAN mod-97 verification, mixed-currency &
   duplicate ``EndToEndId`` rejection, and foreign-IBAN payroll creditor country.
5. ``pain.002`` state machine integrity: refuses ``GODKJENT`` batches, prevents flipping
   terminal ``BETALT <-> AVVIST`` (preserving duplicate-payment guards), rejects unmatched
   ``TxInfAndSts`` reports, and aggregates conflicting multi-block ``PmtInfSts``.
6. Channel-switch RBAC (``confirm_channel_switch=true`` requires ``organization:manage``),
   refusing ``pain.001`` export on already-``BETALT`` PSD2-only batches, and re-checking
   reversed/settled bills & reversed payroll runs on ``GODKJENT -> EKSPORTERT``.
7. Cross-format Norwegian IBAN vs BBAN duplicate payroll detection & ASCII normalization.
8. Liquidity overdue MVA lookback across year boundary (2024 Termin 6 due 2025-02-10
   visible on 2026-02-01 within the 365-day overdue window).
"""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank import pain001, pain001_guards, pain001_xml
from myntos.domain.bank.errors import (
    InvalidPaymentBatchError,
    PaymentBatchStateError,
)
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.likviditet import service as likviditet_service
from myntos.domain.likviditet.service.balances import _normalize_bank_account_no
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunLine, PayrollRunStatus
from tests.conftest import join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_bank_payments import (
    CREDITOR_ACCOUNT_A,
    ORGNR_A,
    SUPPLIER_ORGNR,
    _build_pain002,
    _create_company,
)
from tests.test_cashflow_api import record

VALID_NO_IBAN = "NO9386011117947"
VALID_NO_BBAN = "86011117947"
CORRUPT_NO_IBAN = "NO0086011117947"
VALID_SE_IBAN = "SE4550000000058398257466"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


# --- 1. Decimal validation & non-ASCII KID guards ------------------------------------


@pytest.mark.parametrize(
    "bad_amount",
    ["0", "-10.00", "10.005", "0.001", "1e30", "1e1000", "NaN", "Infinity", "-Infinity"],
)
def test_api_rejects_bad_decimal_amounts_with_422_never_500(
    client: TestClient, bad_amount: str
) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Decimal Guard AS",
        session=register(client, "dec-guard@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-10",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_ACCOUNT_A,
                    "amount": bad_amount,
                }
            ],
        },
    )
    assert resp.status_code == 422, (bad_amount, resp.status_code, resp.text)


@pytest.mark.parametrize(
    "bad_value",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("0.00"),
        Decimal("-1.00"),
        Decimal("0.001"),
        Decimal("10.005"),
        Decimal("1e30"),
        Decimal("1e1000"),
        Decimal("1000000000000.00"),
    ],
)
def test_domain_validate_payment_amount_rejects_unsafe_decimals(bad_value: Decimal) -> None:
    with pytest.raises(InvalidPaymentBatchError):
        pain001_xml.validate_payment_amount(bad_value)


def test_domain_validate_payment_amount_accepts_whole_ore_variants() -> None:
    assert pain001_xml.validate_payment_amount(Decimal("100")) == Decimal("100.00")
    assert pain001_xml.validate_payment_amount(Decimal("100.5")) == Decimal("100.50")
    assert pain001_xml.validate_payment_amount(Decimal("100.500")) == Decimal("100.50")
    assert pain001_xml.validate_payment_amount(pain001_xml.MAX_PAYMENT_AMOUNT) == (
        pain001_xml.MAX_PAYMENT_AMOUNT
    )


@pytest.mark.parametrize(
    "bad_kid",
    [
        "\u00b2\u00b2",
        "\u0662\u0660\u0662\u0666\u0660\u0663\u0660\u0665\u0661\u0660\u06600",
        "\u0662\u0660\u0662\u0666\u0660\u0663\u0660\u0665\u0661\u0660\u0660\u0660",
    ],
)
def test_unicode_digit_kid_rejected_without_500_on_api_and_xml(
    client: TestClient, bad_kid: str
) -> None:
    assert pain001_xml.is_valid_ascii_kid(bad_kid) is False

    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="KID Guard AS",
        session=register(client, f"kid-{abs(hash(bad_kid))}@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-10",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten",
                    "creditor_account": pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    "amount": "500.00",
                    "kid": bad_kid,
                }
            ],
        },
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_payment_batch"


def test_supplier_invoice_with_superscript_payment_reference_falls_back_to_ustrd(
    client: TestClient,
) -> None:
    """A superscript payment_reference must not crash create_payment_batch with ValueError 500."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Sup Ref Guard AS",
        session=register(client, "sup-ref-guard@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Unicode Ref AS",
            "orgnr": SUPPLIER_ORGNR,
        },
    )
    assert sup.status_code == 201, sup.text
    bill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup.json()["id"],
            "invoice_number": "UNI-1",
            "invoice_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-20",
            "payment_reference": "²²",
            "supplier_bank_account": CREDITOR_ACCOUNT_A,
            "description": "Kontorrekvisita",
            "lines": [{"type_code": "kontorrekvisita", "gross_amount": "500.00"}],
        },
    )
    assert bill.status_code == 201, bill.text

    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-20",
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill.json()["id"]],
        },
    )
    assert batch.status_code == 201, batch.text
    item = batch.json()["items"][0]
    assert item["kid"] is None
    assert item["remittance_info"] == "²²"


# --- 2. ISO 20022 pain.001 XML hardening & InstrId uniqueness ------------------------


def test_build_pain001_xml_unique_instr_id_across_blocks_for_long_test_batch_ref() -> None:
    """29-char TEST-MYNTOS refs must keep distinct InstrIds across SALA/TAXS PmtInf blocks."""
    company = SimpleNamespace(name="Test\nBedrift\x00 AS", orgnr="910000004", country="NO")
    source_acct = SimpleNamespace(
        account=ACCOUNT,
        account_kind="norsk_bank",
        iban=None,
        bic="DNBANOKKXXX",
        currency="NOK",
    )
    batch = SimpleNamespace(
        batch_reference="TEST-MYNTOS-20260325-A1B2C3D4",  # 29 chars
        execution_date=date(2026, 3, 25),
    )
    items = [
        SimpleNamespace(
            end_to_end_id="LONN-2026-03-1-0001",
            item_kind=PaymentItemKind.NETTOLONN.value,
            creditor_name="Kari\r\nAnsatt\x07",
            creditor_account=CREDITOR_ACCOUNT_A,
            creditor_bic=None,
            creditor_country="NO",
            amount=Decimal("20000.00"),
            currency="NOK",
            kid=None,
            remittance_info="\x00\x01   ",  # becomes empty -> must omit RmtInf
        ),
        SimpleNamespace(
            end_to_end_id="SKATT-2026-03-0002",
            item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
            creditor_name="Skatteetaten",
            creditor_account=pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
            creditor_bic=None,
            creditor_country="NO",
            amount=Decimal("8000.00"),
            currency="NOK",
            kid=None,
            remittance_info="Forskuddstrekk\n2026-03",
        ),
    ]

    xml_bytes = pain001_xml.build_pain001_xml(
        batch=batch,  # type: ignore[arg-type]
        company=company,  # type: ignore[arg-type]
        source_account=source_acct,  # type: ignore[arg-type]
        items=items,  # type: ignore[arg-type]
        created_at=datetime(2026, 3, 20, 10, 0, tzinfo=UTC),
    )
    root = ET.fromstring(xml_bytes)  # noqa: S314
    ns = {"p": pain001_xml.PAIN001_NAMESPACE}

    instr_ids = [el.text for el in root.findall(".//p:PmtId/p:InstrId", ns)]
    assert len(instr_ids) == 2
    assert len(set(instr_ids)) == 2, f"Duplicate InstrIds across blocks: {instr_ids}"
    assert all(i is not None and len(i) <= 35 for i in instr_ids)

    # Whitespace/control chars sanitized and empty Ustrd omitted.
    assert root.findtext(".//p:GrpHdr/p:InitgPty/p:Nm", namespaces=ns) == "Test Bedrift AS"
    txs = root.findall(".//p:CdtTrfTxInf", ns)
    assert txs[0].findtext(".//p:Cdtr/p:Nm", namespaces=ns) == "Kari Ansatt"
    assert txs[0].find(".//p:RmtInf", ns) is None
    assert txs[1].findtext(".//p:RmtInf/p:Ustrd", namespaces=ns) == "Forskuddstrekk 2026-03"


def test_validate_creditor_account_rejects_corrupted_norwegian_iban_check_digits() -> None:
    assert pain001_xml.validate_creditor_account(VALID_NO_IBAN, country="NO") == (
        VALID_NO_BBAN,
        False,
    )
    with pytest.raises(InvalidPaymentBatchError, match="mod-97"):
        pain001_xml.validate_creditor_account(CORRUPT_NO_IBAN, country="NO")


def test_build_pain001_xml_rejects_mixed_currency_dup_e2e_and_bad_kid() -> None:
    company = SimpleNamespace(name="Ok AS", orgnr="910000004", country="NO")
    source_acct = SimpleNamespace(
        account=ACCOUNT, account_kind="norsk_bank", iban=None, bic=None, currency="NOK"
    )
    batch = SimpleNamespace(
        batch_reference="MYNTOS-20260325-0001", execution_date=date(2026, 3, 25)
    )

    def _item(**overrides: Any) -> SimpleNamespace:
        base: dict[str, Any] = {
            "end_to_end_id": "E2E-1",
            "item_kind": PaymentItemKind.MANUELL.value,
            "creditor_name": "Leverandør AS",
            "creditor_account": CREDITOR_ACCOUNT_A,
            "creditor_bic": None,
            "creditor_country": "NO",
            "amount": Decimal("100.00"),
            "currency": "NOK",
            "kid": None,
            "remittance_info": "Test",
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    # Mixed currencies
    mixed_items: Any = [
        _item(end_to_end_id="E1", currency="NOK"),
        _item(end_to_end_id="E2", currency="EUR"),
    ]
    with pytest.raises(InvalidPaymentBatchError, match="samme valuta"):
        pain001_xml.build_pain001_xml(
            batch=batch,  # type: ignore[arg-type]
            company=company,  # type: ignore[arg-type]
            source_account=source_acct,  # type: ignore[arg-type]
            items=mixed_items,
        )

    # Duplicate EndToEndId
    with pytest.raises(InvalidPaymentBatchError, match="EndToEndId"):
        pain001_xml.build_pain001_xml(
            batch=batch,  # type: ignore[arg-type]
            company=company,  # type: ignore[arg-type]
            source_account=source_acct,  # type: ignore[arg-type]
            items=[_item(end_to_end_id="DUP"), _item(end_to_end_id="DUP")],  # type: ignore[list-item]
        )

    # Non-ASCII / invalid KID directly on item
    with pytest.raises(InvalidPaymentBatchError, match="KID"):
        pain001_xml.build_pain001_xml(
            batch=batch,  # type: ignore[arg-type]
            company=company,  # type: ignore[arg-type]
            source_account=source_acct,  # type: ignore[arg-type]
            items=[_item(kid="²²")],  # type: ignore[list-item]
        )


def test_payroll_foreign_iban_sets_matching_creditor_country(client: TestClient) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="SE Lønn AS",
        session=register(client, "se-lonn@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    async def _seed_run() -> int:
        async with _sessions(client)() as db:
            run = PayrollRun(
                company_id=cid,
                year=YEAR,
                month=4,
                period=f"{YEAR}-04",
                payday=date(YEAR, 4, 25),
                status=PayrollRunStatus.BOKFORT.value,
                total_gross=Decimal("40000.00"),
                total_forskuddstrekk=Decimal("0.00"),
                total_net=Decimal("40000.00"),
            )
            db.add(run)
            await db.flush()
            emp = Employee(
                company_id=cid,
                full_name="Sven\nSvensson",
                bank_account=VALID_SE_IBAN,
                fnr_encrypted=b"enc",
                fnr_hmac=f"se-emp-{cid}",
                fnr_masked="010190 *****",
                country_code="SE",
            )
            db.add(emp)
            await db.flush()
            db.add(
                PayrollRunLine(
                    company_id=cid,
                    payroll_run_id=run.id,
                    employee_id=emp.id,
                    employee_name=emp.full_name,
                    skattekort_type="prosentkort",
                    gross_salary=Decimal("40000.00"),
                    forskuddstrekk=Decimal("0.00"),
                    net_pay=Decimal("40000.00"),
                )
            )
            await db.commit()
            return run.id

    run_id = asyncio.run(_seed_run())
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-25",
            "require_two_person_approval": False,
            "payroll_run_id": run_id,
            "include_forskuddstrekk": False,
        },
    )
    assert resp.status_code == 201, resp.text
    item = resp.json()["items"][0]
    assert item["creditor_account"] == VALID_SE_IBAN
    assert item["creditor_country"] == "SE"
    assert item["creditor_name"] == "Sven Svensson"


# --- 3. pain.002 state machine & duplicate-guard protection --------------------------


def test_pain002_refuses_godkjent_unmatched_tx_and_terminal_flips(client: TestClient) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Pain002 State AS",
        session=register(client, "p002-state@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Tilstand Lev AS", "orgnr": SUPPLIER_ORGNR},
    )
    assert sup.status_code == 201
    bill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup.json()["id"],
            "invoice_number": "STATE-1",
            "invoice_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-25",
            "supplier_bank_account": CREDITOR_ACCOUNT_A,
            "description": "Tjeneste",
            "lines": [{"type_code": "kontorrekvisita", "gross_amount": "1500.00"}],
        },
    )
    assert bill.status_code == 201
    bill_id = bill.json()["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-25",
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_id],
        },
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    batch_id = batch["id"]
    e2e = batch["items"][0]["end_to_end_id"]

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
        ).status_code
        == 200
    )

    # 1. Uploading pain.002 while still GODKJENT (not yet exported) is refused with 409.
    premature_xml = _build_pain002(
        original_msg_id=batch["batch_reference"],
        group_status="ACSC",
        tx_statuses=[(e2e, "ACSC", None, None)],
    )
    premature = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("premature.xml", premature_xml, "application/xml")},
    )
    assert premature.status_code == 409, premature.text
    assert premature.json()["code"] == "payment_batch_state"

    # Export batch -> EKSPORTERT.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
        ).status_code
        == 200
    )

    # 2. Unmatched TxInfAndSts (no OrgnlMsgId, wrong OrgnlEndToEndId) must return 422,
    #    NOT fall through to GrpSts and corrupt this batch.
    unmatched_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        b"<CstmrPmtStsRpt>"
        b"<OrgnlGrpInfAndSts><GrpSts>RJCT</GrpSts></OrgnlGrpInfAndSts>"
        b"<OrgnlPmtInfAndSts><TxInfAndSts>"
        b"<OrgnlEndToEndId>COMPLETELY-OTHER-E2E</OrgnlEndToEndId>"
        b"<TxSts>RJCT</TxSts>"
        b"</TxInfAndSts></OrgnlPmtInfAndSts>"
        b"</CstmrPmtStsRpt></Document>"
    )
    unmatched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("other.xml", unmatched_xml, "application/xml")},
    )
    assert unmatched.status_code == 422, unmatched.text
    assert unmatched.json()["code"] == "invalid_pain002"

    # 3. Settle batch -> BETALT.
    settled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("acsc.xml", premature_xml, "application/xml")},
    )
    assert settled.status_code == 200, settled.text
    assert settled.json()["status"] == "betalt"
    assert settled.json()["pain002_status"] == "ACSC"

    # 4. Crafted RJCT pain.002 must NEVER flip BETALT -> AVVIST or overwrite pain002_status!
    rjct_xml = _build_pain002(
        original_msg_id=batch["batch_reference"],
        group_status="RJCT",
        tx_statuses=[(e2e, "RJCT", "AM04", "Spoofed rejection")],
    )
    after_rjct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("rjct.xml", rjct_xml, "application/xml")},
    )
    assert after_rjct.status_code == 200, after_rjct.text
    assert after_rjct.json()["status"] == "betalt"
    assert after_rjct.json()["items"][0]["status"] == "betalt"
    assert after_rjct.json()["pain002_status"] == "ACSC"
    assert after_rjct.json()["pain002_reason"] is None

    # Duplicate-payment guard MUST still block paying bill_id again!
    dup_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-26",
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_id],
        },
    )
    assert dup_batch.status_code == 409, dup_batch.text


def test_parse_pain002_multi_block_conflicting_pmt_inf_sts_synthesizes_part() -> None:
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        b"<CstmrPmtStsRpt>"
        b"<OrgnlGrpInfAndSts><OrgnlMsgId>BATCH-MULTI</OrgnlMsgId></OrgnlGrpInfAndSts>"
        b"<OrgnlPmtInfAndSts><PmtInfSts>ACCP</PmtInfSts></OrgnlPmtInfAndSts>"
        b"<OrgnlPmtInfAndSts><PmtInfSts>RJCT</PmtInfSts>"
        b"<StsRsnInf><Rsn><Cd>AM04</Cd></Rsn><AddtlInf>Insufficient funds</AddtlInf></StsRsnInf>"
        b"</OrgnlPmtInfAndSts>"
        b"</CstmrPmtStsRpt></Document>"
    )
    parsed = pain001_xml.parse_pain002(xml)
    assert parsed.group_status == "PART"
    assert parsed.group_reason == "AM04: Insufficient funds"


# --- 4. Export RBAC, BETALT PSD2 guard, and post-approval reversal check -------------


def test_export_confirm_channel_switch_requires_organization_manage(client: TestClient) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Channel RBAC AS",
        session=register(client, "channel-rbac-owner@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-10",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten",
                    "creditor_account": pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    "amount": "1200.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    batch_id = created.json()["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
        ).status_code
        == 200
    )

    # Regular member (ledger:write, no organization:manage) cannot pass confirm_channel_switch=true.
    join_company(client, cid, email="channel-member@example.no", role="member")
    denied_query = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001"
        "?confirm_channel_switch=true",
    )
    assert denied_query.status_code == 403, denied_query.text

    denied_body = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
        json={"confirm_channel_switch": True},
    )
    assert denied_body.status_code == 403, denied_body.text

    # Normal export (without channel-switch override) still succeeds for ledger:write member.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
    )
    assert ok.status_code == 200, ok.text


def test_export_refuses_betalt_psd2_only_batch_and_reversed_payroll_after_approval(
    client: TestClient,
) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Export State AS",
        session=register(client, "export-state@example.no"),
    )
    cid = company["id"]

    async def _run() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid).limit(1)
            )
            assert ba is not None

            # Case A: BETALT batch never exported as pain.001 (paid via PSD2) -> refused even
            # with confirm_channel_switch=True.
            paid_psd2_batch = PaymentBatch(
                company_id=cid,
                source_bank_account_id=ba.id,
                batch_reference="MYNTOS-20260401-PSD2PAID",
                batch_kind=PaymentBatchKind.SKATT_MVA.value,
                execution_date=date(YEAR, 4, 10),
                currency="NOK",
                status=PaymentBatchStatus.BETALT.value,
                require_two_person_approval=False,
                total_amount=Decimal("500.00"),
                item_count=1,
            )
            paid_psd2_batch.items = [
                PaymentBatchItem(
                    company_id=cid,
                    end_to_end_id="MAN-0001",
                    item_kind=PaymentItemKind.MVA.value,
                    creditor_name="Skatteetaten",
                    creditor_account=pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    creditor_country="NO",
                    amount=Decimal("500.00"),
                    currency="NOK",
                    status=PaymentItemStatus.BETALT.value,
                )
            ]
            db.add(paid_psd2_batch)

            # Case B: GODKJENT batch whose PayrollRun was reversed before export -> refused.
            rev_run = PayrollRun(
                company_id=cid,
                year=YEAR,
                month=4,
                period=f"{YEAR}-04",
                payday=date(YEAR, 4, 25),
                status=PayrollRunStatus.REVERSERT.value,
                total_gross=Decimal("10000.00"),
                total_forskuddstrekk=Decimal("3000.00"),
                total_net=Decimal("7000.00"),
            )
            db.add(rev_run)
            await db.flush()

            rev_batch = PaymentBatch(
                company_id=cid,
                source_bank_account_id=ba.id,
                batch_reference="MYNTOS-20260425-REVRUN",
                batch_kind=PaymentBatchKind.LONN.value,
                execution_date=date(YEAR, 4, 25),
                currency="NOK",
                status=PaymentBatchStatus.GODKJENT.value,
                require_two_person_approval=False,
                total_amount=Decimal("3000.00"),
                item_count=1,
                approved_at=utc_now(),
            )
            rev_batch.items = [
                PaymentBatchItem(
                    company_id=cid,
                    end_to_end_id="SKATT-2026-04-0001",
                    item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                    creditor_name="Skatteetaten",
                    creditor_account=pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    creditor_country="NO",
                    amount=Decimal("3000.00"),
                    currency="NOK",
                    payroll_run_id=rev_run.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            ]
            db.add(rev_batch)
            await db.commit()

            with pytest.raises(PaymentBatchStateError, match="allerede betalt via PSD2"):
                await pain001.export_payment_batch_pain001(
                    db,
                    company=comp,
                    batch_id=paid_psd2_batch.id,
                    user_id=None,
                    mark_exported=True,
                    confirm_channel_switch=True,
                )

            with pytest.raises(PaymentBatchStateError, match="reversert"):
                await pain001.export_payment_batch_pain001(
                    db,
                    company=comp,
                    batch_id=rev_batch.id,
                    user_id=None,
                    mark_exported=True,
                    confirm_channel_switch=False,
                )

    asyncio.run(_run())


# --- 5. Cross-format NO IBAN vs BBAN account normalization ---------------------------


def test_norwegian_iban_and_bban_normalize_equally_across_guards_and_likviditet() -> None:
    assert pain001_guards.normalize_payment_account_key(VALID_NO_IBAN) == VALID_NO_BBAN
    assert pain001_guards.normalize_payment_account_key("NO93 8601 1117 947") == VALID_NO_BBAN
    assert pain001_guards.normalize_payment_account_key("8601.11.17947") == VALID_NO_BBAN
    assert pain001_guards.normalize_payment_account_key(VALID_SE_IBAN) == VALID_SE_IBAN

    active = pain001_guards.ActivePayrollRecipient(
        account=pain001_guards.normalize_payment_account_key(VALID_NO_IBAN),
        name_key="kari ansatt",
        amount_key="35000.00",
        employee_id=None,
        channel="psd2",
        status="InProgress",
        reference="E2E-1",
    )
    assert pain001_guards.payroll_recipient_matches(active, account=VALID_NO_BBAN) is True

    # Non-ASCII digits must not be mistakenly stripped as Norwegian IBAN.
    arabic_no_iban = (
        "NO\u0669\u0663\u0668\u0666\u0660\u0661\u0661\u0661\u0661\u0667\u0669\u0664\u0667"
    )
    assert _normalize_bank_account_no(arabic_no_iban) == arabic_no_iban
    assert _normalize_bank_account_no(VALID_NO_IBAN) == VALID_NO_BBAN


# --- 6. Liquidity overdue MVA lookback across year boundary --------------------------


def test_likviditet_includes_prior_2y_termin6_mva_within_365_day_overdue_window(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 2026-02-01, unsettled 2024 Termin 6 MVA (due 2025-02-10) is within 365 days overdue."""
    as_of = date(2026, 2, 1)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)

    sess = register(client, "likv-mva-2y@example.no")
    org_id = sess["memberships"][0]["organization_id"]
    comp_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR_A,
            "name": "MVA Overdue 2Y AS",
            "first_financial_year": 2024,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert comp_resp.status_code == 201, comp_resp.text
    cid = comp_resp.json()["id"]

    # Post 2024 Termin 6 (Nov-Dec 2024) sale with 25% VAT -> 2 500 kr output VAT due 2025-02-10.
    sale = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        description="Salg desember 2024",
        occurred_on="2024-12-15",
    )
    assert sale.status_code == 201, sale.text

    resp = client.get(f"/api/v1/companies/{cid}/likviditet", params={"dager": 90})
    assert resp.status_code == 200, resp.text
    data = resp.json()

    overdue_mva = [ev for ev in data["overdue_items"] if ev["category"] == "mva"]
    assert len(overdue_mva) == 1, data["overdue_items"]
    assert overdue_mva[0]["event_date"] == "2025-02-10"
    assert Decimal(overdue_mva[0]["amount"]) == Decimal("-2500.00")
    assert Decimal(data["overdue_payables_total"]) == Decimal("2500.00")
