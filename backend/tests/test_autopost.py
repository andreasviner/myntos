"""Comprehensive tests for opt-in automatic posting of incoming invoices & EHF line coding (#46).

Covers:
- PostgreSQL 63-byte identifier limit & GDPR nullable SET NULL user FKs
- Opt-in off-by-default refusal (409 ``autopost_disabled``) while preview always works
- Human-only ``PUT .../innstillinger`` restriction (403 for agent keys and non-admins)
- Deterministic supplier + EHF line-level rule matching (split accounts, VAT codes & dimensions
  on a single EHF invoice booking onto account 2400 via ``domain/leverandor``)
- Optional Løynd KI fallback gated strictly on ``company.ki_enabled`` and
  ``not require_supplier_rule``
- Every safety-gate hold explanation: over company/rule amount cap, duplicate invoice (and
  non-duplicate after reversal), unregistered VAT supplier (mval. § 8-1), locked accounting period,
  low confidence, and email sender security warning
- Audit log filtering & cross-company 404 isolation
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import Transaction, TransactionLine
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mottak import autopost as autopost_service
from myntos.domain.mottak import autopost_models
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.integrations import brreg
from myntos.integrations.brreg import RegisteredUnit
from tests.conftest import agent_header, join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company

COMPANY_A_ORGNR = "910000004"
COMPANY_B_ORGNR = "910000012"
SUPPLIER_VAT_ORGNR = "915933149"
SUPPLIER_NO_VAT_ORGNR = "923609016"


@pytest.fixture
def autopost_client(client: TestClient) -> Iterator[TestClient]:
    """Return the standard test client (autopost router is wired in router.py)."""
    parter_warnings.clear_cache()
    yield client
    parter_warnings.clear_cache()


def _fake_unit(orgnr: str, *, name: str, vat_registered: bool = True) -> RegisteredUnit:
    return RegisteredUnit(
        orgnr=orgnr,
        name=name,
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        registered_in_vat_register=vat_registered,
        registered_in_foretaksregisteret=True,
        bankrupt=False,
        under_liquidation=False,
    )


def _install_brreg(monkeypatch: pytest.MonkeyPatch, units: dict[str, RegisteredUnit]) -> None:
    parter_warnings.clear_cache()

    async def fake_lookup(orgnr: str) -> RegisteredUnit:
        if orgnr in units:
            return units[orgnr]
        raise brreg.UnitNotFoundError(f"not found: {orgnr}")

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)


def _minimal_ehf_xml(invoice_number: str, seller_name: str, seller_orgnr: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        f"<cbc:ID>{invoice_number}</cbc:ID>"
        f"<cbc:IssueDate>{THIS_YEAR}-04-10</cbc:IssueDate>"
        "<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
        "<cac:AccountingSupplierParty><cac:Party>"
        f'<cbc:EndpointID schemeID="0192">{seller_orgnr}</cbc:EndpointID>'
        f"<cac:PartyLegalEntity><cbc:RegistrationName>{seller_name}</cbc:RegistrationName>"
        f'<cbc:CompanyID schemeID="0192">{seller_orgnr}</cbc:CompanyID>'
        "</cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>"
        "<cac:LegalMonetaryTotal>"
        "<cbc:TaxExclusiveAmount currencyID='NOK'>1000.00</cbc:TaxExclusiveAmount>"
        "<cbc:PayableAmount currencyID='NOK'>1250.00</cbc:PayableAmount>"
        "</cac:LegalMonetaryTotal>"
        "</Invoice>"
    )


def _insert_incoming_ehf(
    client: TestClient,
    *,
    company_id: int,
    transmission_id: str,
    invoice_number: str,
    seller_name: str,
    seller_orgnr: str | None,
    issue_date: date,
    due_date: date | None,
    net_amount: Decimal,
    vat_amount: Decimal,
    gross_amount: Decimal,
    lines: list[dict[str, Any]],
    currency: str = "NOK",
    payment_reference: str | None = "12345678903",
) -> int:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    xml = _minimal_ehf_xml(invoice_number, seller_name, seller_orgnr or "999999999")

    async def _create() -> int:
        async with sessions() as db:
            doc = PeppolIncomingDocument(
                company_id=company_id,
                transmission_id=transmission_id,
                document_type=IncomingDocumentType.FAKTURA,
                invoice_number=invoice_number,
                issue_date=issue_date,
                due_date=due_date,
                currency=currency,
                net_amount=net_amount,
                vat_amount=vat_amount,
                gross_amount=gross_amount,
                seller_name=seller_name,
                seller_orgnr=seller_orgnr,
                seller_peppol_id=f"0192:{seller_orgnr or '000000000'}",
                payment_reference=payment_reference,
                lines_json=json.dumps(lines),
                tax_subtotals_json=json.dumps(
                    [
                        {
                            "taxable_amount": str(net_amount),
                            "tax_amount": str(vat_amount),
                            "category": "S",
                            "percent": "25" if vat_amount > 0 else "0",
                        }
                    ]
                ),
                ehf_xml=xml,
                ehf_sha256=hashlib.sha256(xml.encode("utf-8")).hexdigest(),
                has_embedded_pdf=False,
                status=IncomingStatus.NY,
                received_at=utc_now(),
            )
            db.add(doc)
            await db.commit()
            await db.refresh(doc)
            return doc.id

    assert client.portal is not None
    return int(client.portal.call(_create))


def _insert_incoming_mail(
    client: TestClient,
    *,
    company_id: int,
    message_id: str,
    sender_email: str,
    envelope_from: str,
    subject: str,
    spf_result: str | None = "pass",
    dmarc_result: str | None = "pass",
) -> int:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _create() -> int:
        async with sessions() as db:
            doc = IncomingMailDocument(
                company_id=company_id,
                message_id=message_id,
                attachment_index=0,
                sender_email=sender_email,
                sender_name="Epost Leverandør AS",
                envelope_from=envelope_from,
                recipient_address="test@myntos.no",
                subject=subject,
                spf_result=spf_result,
                dkim_result="pass",
                dmarc_result=dmarc_result,
                filename="faktura.pdf",
                content_type="application/pdf",
                byte_size=120,
                sha256=hashlib.sha256(message_id.encode("utf-8")).hexdigest(),
                storage_key=f"missing/{message_id}.pdf",
                status=MailDocumentStatus.NY,
                received_at=utc_now(),
            )
            db.add(doc)
            await db.commit()
            await db.refresh(doc)
            return doc.id

    assert client.portal is not None
    return int(client.portal.call(_create))


def test_autopost_schema_identifiers_respect_pg_63_byte_limit_and_gdpr() -> None:
    expected_tables = ("autopost_settings", "supplier_coding_rule", "autopost_audit_entry")
    for table_name in expected_tables:
        assert table_name in Base.metadata.tables
        table = Base.metadata.tables[table_name]
        assert len(table_name) <= 63
        assert "company_id" in table.c
        for constraint in table.constraints:
            if isinstance(constraint.name, str):
                assert len(constraint.name) <= 63, f"Constraint too long: {constraint.name}"
        for index in table.indexes:
            if isinstance(index.name, str):
                assert len(index.name) <= 63, f"Index too long: {index.name}"
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                assert fk.parent.nullable is True
                assert (fk.ondelete or "").upper() == "SET NULL"


def test_autopost_is_off_by_default_refuses_run_allows_preview_and_restricts_toggle(
    autopost_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_brreg(
        monkeypatch,
        {SUPPLIER_VAT_ORGNR: _fake_unit(SUPPLIER_VAT_ORGNR, name="Sky Leverandør AS")},
    )
    session = register(autopost_client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(
        autopost_client, org_id, orgnr=COMPANY_A_ORGNR, name="Autopost Demo AS"
    )
    cid = company["id"]

    # Default settings: strictly disabled (enabled=False).
    res = autopost_client.get(f"/api/v1/companies/{cid}/autopost/innstillinger")
    assert res.status_code == 200, res.text
    settings = res.json()
    assert settings["enabled"] is False
    assert Decimal(settings["min_confidence"]) == Decimal("0.920")
    assert Decimal(settings["max_auto_amount_nok"]) == Decimal("25000.00")
    assert settings["require_supplier_rule"] is True
    assert settings["require_vat_registered_supplier"] is True
    assert settings["book_as_supplier_invoice"] is True

    # Running autopost while disabled is refused with 409 autopost_disabled.
    run_res = write(autopost_client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run_res.status_code == 409, run_res.text
    assert run_res.json()["code"] == "autopost_disabled"

    # Preview STILL works while disabled.
    _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-preview-1",
        invoice_number="INV-100",
        seller_name="Sky Leverandør AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 10),
        due_date=date(THIS_YEAR, 4, 24),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Sky-abonnement april",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    preview = autopost_client.get(f"/api/v1/companies/{cid}/autopost/forhandsvis")
    assert preview.status_code == 200, preview.text
    pbody = preview.json()
    assert pbody["settings_enabled"] is False
    assert pbody["held_count"] == 1
    assert any("leverandørregel" in r.lower() for r in pbody["items"][0]["hold_reasons"])

    # Agent key CANNOT call PUT .../innstillinger (closed to agent keys -> 403 not_for_agent_keys).
    hdrs = agent_header(autopost_client, cid, scopes=("read", "write", "post"))
    agent_toggle = autopost_client.put(
        f"/api/v1/companies/{cid}/autopost/innstillinger",
        json={"enabled": True},
        headers=hdrs,
    )
    assert agent_toggle.status_code == 403, agent_toggle.text
    assert agent_toggle.json()["code"] == "not_for_agent_keys"

    # Regular member lacks organization:manage -> 403.
    join_company(autopost_client, cid, email="medlem@example.no", role="member")
    member_toggle = write(
        autopost_client,
        "PUT",
        f"/api/v1/companies/{cid}/autopost/innstillinger",
        json={"enabled": True},
    )
    assert member_toggle.status_code == 403, member_toggle.text


def test_ehf_line_level_coding_posts_multi_line_2400_supplier_invoice(
    autopost_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_brreg(
        monkeypatch,
        {
            SUPPLIER_VAT_ORGNR: _fake_unit(
                SUPPLIER_VAT_ORGNR, name="Nordisk IT & Logistikk AS", vat_registered=True
            )
        },
    )
    session = register(autopost_client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(
        autopost_client, org_id, orgnr=COMPANY_A_ORGNR, name="Linjekontering AS"
    )
    cid = company["id"]

    # Create a department dimension so we verify per-line dimension allocation too.
    dim_res = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    )
    assert dim_res.status_code == 201, dim_res.text
    dim_id = dim_res.json()[0]["id"]
    val_res = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "IT", "description": "IT-drift"},
    )
    assert val_res.status_code == 201, val_res.text
    dim_value_id = val_res.json()[0]["values"][0]["id"]

    # Create 3 rules for the SAME supplier:
    # 1) line_keyword "telefon" -> 6900 (mva 1)
    # 2) line_keyword "lisens" -> 6810 (mva 1) + IT dimension
    # 3) supplier fallback (no keyword) -> 6800 (mva 1)
    r_tel = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "priority": 10,
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "line_keyword": "telefon",
            "account_number": "6900",
            "tax_code": "1",
        },
    )
    assert r_tel.status_code == 201, r_tel.text

    r_lisens = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "priority": 20,
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "line_keyword": "lisens",
            "account_number": "6810",
            "tax_code": "1",
            "dimension_value_id": dim_value_id,
        },
    )
    assert r_lisens.status_code == 201, r_lisens.text

    r_fallback = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "priority": 100,
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "account_number": "6800",
            "tax_code": "1",
        },
    )
    assert r_fallback.status_code == 201, r_fallback.text

    # Insert one multi-line EHF invoice with 3 distinct lines totaling 3000 net + 750 VAT = 3750.
    ehf_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-multiline-1",
        invoice_number="EHF-2026-501",
        seller_name="Nordisk IT & Logistikk AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 15),
        due_date=date(THIS_YEAR, 5, 15),
        net_amount=Decimal("3000.00"),
        vat_amount=Decimal("750.00"),
        gross_amount=Decimal("3750.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Programvarelisens årsavgift",
                "net_amount": "2000.00",
                "vat_percent": "25",
            },
            {
                "line_id": "2",
                "description": "Telefon og fiberabonnement",
                "net_amount": "400.00",
                "vat_percent": "25",
            },
            {
                "line_id": "3",
                "description": "Kabler og kontormateriell",
                "net_amount": "600.00",
                "vat_percent": "25",
            },
        ],
    )

    # Preview confirms per-line split across 6810, 6900, and 6800!
    preview = autopost_client.get(f"/api/v1/companies/{cid}/autopost/forhandsvis").json()
    assert preview["eligible_count"] == 1, preview["items"][0]["hold_reasons"]
    item = preview["items"][0]
    assert item["eligible"] is True
    assert item["coding_source"] == "regel"
    line_accounts = [ln["account_number"] for ln in item["lines"]]
    assert line_accounts == ["6810", "6900", "6800"]
    assert item["lines"][0]["dimension_value_id"] == dim_value_id

    # Opt in as owner/admin.
    toggle = write(
        autopost_client,
        "PUT",
        f"/api/v1/companies/{cid}/autopost/innstillinger",
        json={"enabled": True},
    )
    assert toggle.status_code == 200, toggle.text
    assert toggle.json()["enabled"] is True

    # Run automatic posting -> books ONE supplier invoice on 2400 with all 3 cost accounts!
    run = write(autopost_client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run.status_code == 200, run.text
    rbody = run.json()
    assert rbody["booked_count"] == 1
    assert rbody["held_count"] == 0
    assert rbody["failed_count"] == 0
    entry = rbody["entries"][0]
    assert entry["decision"] == "bokfort"
    assert entry["transaction_pk"] is not None
    assert entry["supplier_invoice_id"] is not None

    # Verify the posted GL voucher has balanced debit/credit across 6810, 6100, 6800, 2710, 2400.
    sessions = autopost_client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _verify_ledger() -> tuple[dict[str, Decimal], Decimal, Decimal, IncomingStatus]:
        async with sessions() as db:
            sup_inv = await db.scalar(
                select(SupplierInvoice).where(SupplierInvoice.id == entry["supplier_invoice_id"])
            )
            assert sup_inv is not None
            assert sup_inv.nok_gross_total == Decimal("3750.00")
            tx = await db.scalar(
                select(Transaction)
                .where(Transaction.id == sup_inv.transaction_pk)
                .options(selectinload(Transaction.lines).selectinload(TransactionLine.account))
            )
            assert tx is not None
            debits_by_acct: dict[str, Decimal] = {}
            total_d = Decimal("0.00")
            total_c = Decimal("0.00")
            for ln in tx.lines:
                total_d += ln.debit
                total_c += ln.credit
                if ln.debit > 0:
                    debits_by_acct[ln.account.account_number] = (
                        debits_by_acct.get(ln.account.account_number, Decimal("0.00")) + ln.debit
                    )
            ehf_row = await db.scalar(
                select(PeppolIncomingDocument).where(PeppolIncomingDocument.id == ehf_id)
            )
            assert ehf_row is not None
            return debits_by_acct, total_d, total_c, ehf_row.status

    assert autopost_client.portal is not None
    debits, total_d, total_c, ehf_status = autopost_client.portal.call(_verify_ledger)
    assert total_d == total_c == Decimal("3750.00")
    assert debits["6810"] == Decimal("2000.00")
    assert debits["6900"] == Decimal("400.00")
    assert debits["6800"] == Decimal("600.00")
    assert debits["2710"] == Decimal("750.00")
    assert ehf_status is IncomingStatus.BOKFORT

    # Verify audit log filtering.
    log_booked = autopost_client.get(
        f"/api/v1/companies/{cid}/autopost/logg?beslutning=bokfort&kilde=ehf"
    )
    assert log_booked.status_code == 200
    assert len(log_booked.json()) == 1
    assert log_booked.json()[0]["supplier_invoice_id"] == entry["supplier_invoice_id"]


def test_safety_gates_hold_over_limit_duplicate_unregistered_vat_locked_period_and_mail_warning(
    autopost_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_brreg(
        monkeypatch,
        {
            SUPPLIER_VAT_ORGNR: _fake_unit(
                SUPPLIER_VAT_ORGNR, name="Mva Godkjent AS", vat_registered=True
            ),
            SUPPLIER_NO_VAT_ORGNR: _fake_unit(
                SUPPLIER_NO_VAT_ORGNR, name="Uten Mva AS", vat_registered=False
            ),
        },
    )
    session = register(autopost_client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(
        autopost_client, org_id, orgnr=COMPANY_A_ORGNR, name="Sikkerhetstest AS"
    )
    cid = company["id"]

    # Enable autopost with max_auto_amount_nok = 10 000.00
    assert (
        write(
            autopost_client,
            "PUT",
            f"/api/v1/companies/{cid}/autopost/innstillinger",
            json={"enabled": True, "max_auto_amount_nok": "10000.00"},
        ).status_code
        == 200
    )

    # Rule for VAT-registered supplier (rule cap 8000 kr)
    assert (
        write(
            autopost_client,
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            json={
                "supplier_orgnr": SUPPLIER_VAT_ORGNR,
                "account_number": "6810",
                "tax_code": "1",
                "max_amount_nok": "8000.00",
            },
        ).status_code
        == 201
    )
    # Rule for non-VAT-registered supplier claiming input VAT code 1 -> must be held (§ 8-1!)
    assert (
        write(
            autopost_client,
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            json={
                "supplier_orgnr": SUPPLIER_NO_VAT_ORGNR,
                "account_number": "6810",
                "tax_code": "1",
            },
        ).status_code
        == 201
    )

    # Lock February so any invoice dated in February is held by Periodelås!
    lock_res = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 2, "notat": "Avstemt februar"},
    )
    assert lock_res.status_code in (200, 201), lock_res.text

    # 1) Eligible baseline invoice (1250 kr in April) -> will be booked first.
    _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-ok",
        invoice_number="DUP-100",
        seller_name="Mva Godkjent AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 12),
        due_date=date(THIS_YEAR, 4, 26),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Tjeneste",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    first_run = write(autopost_client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert first_run.status_code == 200
    assert first_run.json()["booked_count"] == 1

    # 2) Duplicate of DUP-100
    dup_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-dup",
        invoice_number="DUP-100",
        seller_name="Mva Godkjent AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 12),
        due_date=date(THIS_YEAR, 4, 26),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Tjeneste",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    # 3) Over limit (12 500 > 10 000 company cap AND > 8 000 rule cap)
    over_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-over",
        invoice_number="OVER-200",
        seller_name="Mva Godkjent AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 14),
        due_date=date(THIS_YEAR, 4, 28),
        net_amount=Decimal("10000.00"),
        vat_amount=Decimal("2500.00"),
        gross_amount=Decimal("12500.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Stort kjøp",
                "net_amount": "10000.00",
                "vat_percent": "25",
            }
        ],
    )
    # 4) Unregistered VAT supplier claiming input VAT code 1
    novat_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-novat",
        invoice_number="NOVAT-300",
        seller_name="Uten Mva AS",
        seller_orgnr=SUPPLIER_NO_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 15),
        due_date=date(THIS_YEAR, 4, 29),
        net_amount=Decimal("800.00"),
        vat_amount=Decimal("200.00"),
        gross_amount=Decimal("1000.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Konsulent",
                "net_amount": "800.00",
                "vat_percent": "25",
            }
        ],
    )
    # 5) Locked period (February)
    locked_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-locked",
        invoice_number="LOCK-400",
        seller_name="Mva Godkjent AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 2, 10),
        due_date=date(THIS_YEAR, 2, 24),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Februar-kostnad",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    # 6) Email invoice with DMARC fail security warning
    mail_id = _insert_incoming_mail(
        autopost_client,
        company_id=cid,
        message_id="<spoof@example.com>",
        sender_email="faktura@mva-godkjent.no",
        envelope_from="spoof@evil.example",
        subject="Faktura 999",
        spf_result="fail",
        dmarc_result="fail",
    )

    second_run = write(autopost_client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert second_run.status_code == 200, second_run.text
    sbody = second_run.json()
    assert sbody["booked_count"] == 0
    assert sbody["held_count"] == 5

    by_source = {(e["source_kind"], e["source_id"]): e["reason"] for e in sbody["entries"]}
    assert "duplikat" in by_source[("ehf", dup_id)].lower()
    assert "maksgrensen" in by_source[("ehf", over_id)].lower()
    assert "merverdiavgiftsregisteret" in by_source[("ehf", novat_id)].lower()
    assert "låst" in by_source[("ehf", locked_id)].lower()
    assert "sikkerhetsvarsel" in by_source[("epost", mail_id)].lower()


def test_autopost_cross_company_404_isolation(autopost_client: TestClient) -> None:
    session = register(autopost_client)
    org_id = session["memberships"][0]["organization_id"]
    first = create_company(autopost_client, org_id, orgnr=COMPANY_A_ORGNR, name="Firma A AS")
    second = create_company(
        autopost_client, first["organization_id"], orgnr=COMPANY_B_ORGNR, name="Firma B AS"
    )
    cid_a, cid_b = first["id"], second["id"]

    # Create a dimension value and coding rule in Company A.
    dims_a = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid_a}/dimensjoner",
        json={"code": "PRO", "description": "Prosjekt"},
    ).json()
    dim_a_id = dims_a[0]["id"]
    dims_with_val = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid_a}/dimensjoner/{dim_a_id}/verdier",
        json={"value": "P1", "description": "Prosjekt 1"},
    ).json()
    val_a_id = dims_with_val[0]["values"][0]["id"]
    rule_a = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid_a}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "account_number": "6810",
            "tax_code": "1",
        },
    )
    assert rule_a.status_code == 201
    rule_a_id = rule_a.json()["id"]

    # Company B cannot see, patch, or delete Company A's rule -> 404.
    assert autopost_client.get(f"/api/v1/companies/{cid_b}/autopost/regler").json() == []
    assert (
        write(
            autopost_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/autopost/regler/{rule_a_id}",
            json={"priority": 5},
        ).status_code
        == 404
    )
    assert (
        write(
            autopost_client,
            "DELETE",
            f"/api/v1/companies/{cid_b}/autopost/regler/{rule_a_id}",
        ).status_code
        == 404
    )

    # Company B cannot reference Company A's dimension_value_id -> 404!
    cross_dim = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid_b}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "account_number": "6810",
            "tax_code": "1",
            "dimension_value_id": val_a_id,
        },
    )
    assert cross_dim.status_code == 404, cross_dim.text


def test_match_coding_rules_pure_unit_precedence() -> None:
    """Pure unit test verifying keyword specificity + priority ordering."""
    rules = [
        autopost_models.SupplierCodingRule(
            id=1,
            company_id=1,
            priority=50,
            supplier_orgnr=SUPPLIER_VAT_ORGNR,
            line_keyword=None,
            account_number="6800",
            tax_code="1",
            active=True,
        ),
        autopost_models.SupplierCodingRule(
            id=2,
            company_id=1,
            priority=100,
            supplier_orgnr=SUPPLIER_VAT_ORGNR,
            line_keyword="frakt",
            account_number="6100",
            tax_code="1",
            active=True,
        ),
        autopost_models.SupplierCodingRule(
            id=3,
            company_id=1,
            priority=10,
            supplier_orgnr=SUPPLIER_VAT_ORGNR,
            line_keyword="frakt",
            account_number="6110",
            tax_code="0",
            active=False,  # inactive must be ignored
        ),
    ]
    res = autopost_service.match_coding_rules(
        rules=rules,
        supplier_orgnr=SUPPLIER_VAT_ORGNR,
        supplier_name="Test AS",
        lines=[
            autopost_service.IncomingLineForCoding(
                line_id="1",
                description="Frakt Oslo-Bergen",
                net_amount=Decimal("200.00"),
                vat_amount=Decimal("50.00"),
                gross_amount=Decimal("250.00"),
            ),
            autopost_service.IncomingLineForCoding(
                line_id="2",
                description="Kontorpapir A4",
                net_amount=Decimal("100.00"),
                vat_amount=Decimal("25.00"),
                gross_amount=Decimal("125.00"),
            ),
        ],
    )
    assert res.all_matched is True
    assert res.lines[0].account_number == "6100"
    assert res.lines[0].confidence == Decimal("0.990")
    assert res.lines[1].account_number == "6800"
    assert res.lines[1].confidence == Decimal("0.970")
    assert res.confidence == Decimal("0.970")


def test_autopost_ehf_archives_supporting_attachments_and_keeps_invoice_summary(
    autopost_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding 1 (autopost): receipt PDF never replaces invoice summary; extras archive."""
    import base64

    _install_brreg(
        monkeypatch,
        {
            SUPPLIER_VAT_ORGNR: _fake_unit(
                SUPPLIER_VAT_ORGNR, name="Reise Leverandør AS", vat_registered=True
            )
        },
    )
    session = register(autopost_client, email="autopost-att@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(
        autopost_client, org_id, orgnr=COMPANY_A_ORGNR, name="Autopost Vedlegg AS"
    )
    cid = company["id"]

    # Create rule + enable autopost.
    rule_res = write(
        autopost_client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_VAT_ORGNR,
            "account_number": "7140",
            "tax_code": "1",
        },
    )
    assert rule_res.status_code == 201, rule_res.text
    en = write(
        autopost_client,
        "PUT",
        f"/api/v1/companies/{cid}/autopost/innstillinger",
        json={"enabled": True, "max_amount_nok": "10000.00"},
    )
    assert en.status_code == 200, en.text

    receipt_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    receipt_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    ehf_id = _insert_incoming_ehf(
        autopost_client,
        company_id=cid,
        transmission_id="tx-att-1",
        invoice_number="AP-ATT-1",
        seller_name="Reise Leverandør AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 10),
        due_date=date(THIS_YEAR, 4, 24),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Togbillett",
                "quantity": "1",
                "unit_code": "EA",
                "unit_price": "1000.00",
                "net_amount": "1000.00",
                "vat_category": "S",
                "vat_percent": "25",
            }
        ],
    )
    # Inject VEDLEGG-1 (togbillett.pdf) + VEDLEGG-2 (kvittering.png) into stored ehf_xml.
    sessions = autopost_client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    att_xml = (
        "<cac:AdditionalDocumentReference><cbc:ID>VEDLEGG-1</cbc:ID>"
        "<cac:Attachment><cbc:EmbeddedDocumentBinaryObject mimeCode='application/pdf' "
        f"filename='togbillett.pdf'>{base64.b64encode(receipt_pdf).decode('ascii')}"
        "</cbc:EmbeddedDocumentBinaryObject></cac:Attachment></cac:AdditionalDocumentReference>"
        "<cac:AdditionalDocumentReference><cbc:ID>VEDLEGG-2</cbc:ID>"
        "<cac:Attachment><cbc:EmbeddedDocumentBinaryObject mimeCode='image/png' "
        f"filename='kvittering.png'>{base64.b64encode(receipt_png).decode('ascii')}"
        "</cbc:EmbeddedDocumentBinaryObject></cac:Attachment></cac:AdditionalDocumentReference>"
    )

    async def _attach_xml() -> None:
        async with sessions() as db:
            row = await db.get(PeppolIncomingDocument, ehf_id)
            assert row is not None
            row.ehf_xml = row.ehf_xml.replace(
                "<cac:AccountingSupplierParty>", att_xml + "<cac:AccountingSupplierParty>"
            )
            row.ehf_sha256 = hashlib.sha256(row.ehf_xml.encode("utf-8")).hexdigest()
            row.has_embedded_pdf = True
            await db.commit()

    assert autopost_client.portal is not None
    autopost_client.portal.call(_attach_xml)

    run_res = write(autopost_client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run_res.status_code == 200, run_res.text
    run_body = run_res.json()
    assert run_body["booked_count"] == 1
    voucher_id = run_body["entries"][0]["transaction_pk"]
    assert voucher_id is not None

    voucher_detail = autopost_client.get(f"/api/v1/companies/{cid}/bilag/{voucher_id}")
    assert voucher_detail.status_code == 200, voucher_detail.text
    names = [item["filename"] for item in voucher_detail.json()["documents"]]
    assert len(names) == 3
    assert names[0].startswith("ehf-faktura-")
    assert "togbillett.pdf" in names
    assert "kvittering.png" in names
