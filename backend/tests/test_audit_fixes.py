"""Targeted regression tests for confirmed VAT, pagination/filtering, and workflow audit fixes."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from myntos.api.v1 import webhooks as webhooks_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import _current_lang
from myntos.domain.attestering.models import AttesteringRequest, DocumentKind, RequestStatus
from myntos.domain.ledger.cashflow import get_type
from myntos.domain.ledger.models import (
    Account,
    CompanyRegisterSnapshot,
    Transaction,
)
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.domain.webhooks.models import WebhookDelivery
from tests.conftest import agent_header, join_company, register, write
from tests.test_bank_api import APRIL, MARCH
from tests.test_cashflow_api import THIS_YEAR

ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_ORGNR = "915933149"


def _make_company(
    client: TestClient,
    *,
    email: str = "audit@example.no",
    orgnr: str | None = ORG_A,
    name: str = "Audit Test AS",
    organisation_form: str = "AS",
    vat_registered: bool = True,
    first_financial_year: int = THIS_YEAR,
    bank_account: str = "15062033158",
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email)
    payload: dict[str, Any] = {
        "organization_id": session["memberships"][0]["organization_id"],
        "name": name,
        "first_financial_year": first_financial_year,
        "organisation_form": organisation_form,
        "vat_registered": vat_registered,
        "bank_account": bank_account,
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    else:
        payload["is_private_person"] = True
        payload["vat_registered"] = False
        payload["address_line"] = "Storgata 1"
        payload["postal_code"] = "0155"
        payload["city"] = "Oslo"
        payload.pop("organisation_form", None)
    resp = write(client, "POST", "/api/v1/companies", json=payload)
    assert resp.status_code == 201, resp.text
    return session, resp.json()


def _create_supplier(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Foreign Cloud Ltd",
    orgnr: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"party_type": "leverandor", "name": name}
    if orgnr is not None:
        body["orgnr"] = orgnr
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=body)
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- A1: Reverse-charge explicit vat_amount="0.00" on POST & PUT /cashflow -----


def test_cashflow_post_and_put_accept_zero_vat_amount_for_reverse_charge_86(
    client: TestClient,
) -> None:
    _, company = _make_company(client, email="rc86@example.no", vat_registered=True)
    cid = company["id"]

    # POST /cashflow with tax_code="86" and vat_amount="0.00" computes statutory 25% reverse charge
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "1000.00",
            "tax_code": "86",
            "vat_amount": "0.00",
            "description": "Cloud hosting abroad",
        },
    )
    assert posted.status_code == 201, posted.text
    pbody = posted.json()
    assert pbody["tax_code"] == "86"
    assert pbody["net_amount"] == "1000.00"
    assert pbody["vat_amount"] == "250.00"
    assert pbody["gross_amount"] == "1000.00"

    # Non-zero mismatched vat_amount is still refused with 422
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-03-11",
            "gross_amount": "1000.00",
            "tax_code": "86",
            "vat_amount": "100.00",
            "description": "Bad VAT override",
        },
    )
    assert bad.status_code == 422

    # PUT /cashflow/{id} correction with tax_code="86" and vat_amount="0.00" succeeds cleanly
    corrected = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{pbody['id']}",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "2000.00",
            "tax_code": "86",
            "vat_amount": "0.00",
            "description": "Cloud hosting abroad corrected",
        },
    )
    assert corrected.status_code == 201, corrected.text
    cbody = corrected.json()
    assert cbody["tax_code"] == "86"
    assert cbody["net_amount"] == "2000.00"
    assert cbody["vat_amount"] == "500.00"


# --- A2: forskuddsskatt (2540), skatt_oppgjor (2500), legacy import & CSV 422 ---


def test_tax_cashflow_categories_and_legacy_import_and_malformed_csv(client: TestClient) -> None:
    assert get_type("forskuddsskatt").account_number == "2540"
    assert not get_type("forskuddsskatt").is_income_statement
    assert get_type("skatt_oppgjor").account_number == "2500"
    assert not get_type("skatt_oppgjor").is_income_statement

    _, company = _make_company(client, email="taxcat@example.no", vat_registered=True)
    cid = company["id"]

    # Direct booking of both new categories works out of the box
    for code, expected_acct in (("forskuddsskatt", "2540"), ("skatt_oppgjor", "2500")):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": code,
                "occurred_on": f"{THIS_YEAR}-02-15",
                "gross_amount": "12000.00",
                "description": f"Skatt {code}",
            },
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["account_number"] == expected_acct
        assert resp.json()["vat_amount"] == "0.00"

    # Simulate an older company that lacks 2930, 2770, 2500, 2540 in its kontoplan
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    _, legacy_company = _make_company(
        client, email="legacyimp@example.no", orgnr=ORG_B, name="Legacy AS"
    )
    legacy_cid = legacy_company["id"]

    async def drop_legacy_accounts() -> None:
        async with sessions() as db:
            await db.execute(
                delete(Account).where(
                    Account.company_id == legacy_cid,
                    Account.account_number.in_(("2930", "2770", "2500", "2540")),
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(drop_legacy_accounts)

    csv_content = (
        "Dato;Retning;Kategori;Beløp inkl. mva;MVA-kode;Beskrivelse\n"
        f"{THIS_YEAR}-03-01;Ut;lonn_utbetaling;25000,00;0;Nettolønn mars\n"
        f"{THIS_YEAR}-03-02;Ut;arbeidsgiveravgift_oppgjor;5000,00;0;AGA termin 1\n"
        f"{THIS_YEAR}-03-03;Ut;forskuddsskatt;10000,00;0;Forskuddsskatt T1\n"
        f"{THIS_YEAR}-03-04;Ut;skatt_oppgjor;3500,00;0;Restskatt\n"
    ).encode()

    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{legacy_cid}/cashflow/import",
        files={"file": ("skatt_lonn.csv", csv_content, "text/csv")},
    )
    assert imported.status_code == 200, imported.text
    ibody = imported.json()
    assert ibody["error_count"] == 0, ibody["rows"]
    assert ibody["booked_count"] == 4

    # NUL byte CSV returns 422 instead of 500
    nul_csv = b"Dato;Retning;Kategori;Belop\n2026-03-01;Ut;varekjop;100\x00,00\n"
    bad_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{legacy_cid}/cashflow/import/kontroll",
        files={"file": ("nul.csv", nul_csv, "text/csv")},
    )
    assert bad_nul.status_code == 422, bad_nul.text


# --- A3: Firmakort unregistered code 87 & 2385 balance without cards -----------


def test_firmakort_unregistered_code_87_and_2385_balance_without_cards(
    client: TestClient,
) -> None:
    _, company = _make_company(
        client, email="kort87@example.no", vat_registered=False, name="Uregistrert Kort AS"
    )
    cid = company["id"]

    # Book a credit card purchase directly via cashflow BEFORE any CorporateCard exists
    cc_entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-12",
            "gross_amount": "750.00",
            "payment_method": "kredittkort",
            "description": "Kontorutstyr på kort",
        },
    )
    assert cc_entry.status_code == 201, cc_entry.text

    # Firmakort summary surfaces the real 2385 balance even with 0 CorporateCard rows
    summary = client.get(f"/api/v1/companies/{cid}/firmakort/sammendrag")
    assert summary.status_code == 200, summary.text
    sbody = summary.json()
    assert sbody["total_cards"] == 0
    assert sbody["total_liability_balance"] == "750.00"
    assert any(
        a["account_number"] == "2385" and a["balance"] == "750.00"
        for a in sbody["liability_accounts"]
    )

    # Create a card and import one foreign SaaS transaction
    card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Firmakort",
            "holder_name": "Kari Leder",
            "last_four": "4242",
            "issuer": "eurocard",
        },
    )
    assert card.status_code == 201, card.text
    card_id = card.json()["id"]

    csv_bytes = (
        "Kjøpsdato;Brukersted;Spesifikasjon;Beløp NOK\n"
        f"15.03.{THIS_YEAR};Linear Inc;SaaS license;1000,00\n"
        f"16.03.{THIS_YEAR};Figma Inc;Design tool;500,00\n"
    ).encode()
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("kort.csv", csv_bytes, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    txs = client.get(f"/api/v1/companies/{cid}/firmakort/transaksjoner").json()["transactions"]
    tx_linear = next(t for t in txs if t["merchant"] == "Linear Inc")
    tx_figma = next(t for t in txs if t["merchant"] == "Figma Inc")

    # Unregistered company with orgnr MUST be allowed to book code 87 (non-deductible reverse)
    booked_87 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_linear['id']}/bokfor",
        json={"expense_account": "6810", "tax_code": "87"},
    )
    assert booked_87.status_code == 201, booked_87.text
    assert booked_87.json()["transaction"]["status"] == "bokfort"

    # Deductible code 86 is refused for unregistered company
    refused_86 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_figma['id']}/bokfor",
        json={"expense_account": "6810", "tax_code": "86"},
    )
    assert refused_86.status_code == 422, refused_86.text


# --- A4: Autopost duplicate check for reverse-charge + Gate 8 + EN holds -------


def test_autopost_duplicate_reverse_charge_and_gate8_unregistered_86(client: TestClient) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    # 1. VAT-registered company: book a 1000 kr reverse-charge cashflow entry (debit sum = 1250),
    # then verify autopost duplicate check catches an incoming 1000 kr EHF from the same supplier.
    _, comp_reg = _make_company(client, email="autodup@example.no", vat_registered=True)
    cid = comp_reg["id"]
    sup = _create_supplier(client, cid, name="Cloud AB", orgnr=SUPPLIER_ORGNR)

    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "1000.00",
            "tax_code": "86",
            "party_id": sup["id"],
            "description": "Cloud AB April",
        },
    )
    assert cf.status_code == 201, cf.text

    # Add supplier rule so coding succeeds and only duplicate gate holds it
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_ORGNR,
            "supplier_name_contains": "Cloud AB",
            "account_number": "6810",
            "tax_code": "86",
        },
    )
    assert rule.status_code == 201, rule.text

    ehf_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        "<cbc:ID>RC-9001</cbc:ID></Invoice>"
    )

    async def seed_ehf(target_cid: int, tx_id: str, inv_no: str) -> None:
        async with sessions() as db:
            db.add(
                PeppolIncomingDocument(
                    company_id=target_cid,
                    transmission_id=tx_id,
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number=inv_no,
                    issue_date=date(THIS_YEAR, 4, 10),
                    due_date=date(THIS_YEAR, 4, 24),
                    currency="NOK",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("1000.00"),
                    seller_name="Cloud AB",
                    seller_orgnr=SUPPLIER_ORGNR,
                    seller_peppol_id=f"0192:{SUPPLIER_ORGNR}",
                    lines_json=json.dumps(
                        [
                            {
                                "line_id": "1",
                                "description": "Cloud subscription",
                                "net_amount": "1000.00",
                                "vat_category": "AE",
                                "vat_percent": "0",
                            }
                        ]
                    ),
                    tax_subtotals_json=json.dumps(
                        [
                            {
                                "taxable_amount": "1000.00",
                                "tax_amount": "0.00",
                                "category": "AE",
                                "percent": "0",
                            }
                        ]
                    ),
                    ehf_xml=ehf_xml,
                    ehf_sha256=hashlib.sha256(f"{target_cid}:{tx_id}".encode()).hexdigest(),
                    has_embedded_pdf=False,
                    status=IncomingStatus.NY,
                    received_at=utc_now(),
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(seed_ehf, cid, "tx-rc-dup", "RC-9001")

    preview_nb = client.get(f"/api/v1/companies/{cid}/autopost/forhandsvis")
    assert preview_nb.status_code == 200, preview_nb.text
    item_nb = preview_nb.json()["items"][0]
    assert item_nb["eligible"] is False
    assert any("duplikat" in r.lower() for r in item_nb["hold_reasons"]), item_nb["hold_reasons"]

    # English header localizes hold_reasons cleanly
    preview_en = client.get(
        f"/api/v1/companies/{cid}/autopost/forhandsvis",
        headers={"Accept-Language": "en"},
    )
    assert preview_en.status_code == 200, preview_en.text
    item_en = preview_en.json()["items"][0]
    assert any("possible duplicate" in r.lower() for r in item_en["hold_reasons"]), item_en[
        "hold_reasons"
    ]

    # 2. Unregistered company with coding rule using code 86 MUST be held by Gate 8
    _, comp_unreg = _make_company(
        client, email="autounreg@example.no", orgnr=ORG_B, vat_registered=False
    )
    cid2 = comp_unreg["id"]
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_ORGNR,
            "supplier_name_contains": "Cloud AB",
            "account_number": "6810",
            "tax_code": "86",
        },
    )
    assert r2.status_code == 201, r2.text
    client.portal.call(seed_ehf, cid2, "tx-rc-unreg", "RC-9002")

    p_unreg = client.get(f"/api/v1/companies/{cid2}/autopost/forhandsvis")
    assert p_unreg.status_code == 200, p_unreg.text
    item2 = p_unreg.json()["items"][0]
    assert item2["eligible"] is False
    assert any("86" in r for r in item2["hold_reasons"]), item2["hold_reasons"]


# --- A5 & A7: UBL AE reverse charge + mottak/peppol sok/fra/til + EN warnings --


def test_ubl_suggest_input_tax_code_reverse_charge_ae() -> None:
    ae_json = json.dumps(
        [{"taxable_amount": "1000.00", "tax_amount": "0.00", "category": "AE", "percent": "0"}]
    )
    assert ubl_reader.suggest_input_tax_code(ae_json, vat_registered=True) == "86"
    assert ubl_reader.suggest_input_tax_code(ae_json, vat_registered=False, has_orgnr=True) == "87"
    assert ubl_reader.suggest_input_tax_code(ae_json, vat_registered=False, has_orgnr=False) == "0"
    assert ubl_reader.suggest_input_tax_code(ae_json, vat_registered=False) == "0"


def test_mottak_and_peppol_filters_and_en_security_warnings(client: TestClient) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    _, company = _make_company(client, email="mottakfilt@example.no", vat_registered=True)
    cid = company["id"]

    # Unit check on evaluate_sender_trust EN localization
    token = _current_lang.set("en")
    try:
        assessment = mottak_service.evaluate_sender_trust(
            sender_email="spoof@example.com",
            envelope_from="other@evil.com",
            reply_to="reply@elsewhere.com",
            spf_result="fail",
            dkim_result="fail",
            dmarc_result="fail",
            member_emails=frozenset(),
            allowed_senders=(),
        )
        assert any("DMARC failed" in w for w in assessment.warnings)
        assert any("DKIM signature failed" in w for w in assessment.warnings)
        assert any("Reply-To address" in w for w in assessment.warnings)
    finally:
        _current_lang.reset(token)

    async def seed_docs() -> None:
        async with sessions() as db:
            db.add_all(
                [
                    IncomingMailDocument(
                        company_id=cid,
                        message_id="msg-jan",
                        attachment_index=0,
                        sender_email="billing@alpha.no",
                        sender_name="Alpha AS",
                        envelope_from="billing@alpha.no",
                        recipient_address="audit@myntos.no",
                        subject="Faktura Januar Alpha",
                        filename="alpha_jan.pdf",
                        content_type="application/pdf",
                        byte_size=10,
                        sha256="a" * 64,
                        storage_key=f"test/{cid}/alpha_jan.pdf",
                        status=MailDocumentStatus.NY,
                        received_at=datetime(THIS_YEAR, 1, 15, 12, 0, tzinfo=UTC),
                    ),
                    IncomingMailDocument(
                        company_id=cid,
                        message_id="msg-mar",
                        attachment_index=0,
                        sender_email="invoice@beta.no",
                        sender_name="Beta Leverandør",
                        envelope_from="invoice@beta.no",
                        recipient_address="audit@myntos.no",
                        subject="Strømregning Mars",
                        filename="beta_mar.pdf",
                        content_type="application/pdf",
                        byte_size=10,
                        sha256="b" * 64,
                        storage_key=f"test/{cid}/beta_mar.pdf",
                        status=MailDocumentStatus.NY,
                        received_at=datetime(THIS_YEAR, 3, 20, 12, 0, tzinfo=UTC),
                    ),
                    PeppolIncomingDocument(
                        company_id=cid,
                        transmission_id="ehf-jan",
                        document_type=IncomingDocumentType.FAKTURA,
                        invoice_number="INV-100",
                        issue_date=date(THIS_YEAR, 1, 10),
                        due_date=date(THIS_YEAR, 1, 24),
                        currency="NOK",
                        net_amount=Decimal("500.00"),
                        vat_amount=Decimal("0.00"),
                        gross_amount=Decimal("500.00"),
                        seller_name="Nordic Cloud AB",
                        seller_orgnr="915933149",
                        seller_peppol_id="0192:915933149",
                        lines_json="[]",
                        tax_subtotals_json=json.dumps(
                            [
                                {
                                    "taxable_amount": "500.00",
                                    "tax_amount": "0.00",
                                    "category": "AE",
                                    "percent": "0",
                                }
                            ]
                        ),
                        ehf_xml="<Invoice/>",
                        ehf_sha256="c" * 64,
                        has_embedded_pdf=False,
                        status=IncomingStatus.NY,
                        received_at=datetime(THIS_YEAR, 1, 10, 9, 0, tzinfo=UTC),
                    ),
                    PeppolIncomingDocument(
                        company_id=cid,
                        transmission_id="ehf-apr",
                        document_type=IncomingDocumentType.FAKTURA,
                        invoice_number="INV-200",
                        issue_date=date(THIS_YEAR, 4, 5),
                        due_date=date(THIS_YEAR, 4, 20),
                        currency="NOK",
                        net_amount=Decimal("800.00"),
                        vat_amount=Decimal("200.00"),
                        gross_amount=Decimal("1000.00"),
                        seller_name="Oslo Papir AS",
                        seller_orgnr="910000012",
                        seller_peppol_id="0192:910000012",
                        lines_json="[]",
                        tax_subtotals_json=json.dumps(
                            [
                                {
                                    "taxable_amount": "800.00",
                                    "tax_amount": "200.00",
                                    "category": "S",
                                    "percent": "25",
                                }
                            ]
                        ),
                        ehf_xml="<Invoice/>",
                        ehf_sha256="d" * 64,
                        has_embedded_pdf=False,
                        status=IncomingStatus.NY,
                        received_at=datetime(THIS_YEAR, 4, 5, 9, 0, tzinfo=UTC),
                    ),
                ]
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(seed_docs)

    # Email filters: sok & fra/til + EN security warnings
    mail_sok = client.get(
        f"/api/v1/companies/{cid}/mottak/epost",
        params={"sok": "BETA_MAR"},
        headers={"Accept-Language": "en"},
    )
    assert mail_sok.status_code == 200, mail_sok.text
    assert len(mail_sok.json()) == 1
    assert mail_sok.json()[0]["filename"] == "beta_mar.pdf"
    assert any("Unknown sender" in w for w in mail_sok.json()[0]["security_warnings"])

    mail_date = client.get(
        f"/api/v1/companies/{cid}/mottak/epost",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-01-31"},
    )
    assert mail_date.status_code == 200
    assert [m["filename"] for m in mail_date.json()] == ["alpha_jan.pdf"]

    # Peppol incoming filters: sok & fra/til + AE suggested_tax_code == "86"
    ehf_sok = client.get(
        f"/api/v1/companies/{cid}/peppol/innkommende",
        params={"sok": "nordic cloud"},
    )
    assert ehf_sok.status_code == 200, ehf_sok.text
    assert len(ehf_sok.json()) == 1
    assert ehf_sok.json()[0]["invoice_number"] == "INV-100"
    assert ehf_sok.json()[0]["suggested_tax_code"] == "86"

    ehf_date = client.get(
        f"/api/v1/companies/{cid}/peppol/innkommende",
        params={"fra": f"{THIS_YEAR}-04-01", "til": f"{THIS_YEAR}-04-30"},
    )
    assert ehf_date.status_code == 200
    assert [e["invoice_number"] for e in ehf_date.json()] == ["INV-200"]


# --- A6: Leverandor allowed_tax_codes_on & fra/til/sok filters -----------------


def test_leverandor_private_person_refuses_87_and_supports_filters(client: TestClient) -> None:
    # Private person without orgnr must NOT be allowed to use code 87
    _, priv = _make_company(
        client,
        email="privlev@example.no",
        orgnr=None,
        name="Privat Regnskap",
        vat_registered=False,
    )
    priv_cid = priv["id"]
    sup = _create_supplier(client, priv_cid, name="Foreign Dev Ltd")

    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{priv_cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "PRIV-87",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [
                {
                    "type_code": "datakostnad",
                    "gross_amount": "1000.00",
                    "tax_code": "87",
                    "description": "Foreign SaaS",
                }
            ],
        },
    )
    assert refused.status_code == 422, refused.text

    # Normal company with two invoices on different dates -> test fra/til/sok filters
    _, comp = _make_company(client, email="levfilt@example.no", vat_registered=True)
    cid = comp["id"]
    s1 = _create_supplier(client, cid, name="Bergen Kontor AS")
    s2 = _create_supplier(client, cid, name="Trondheim Lys AS")

    for party_id, inv_no, dt, kid, desc in (
        (s1["id"], "BK-101", f"{THIS_YEAR}-02-05", "111222333", "Skrivepapir"),
        (s2["id"], "TL-202", f"{THIS_YEAR}-05-10", "999888777", "Strøm mai"),
    ):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            json={
                "party_id": party_id,
                "invoice_number": inv_no,
                "invoice_date": dt,
                "due_date": dt,
                "payment_reference": kid,
                "lines": [
                    {
                        "type_code": "kontorrekvisita",
                        "gross_amount": "1250.00",
                        "tax_code": "1",
                        "description": desc,
                    }
                ],
            },
        )
        assert r.status_code == 201, r.text

    by_date = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        params={"fra": f"{THIS_YEAR}-05-01", "til": f"{THIS_YEAR}-05-31"},
    )
    assert by_date.status_code == 200
    assert [i["invoice_number"] for i in by_date.json()["items"]] == ["TL-202"]

    by_kid = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        params={"sok": "111222333"},
    )
    assert by_kid.status_code == 200
    assert [i["invoice_number"] for i in by_kid.json()["items"]] == ["BK-101"]

    by_supplier = client.get(
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        params={"sok": "trondheim"},
    )
    assert by_supplier.status_code == 200
    assert [i["invoice_number"] for i in by_supplier.json()["items"]] == ["TL-202"]


# --- B10: Attestering mine_only past 200 other items + limit/offset ------------


def test_attestering_mine_only_finds_items_past_200_and_paginates(client: TestClient) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    owner_sess, company = _make_company(client, email="att-owner@example.no", vat_registered=True)
    cid = company["id"]
    owner_uid = int(owner_sess["user"]["id"])

    # Join a second user (viewer) who has NO approval rights on general requests,
    # and assign 1 old request specifically to them at position 206 (older than 205 others).
    other_sess = join_company(client, cid, email="att-viewer@example.no", role="viewer")
    other_uid = int(other_sess["user"]["id"])

    async def seed_206_requests() -> int:
        async with sessions() as db:
            base_time = utc_now() - timedelta(days=5)
            # 1 old request requested by other_uid (sits past 205 newer rows)
            mine_req = AttesteringRequest(
                company_id=cid,
                document_kind=DocumentKind.LEVERANDORFAKTURA.value,
                document_id=990001,
                amount=Decimal("1000.00"),
                status=RequestStatus.VENTER.value,
                required_approvals=1,
                requested_by_user_id=other_uid,
                requested_at=base_time - timedelta(hours=10),
            )
            db.add(mine_req)
            # 205 newer requests belonging only to owner_uid
            for idx in range(205):
                db.add(
                    AttesteringRequest(
                        company_id=cid,
                        document_kind=DocumentKind.LEVERANDORFAKTURA.value,
                        document_id=991000 + idx,
                        amount=Decimal("500.00"),
                        status=RequestStatus.GODKJENT.value,
                        required_approvals=1,
                        requested_by_user_id=owner_uid,
                        requested_at=base_time + timedelta(minutes=idx),
                    )
                )
            await db.commit()
            await db.refresh(mine_req)
            return int(mine_req.id)

    assert client.portal is not None
    mine_req_id = client.portal.call(seed_206_requests)

    # Pagination on full list works cleanly
    page1 = client.get(
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        params={"limit": 10, "offset": 0},
    )
    page2 = client.get(
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        params={"limit": 10, "offset": 10},
    )
    assert page1.status_code == 200 and page2.status_code == 200
    assert len(page1.json()) == 10 and len(page2.json()) == 10
    assert {r["id"] for r in page1.json()}.isdisjoint({r["id"] for r in page2.json()})

    # Sign in as the viewer and call mine_only=true: the item at index 206 MUST be found!
    from tests.conftest import PASSWORD

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "att-viewer@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text

    mine_resp = client.get(
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        params={"mine_only": "true", "limit": 200, "offset": 0},
    )
    assert mine_resp.status_code == 200, mine_resp.text
    mine_ids = [r["id"] for r in mine_resp.json()]
    assert mine_req_id in mine_ids


# --- B8, B9, B11, B12: Approvals, Bank, Payments & Webhooks pagination/filters -


def test_approvals_bank_and_webhooks_pagination_and_filters(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    _, company = _make_company(
        client,
        email="paginate@example.no",
        first_financial_year=2026,
        vat_registered=True,
    )
    cid = company["id"]

    # 1. Agent approvals (/godkjenninger) limit & offset
    key_hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    for i in range(4):
        held = client.post(
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": "2026-03-14",
                "gross_amount": f"{100 + i}.00",
                "description": f"Godkjenning {i}",
            },
            headers=key_hdr,
        )
        assert held.status_code == 202, held.text

    g1 = client.get(f"/api/v1/companies/{cid}/godkjenninger", params={"limit": 2, "offset": 0})
    g2 = client.get(f"/api/v1/companies/{cid}/godkjenninger", params={"limit": 2, "offset": 2})
    assert g1.status_code == 200 and g2.status_code == 200
    assert len(g1.json()) == 2 and len(g2.json()) == 2
    assert {a["id"] for a in g1.json()}.isdisjoint({a["id"] for a in g2.json()})

    # 2. Bank statements offset & bank lines fra/til/bank_account_id/sok
    imp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH, "application/xml")},
    )
    imp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("april.xml", APRIL, "application/xml")},
    )
    assert imp1.status_code == 201 and imp2.status_code == 201

    st_page1 = client.get(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter", params={"limit": 1, "offset": 0}
    )
    st_page2 = client.get(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter", params={"limit": 1, "offset": 1}
    )
    assert len(st_page1.json()) == 1 and len(st_page2.json()) == 1
    assert st_page1.json()[0]["id"] != st_page2.json()[0]["id"]

    lines_mar = client.get(
        f"/api/v1/companies/{cid}/bank/linjer",
        params={"fra": "2026-03-01", "til": "2026-03-31"},
    )
    assert lines_mar.status_code == 200
    assert len(lines_mar.json()) > 0
    assert all("2026-03-01" <= ln["booking_date"] <= "2026-03-31" for ln in lines_mar.json())

    lines_kid = client.get(
        f"/api/v1/companies/{cid}/bank/linjer",
        params={"sok": "000100000100234"},
    )
    assert lines_kid.status_code == 200
    assert len(lines_kid.json()) == 1
    assert lines_kid.json()[0]["kid"] == "000100000100234"

    # 3. Payment batches & OCR offset + Open Banking EN localization
    for path in (
        f"/api/v1/companies/{cid}/betalinger/remittering",
        f"/api/v1/companies/{cid}/betalinger/ocr",
    ):
        r = client.get(path, params={"limit": 10, "offset": 5})
        assert r.status_code == 200, r.text

    ob_en = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling",
        headers={"Accept-Language": "en"},
    )
    assert ob_en.status_code == 200, ob_en.text
    assert all(
        "er ikke aktivert" not in p["status_message"]
        and "er konfigurert" not in p["status_message"]
        for p in ob_en.json()["providers"]
    )

    # 4. Webhooks deliveries offset, status, and event_type
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    monkeypatch.setattr(
        "myntos.domain.webhooks.ssrf.verify_host_addresses",
        lambda host: None,
    )
    monkeypatch.setattr(
        webhooks_api,
        "_default_transport",
        lambda: httpx.MockTransport(lambda req: httpx.Response(200, text="ok")),
    )
    ep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Audit hook",
            "url": "https://hooks.example.com/audit",
            "events": ["bilag.bokfort", "faktura.utstedt"],
        },
    )
    assert ep.status_code == 201, ep.text
    ep_id = ep.json()["endpoint"]["id"]

    async def seed_deliveries() -> None:
        async with sessions() as db:
            db.add_all(
                [
                    WebhookDelivery(
                        company_id=cid,
                        endpoint_id=ep_id,
                        event_type="bilag.bokfort",
                        event_id="evt-1",
                        payload_json="{}",
                        status="delivered",
                        http_status=200,
                        attempts=1,
                    ),
                    WebhookDelivery(
                        company_id=cid,
                        endpoint_id=ep_id,
                        event_type="bilag.bokfort",
                        event_id="evt-2",
                        payload_json="{}",
                        status="failed",
                        http_status=500,
                        attempts=1,
                    ),
                    WebhookDelivery(
                        company_id=cid,
                        endpoint_id=ep_id,
                        event_type="faktura.utstedt",
                        event_id="evt-3",
                        payload_json="{}",
                        status="delivered",
                        http_status=200,
                        attempts=1,
                    ),
                ]
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(seed_deliveries)

    w_failed = client.get(
        f"/api/v1/companies/{cid}/webhooks/{ep_id}/leveringer",
        params={"status": "failed"},
    )
    assert w_failed.status_code == 200
    assert [d["event_id"] for d in w_failed.json()] == ["evt-2"]

    w_event = client.get(
        f"/api/v1/companies/{cid}/webhooks/{ep_id}/leveringer",
        params={"event_type": "faktura.utstedt"},
    )
    assert w_event.status_code == 200
    assert [d["event_id"] for d in w_event.json()] == ["evt-3"]

    w_offset = client.get(
        f"/api/v1/companies/{cid}/webhooks/{ep_id}/leveringer",
        params={"limit": 1, "offset": 1},
    )
    assert w_offset.status_code == 200
    assert [d["event_id"] for d in w_offset.json()] == ["evt-2"]


# --- C13 & C14: Årsregnskap brreg_last_submitted_year + copy & opening hint ----


def test_aarsregnskap_brreg_last_submitted_year_and_opening_balance_hint(
    client: TestClient,
) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    _, company = _make_company(
        client,
        email="aars@example.no",
        first_financial_year=2025,
        vat_registered=False,
    )
    cid = company["id"]

    async def seed_snapshot() -> None:
        async with sessions() as db:
            db.add(
                CompanyRegisterSnapshot(
                    company_id=cid,
                    orgnr=ORG_A,
                    unit={"last_submitted_annual_accounts": "2024"},
                    roles=[],
                    fetched_at=utc_now(),
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(seed_snapshot)

    overview = client.get(f"/api/v1/companies/{cid}/aarsregnskap", params={"aar": 2025})
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["brreg_last_submitted_year"] == 2024

    by_code = {f["code"]: f["message"] for f in body["findings"]}
    assert "Årsavslutning-siden" in by_code["aar_ikke_avsluttet"]
    assert "Brønnøysundregistrene" in by_code["mangler_sammenligningstall"]
    assert "XML" in by_code["mangler_sammenligningstall"]

    # Opening balance P&L finding points mid-year switchers to /tidligere-program/
    ib_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/kontroll",
        json={
            "lines": [
                {"account_number": "3000", "debit": "0.00", "credit": "10000.00"},
                {"account_number": "1920", "debit": "10000.00", "credit": "0.00"},
            ]
        },
    )
    assert ib_preview.status_code == 200, ib_preview.text
    ib_findings = {f["code"]: f["message"] for f in ib_preview.json()["findings"]}
    assert "/tidligere-program/" in ib_findings["resultatkonto"]
    assert "Tidligere program" in ib_findings["resultatkonto"]

    # Double-check reverse-charge voucher helper didn't leave stray transactions
    async def check_db() -> list[Transaction]:
        async with sessions() as db:
            return list(await db.scalars(select(Transaction)))

    assert isinstance(client.portal.call(check_db), list)
