"""Pass 4 security, accounting sign-integrity, VAT compliance & HTML5 tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import private_outlay as mottak_private_outlay
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import gates as autopost_gates
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mottak.errors import MailDocumentInvalidError
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
)
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import ObjectNotFoundError
from tests.conftest import write
from tests.test_faktura_api import CUSTOMER_ORGNR, THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app

_MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
_BOOK_DATE = f"{THIS_YEAR}-04-15"


class _MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self._seq = 0

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        _ = content_type
        self._seq += 1
        key = f"audit-mottak-p4/{self._seq}/{filename}"
        self.blobs[key] = content
        return key

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        _ = content_type
        self.blobs[key] = content

    async def load(self, key: str) -> bytes:
        if key not in self.blobs:
            raise ObjectNotFoundError(key)
        return self.blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


def _upload_mail(client: TestClient, cid: int, filename: str = "kreditnota.pdf") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", (filename, _MINIMAL_PDF, "application/pdf"))],
        data={"note": "Leverandør kreditnota"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()[0]["id"])


def _voucher_totals(
    client: TestClient, cid: int, voucher_id: int
) -> dict[str, tuple[Decimal, Decimal]]:
    """Aggregate ``(debit, credit)`` totals per account number for ``voucher_id``."""
    resp = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR})
    assert resp.status_code == 200, resp.text
    for row in resp.json()["vouchers"]:
        if row["id"] == voucher_id:
            totals: dict[str, tuple[Decimal, Decimal]] = {}
            for line in row["lines"]:
                acc = str(line["account_number"])
                prev_d, prev_c = totals.get(acc, (Decimal("0.00"), Decimal("0.00")))
                totals[acc] = (prev_d + Decimal(line["debit"]), prev_c + Decimal(line["credit"]))
            return totals
    raise AssertionError(f"voucher {voucher_id} not found")


# ======================================================================================
# 1. Credit-note sign preservation on paid cash-flow, composite, and private outlays
# ======================================================================================


def test_mail_book_credit_note_preserves_refund_sign_across_paid_composite_and_private(
    client: TestClient,
) -> None:
    """is_credit_note=True must reverse expense & VAT rather than booking a second purchase."""
    cid: int = signed_in_company(client)["id"]

    # 1) Paid single-line credit note with outflow type_code="varekjop"
    mail_1 = _upload_mail(client, cid, "cn-paid.pdf")
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_1}/bokfor",
        json={
            "type_code": "varekjop",
            "occurred_on": _BOOK_DATE,
            "gross_amount": "1250.00",
            "tax_code": "1",
            "is_credit_note": True,
            "as_supplier_invoice": False,
            "description": "Kreditnota varekjøp",
        },
    )
    assert r1.status_code == 201, r1.text
    by_acc_1 = _voucher_totals(client, cid, r1.json()["voucher_id"])
    assert by_acc_1["4000"] == (Decimal("0.00"), Decimal("1000.00"))
    assert by_acc_1["2710"] == (Decimal("0.00"), Decimal("250.00"))
    assert by_acc_1["1920"] == (Decimal("1250.00"), Decimal("0.00"))

    # 2) Paid composite credit note with two outflow lines
    mail_2 = _upload_mail(client, cid, "cn-composite.pdf")
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_2}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "is_credit_note": True,
            "as_supplier_invoice": False,
            "description": "Sammensatt kreditnota",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "1000.00", "tax_code": "1"},
                {"type_code": "datakostnad", "gross_amount": "250.00", "tax_code": "1"},
            ],
        },
    )
    assert r2.status_code == 201, r2.text
    by_acc_2 = _voucher_totals(client, cid, r2.json()["voucher_id"])
    assert by_acc_2["4000"] == (Decimal("0.00"), Decimal("800.00"))
    assert by_acc_2["6810"] == (Decimal("0.00"), Decimal("200.00"))
    assert by_acc_2["2710"] == (Decimal("0.00"), Decimal("250.00"))
    assert by_acc_2["1920"] == (Decimal("1250.00"), Decimal("0.00"))

    # 3) Private outlay single-line credit note -> reduces company debt on 2910/2060 (DEBIT contra)
    mail_3 = _upload_mail(client, cid, "cn-private.pdf")
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_3}/bokfor",
        json={
            "type_code": "varekjop",
            "occurred_on": _BOOK_DATE,
            "gross_amount": "625.00",
            "tax_code": "1",
            "is_credit_note": True,
            "paid_privately": True,
            "paid_by_role": "ansatt",
            "paid_by_name": "Ola Nordmann",
            "description": "Refusjon til privat kort",
        },
    )
    assert r3.status_code == 201, r3.text
    by_acc_3 = _voucher_totals(client, cid, r3.json()["voucher_id"])
    assert by_acc_3["4000"] == (Decimal("0.00"), Decimal("500.00"))
    assert by_acc_3["2710"] == (Decimal("0.00"), Decimal("125.00"))
    assert by_acc_3["2910"] == (Decimal("625.00"), Decimal("0.00"))

    # 4) Private outlay composite credit note
    mail_4 = _upload_mail(client, cid, "cn-private-comp.pdf")
    r4 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_4}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "is_credit_note": True,
            "paid_privately": True,
            "paid_by_role": "ansatt",
            "description": "Sammensatt refusjon privat",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "500.00", "tax_code": "1"},
                {"type_code": "kontorrekvisita", "gross_amount": "125.00", "tax_code": "1"},
            ],
        },
    )
    assert r4.status_code == 201, r4.text
    by_acc_4 = _voucher_totals(client, cid, r4.json()["voucher_id"])
    assert by_acc_4["4000"] == (Decimal("0.00"), Decimal("400.00"))
    assert by_acc_4["6800"] == (Decimal("0.00"), Decimal("100.00"))
    assert by_acc_4["2710"] == (Decimal("0.00"), Decimal("125.00"))
    assert by_acc_4["2910"] == (Decimal("625.00"), Decimal("0.00"))

    # 5) Category without a refusjon_* twin is refused cleanly with translated EN message
    mail_5 = _upload_mail(client, cid, "cn-lonn.pdf")
    r5 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_5}/bokfor",
        json={
            "type_code": "lonn",
            "occurred_on": _BOOK_DATE,
            "gross_amount": "500.00",
            "is_credit_note": True,
            "as_supplier_invoice": False,
        },
        headers={"Accept-Language": "en"},
    )
    assert r5.status_code == 422
    assert r5.json()["code"] == "mail_document_invalid"
    assert "cannot be used for a credit note in cash-flow booking" in r5.json()["detail"]

    # 6) Whitespace-only line account_number cannot bypass private outlay contra-account check
    async def _check_ws_contra(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        with pytest.raises(MailDocumentInvalidError, match="2910"):
            await mottak_private_outlay.record_private_outlay(
                db,
                company=company,
                occurred_on=date(THIS_YEAR, 4, 15),
                description="Self contra test",
                gross_amount=Decimal("100.00"),
                type_code="annen_kostnad",
                account_number="2910",
                tax_code="0",
                lines=None,
                party_id=None,
                dimension_value_ids=(),
                is_credit_note=False,
                paid_by_role="ansatt",
                paid_by_name="Ola",
                created_by_user_id=None,
            )

    in_app(client, _check_ws_contra)


# ======================================================================================
# 2. Autopost: negative-total EHF FAKTURA, mixed signs, PrepaidAmount & negative PDF
# ======================================================================================


def test_autopost_ehf_negative_factura_mixed_signs_and_prepaid_amount(
    client: TestClient,
) -> None:
    """Negative-total EHF FAKTURA books as credit note; mixed signs & PrepaidAmount hold."""
    cid: int = signed_in_company(client)["id"]

    prepaid_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>P4-PREPAID-1</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-04-12</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>Sky Leverandør AS</cbc:RegistrationName>
    <cbc:CompanyID>{CUSTOMER_ORGNR}</cbc:CompanyID>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>
    <cbc:PrepaidAmount currencyID="NOK">1250.00</cbc:PrepaidAmount>
    <cbc:PayableAmount currencyID="NOK">0.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>"""

    neg_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>P4-NEG-FAK-1</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-04-10</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>Sky Leverandør AS</cbc:RegistrationName>
    <cbc:CompanyID>{CUSTOMER_ORGNR}</cbc:CompanyID>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">-1000.00</cbc:TaxExclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">-1250.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>"""

    async def _run(db: AsyncSession) -> int:
        company = await db.get(Company, cid)
        assert company is not None
        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6810",
            tax_code="1",
        )
        now = utc_now()

        # A: Negative-total UBL Invoice 380 (FAKTURA) with negative 25% line -> credit note!
        ehf_neg_fak = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p4-neg-fak-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P4-NEG-FAK-1",
            issue_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("-1000.00"),
            vat_amount=Decimal("-250.00"),
            gross_amount=Decimal("-1250.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kreditering skyabonnement",
                        "net_amount": "-1000.00",
                        "vat_percent": "25",
                    }
                ]
            ),
            ehf_xml=neg_xml,
            ehf_sha256=hashlib.sha256(neg_xml.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )

        # B: Small negative-total UBL Invoice with 15% line vs 25% rule -> MUST hold!
        ehf_neg_15 = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p4-neg-15",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P4-NEG-15",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("-4.00"),
            vat_amount=Decimal("-0.60"),
            gross_amount=Decimal("-4.60"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Kreditert kaffe",
                        "net_amount": "-4.00",
                        "vat_percent": "15",
                    }
                ]
            ),
            ehf_xml="<Invoice/>",
            ehf_sha256="b" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # C: Conflicting signs (gross +750, net +1000, vat -250) -> MUST hold!
        ehf_mixed_sign = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p4-mixed-sign",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P4-MIXED-SIGN",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("-250.00"),
            gross_amount=Decimal("750.00"),
            lines_json="[]",
            ehf_xml="<Invoice/>",
            ehf_sha256="c" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )

        # D: PrepaidAmount > 0 -> MUST hold to prevent double payment on 2400!
        ehf_prepaid = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p4-prepaid-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P4-PREPAID-1",
            issue_date=date(THIS_YEAR, 4, 12),
            due_date=date(THIS_YEAR, 4, 26),
            seller_name="Sky Leverandør AS",
            seller_peppol_id=f"0192:{CUSTOMER_ORGNR}",
            seller_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
            gross_amount=Decimal("1250.00"),
            lines_json=json.dumps(
                [
                    {
                        "line_id": "1",
                        "description": "Forhåndsbetalt sky",
                        "net_amount": "1000.00",
                        "vat_percent": "25",
                    }
                ]
            ),
            ehf_xml=prepaid_xml,
            ehf_sha256=hashlib.sha256(prepaid_xml.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )

        db.add_all([ehf_neg_fak, ehf_neg_15, ehf_mixed_sign, ehf_prepaid])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        by_inv = {item.invoice_number: item for item in preview.items}

        assert by_inv["P4-NEG-FAK-1"].is_credit_note is True
        assert by_inv["P4-NEG-FAK-1"].eligible is True

        assert by_inv["P4-NEG-15"].is_credit_note is True
        assert by_inv["P4-NEG-15"].eligible is False
        assert any("Mva-satsen på fakturaen" in r for r in by_inv["P4-NEG-15"].hold_reasons)

        assert by_inv["P4-MIXED-SIGN"].eligible is False
        assert any("motstridende fortegn" in r for r in by_inv["P4-MIXED-SIGN"].hold_reasons)

        assert by_inv["P4-PREPAID-1"].eligible is False
        assert any("forhåndsbetalt beløp" in r for r in by_inv["P4-PREPAID-1"].hold_reasons)

        # Verify P4-NEG-FAK-1 is held when book_as_supplier_invoice=False (cash-flow mode)
        await autopost_rules.update_settings(
            db, company=company, user_id=None, book_as_supplier_invoice=False
        )
        preview_cf = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        neg_cf = next(i for i in preview_cf.items if i.invoice_number == "P4-NEG-FAK-1")
        assert neg_cf.eligible is False
        assert any("Leverandørkreditnota" in r for r in neg_cf.hold_reasons)

        # Switch back to AP mode and verify P4-NEG-FAK-1 actually posts as a CREDIT NOTE
        await autopost_rules.update_settings(
            db, company=company, user_id=None, book_as_supplier_invoice=True
        )
        await db.commit()

        storage = _MemoryStorage()
        run_res = await autopost_posting.run_autopost_batch(
            db,
            storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_neg_fak.id],
            commit=True,
        )
        assert run_res.booked_count == 1
        tx_pk = run_res.entries[0].transaction_pk
        assert tx_pk is not None
        return int(tx_pk)

    booked_tx_pk = in_app(client, _run)
    lines_by_acc = _voucher_totals(client, cid, booked_tx_pk)
    # Supplier credit note: DEBIT 2400, CREDIT 6810, CREDIT 2710!
    assert lines_by_acc["2400"] == (Decimal("1250.00"), Decimal("0.00"))
    assert lines_by_acc["6810"] == (Decimal("0.00"), Decimal("1000.00"))
    assert lines_by_acc["2710"] == (Decimal("0.00"), Decimal("250.00"))


# ======================================================================================
# 3. Autopost mail: require printed VAT for input-VAT deduction + exact orgnr boundary
# ======================================================================================


def test_autopost_mail_holds_unverified_input_vat_negative_pdf_and_bank_acct_orgnr_collision(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mail autopost holds input-VAT rules without printed VAT and rejects orgnr collisions."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        assert company.orgnr is not None
        storage = _MemoryStorage()

        await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=False,
            book_as_supplier_invoice=True,
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="Skann Leverandør",
            account_number="6810",
            tax_code="1",
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="MvaFri Leverandør",
            account_number="6810",
            tax_code="0",
        )

        # A: Unread scan (no reading -> verify_printed_vat=False, vat_percent=None)
        #    claiming input VAT code 1 -> MUST hold under merverdiavgiftsloven § 8-1!
        key_scan = await storage.save(
            content=_MINIMAL_PDF, filename="scan.pdf", content_type="application/pdf"
        )
        doc_scan_vat = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:p4-scan-vat",
            attachment_index=0,
            sender_email="eier@firma.no",
            envelope_from="eier@firma.no",
            recipient_address="test@myntos.no",
            subject="Skann Leverandør AS faktura",
            filename="scan.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="1" * 64,
            storage_key=key_scan,
            hint_gross_amount=Decimal("1000.00"),
            hint_date=date(THIS_YEAR, 4, 15),
            hint_vendor="Skann Leverandør AS",
            hint_invoice_number="SCAN-1",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )

        # B: Unread scan with tax_code="0" (zero VAT deduction) -> STILL eligible!
        key_zero = await storage.save(
            content=_MINIMAL_PDF, filename="zero.pdf", content_type="application/pdf"
        )
        doc_scan_zero = IncomingMailDocument(
            company_id=company.id,
            source_kind=MailDocumentSource.OPPLASTING.value,
            message_id="upload:p4-scan-zero",
            attachment_index=0,
            sender_email="eier@firma.no",
            envelope_from="eier@firma.no",
            recipient_address="test@myntos.no",
            subject="MvaFri Leverandør AS faktura",
            filename="zero.pdf",
            content_type="application/pdf",
            byte_size=len(_MINIMAL_PDF),
            sha256="2" * 64,
            storage_key=key_zero,
            hint_gross_amount=Decimal("1000.00"),
            hint_date=date(THIS_YEAR, 4, 15),
            hint_vendor="MvaFri Leverandør AS",
            hint_invoice_number="ZERO-1",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add_all([doc_scan_vat, doc_scan_zero])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db, storage=storage, company=company, source_kind=AutopostSourceKind.EPOST
        )
        by_inv = {item.invoice_number: item for item in preview.items}
        assert by_inv["SCAN-1"].eligible is False
        assert any("kunne ikke bekreftes" in r for r in by_inv["SCAN-1"].hold_reasons)
        assert by_inv["ZERO-1"].eligible is True

        # C: Negative-total PDF where reading.is_credit_note=False must still flip is_credit_note
        async def _fake_extract(_raw: bytes, **kwargs: Any) -> bilag_text.ExtractedText:
            return bilag_text.ExtractedText(text="Faktura -1250,00 kr", page_count=1, title="")

        def _fake_interpret(*_args: Any, **_kwargs: Any) -> ext.MailPdfReading:
            return ext.MailPdfReading(
                seller_name="Skann Leverandør AS",
                gross_amount=Decimal("-1250.00"),
                net_amount=Decimal("-1000.00"),
                vat_amount=Decimal("-250.00"),
                vat_rate=Decimal("0.25"),
                invoice_date=date(THIS_YEAR, 4, 15),
                invoice_number="NEG-PDF-1",
                is_credit_note=False,
            )

        monkeypatch.setattr(bilag_text, "extract_text_isolated", _fake_extract)
        monkeypatch.setattr(ext, "interpret_mail_pdf", _fake_interpret)

        settings = await autopost_rules.get_settings(db, company=company)
        rules = await autopost_rules.list_rules(db, company=company, active_only=True)
        (
            valid_accounts,
            valid_tax_codes,
            active_dim_ids,
        ) = await autopost_gates._load_valid_purchase_accounts_and_tax(db, company)
        ev_neg = await autopost_eval._evaluate_mail_document(
            db,
            storage,
            company=company,
            settings=settings,
            rules=rules,
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            mail_doc=doc_scan_vat,
            member_emails=frozenset(),
            allowed_senders=[],
        )
        assert ev_neg.is_credit_note is True
        assert ev_neg.eligible is True

        # D: own_orgnr embedded inside an 11-digit bank account number must NOT silence
        #    _mail_buyer_mismatch_reason when the PDF is addressed to a different person!
        own_digits = company.orgnr
        bank_embedding_orgnr = f"12{own_digits[:2]}.{own_digits[2:4]}.{own_digits[4:]}"
        fake_reading = ext.MailPdfReading(
            seller_name="Ukjent Selger AS",
            buyer_name="Privatperson Ola Hansen",
            orgnrs=(CUSTOMER_ORGNR,),
        )
        mismatch_reason = autopost_gates._mail_buyer_mismatch_reason(
            company,
            fake_reading,
            f"Til: Privatperson Ola Hansen\nKontonummer: {bank_embedding_orgnr}",
            is_en=False,
        )
        assert mismatch_reason is not None
        assert "Privatperson Ola Hansen" in mismatch_reason

        # While the company's actual spaced orgnr still matches properly:
        spaced_own = f"{own_digits[:3]} {own_digits[3:6]} {own_digits[6:]}"
        matched_reason = autopost_gates._mail_buyer_mismatch_reason(
            company,
            fake_reading,
            f"Til: Privatperson Ola Hansen\nOrg.nr: NO {spaced_own} MVA",
            is_en=False,
        )
        assert matched_reason is None

    in_app(client, _run)


# ======================================================================================
# 4. HTML extractor: HTML5 <p> implicit-close differential & CSS comment/!important/zero-box
# ======================================================================================


def test_html_extractor_blocks_p_differential_and_css_obfuscation_in_linear_time() -> None:
    """HTML5 <p> differentials and obfuscated hidden styles never leak attacker text."""
    # 1) HTML5 <p> implicit close before hidden <div> / <hr> / nested <div>
    p_direct = '<p>Topp<div style="display:none"></p>P_DIRECT_INJECTION</div><p>Bunn 100 kr</p>'
    out_direct = email_pdf.extract_readable_body_text(body_html=p_direct, body_text=None)
    assert "P_DIRECT_INJECTION" not in out_direct
    assert "Topp" in out_direct
    assert "Bunn 100 kr" in out_direct

    p_nested = (
        '<p><div><div style="display:none"></p>P_NESTED_INJECTION</div></div><p>Ekte 250 kr</p>'
    )
    out_nested = email_pdf.extract_readable_body_text(body_html=p_nested, body_text=None)
    assert "P_NESTED_INJECTION" not in out_nested
    assert "Ekte 250 kr" in out_nested

    p_hr = '<p>Del 1<hr><div style="display:none"></p>P_HR_INJECTION</div><p>Del 2</p>'
    out_hr = email_pdf.extract_readable_body_text(body_html=p_hr, body_text=None)
    assert "P_HR_INJECTION" not in out_hr
    assert "Del 1" in out_hr
    assert "Del 2" in out_hr

    # 2) CSS comments, !important without space, decimal zeros, and overflow:hidden zero-box
    obfuscated = (
        '<div style="/*x*/display:none">CSS_COMMENT_BEFORE</div>'
        '<div style="display:/*x*/none">CSS_COMMENT_MID</div>'
        '<span style="opacity:0!important">OPACITY_IMPORTANT</span>'
        '<span style="font-size:0!important">FONTSIZE_IMPORTANT</span>'
        '<span style="font-size:0px!important">FONTSIZE_PX_IMPORTANT</span>'
        '<span style="max-height:0!important">MAXHEIGHT_IMPORTANT</span>'
        '<span style="font-size:0.0px">FONTSIZE_DECIMAL_ZERO</span>'
        '<div style="height:0;overflow:hidden">ZERO_HEIGHT_OVERFLOW</div>'
        '<div style="width:0px;overflow:hidden!important">ZERO_WIDTH_OVERFLOW</div>'
        '<div style="height:0">VISIBLE_WITHOUT_OVERFLOW_HIDDEN</div>'
        "<ul><li>Vare A<li>Vare B</ul>"
    )
    out_obf = email_pdf.extract_readable_body_text(body_html=obfuscated, body_text=None)
    for forbidden in (
        "CSS_COMMENT_BEFORE",
        "CSS_COMMENT_MID",
        "OPACITY_IMPORTANT",
        "FONTSIZE_IMPORTANT",
        "FONTSIZE_PX_IMPORTANT",
        "MAXHEIGHT_IMPORTANT",
        "FONTSIZE_DECIMAL_ZERO",
        "ZERO_HEIGHT_OVERFLOW",
        "ZERO_WIDTH_OVERFLOW",
    ):
        assert forbidden not in out_obf
    assert "VISIBLE_WITHOUT_OVERFLOW_HIDDEN" in out_obf
    assert "- Vare A" in out_obf
    assert "- Vare B" in out_obf

    # 3) Adversarial unclosed CSS comments inside style= must run in O(N) time
    evil_css = f'<div style="{"/*" * 40_000}display:none">X</div><p>Synlig slutt</p>'
    t0 = time.monotonic()
    out_evil = email_pdf.extract_readable_body_text(body_html=evil_css, body_text=None)
    assert time.monotonic() - t0 < 1.5
    assert "Synlig slutt" in out_evil


# ======================================================================================
# 5. Date-max query boundary & NUL/Bidi description sanitisation on booking
# ======================================================================================


def test_list_mail_date_max_and_control_only_booking_description(client: TestClient) -> None:
    """?til=9999-12-31 must return 200 (never OverflowError 500) and NUL/Bidi desc falls back."""
    cid: int = signed_in_company(client)["id"]
    mail_id = _upload_mail(client, cid, "kvittering-p4.pdf")

    resp_max = client.get(
        f"/api/v1/companies/{cid}/mottak/epost",
        params={"til": "9999-12-31"},
    )
    assert resp_max.status_code == 200, resp_max.text
    assert any(item["id"] == mail_id for item in resp_max.json())

    # NUL / Bidi-only description must cleanly fall back to subject rather than 500 or inject RLO.
    book_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": _BOOK_DATE,
            "gross_amount": "125.00",
            "tax_code": "0",
            "description": "\x00\u202e\u200f",
        },
    )
    assert book_resp.status_code == 201, book_resp.text
    vid = book_resp.json()["voucher_id"]
    bilag_resp = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR})
    voucher = next(v for v in bilag_resp.json()["vouchers"] if v["id"] == vid)
    assert "\x00" not in voucher["description"]
    assert "\u202e" not in voucher["description"]
    assert voucher["description"] == "Leverandør kreditnota"
