"""Pass 6 security, HTML5 scope, MVA/autopost & validation regression tests for ``be-mottak``."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core import i18n as core_i18n
from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Account, Company, Party, Transaction
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import hints as mottak_hints
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak.autopost import evaluation as autopost_eval
from myntos.domain.mottak.autopost import gates as autopost_gates
from myntos.domain.mottak.autopost import posting as autopost_posting
from myntos.domain.mottak.autopost import rules as autopost_rules
from myntos.domain.mottak.autopost.types import IncomingLineForCoding
from myntos.domain.mottak.autopost_models import AutopostDecision, AutopostSourceKind
from myntos.domain.parter import warnings as parter_warnings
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
        key = f"audit-mottak-p6/{self._seq}/{filename}"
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


def _raw_email(*, auth_results: str, from_addr: str = "faktura@supplier.no") -> bytes:
    return (
        f"Authentication-Results: {auth_results}\r\n"
        f"From: {from_addr}\r\n"
        "To: test@myntos.no\r\n"
        "Subject: Faktura 2026-006\r\n"
        "Message-ID: <p6-auth@supplier.no>\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Faktura på 1 250,00 kr inkl. mva.\r\n"
    ).encode()


# ======================================================================================
# 1. RFC 8601 Authentication-Results: CFWS/comments around '=' and quoted escapes
# ======================================================================================


def test_auth_results_cfws_comments_around_equals_and_quoted_escapes() -> None:
    """Spaces/comments around '=' and escaped/unclosed quotes in propspec must fail closed."""
    # Misaligned properties with spaces or stripped RFC 5322 comments around '=' MUST fail closed.
    for ar in (
        "mx.cloudflare.net; dmarc=pass header.from = evil.example",
        "mx.cloudflare.net; dmarc=pass header.from(c)=evil.example",
        "mx.cloudflare.net; dmarc=pass header.from=(c)evil.example",
        'mx.cloudflare.net; dmarc=pass header.from="supplier\\ .no"',
        'mx.cloudflare.net; dmarc=pass header.from="evil\\"@supplier.no"',
        'mx.cloudflare.net; dmarc=pass header.from="supplier.no',
        "mx.cloudflare.net; dmarc=pass foo= header.from=evil.example",
        "mx.cloudflare.net; dmarc=pass header.from= policy.d=supplier.no",
    ):
        parsed = email_parser.parse_inbound_email(
            _raw_email(auth_results=ar),
            envelope_from="faktura@supplier.no",
        )
        assert parsed.dmarc_result is None, f"expected dmarc fail-closed for: {ar}"

    for ar in (
        "mx.cloudflare.net; spf=pass smtp.mailfrom = evil.example",
        "mx.cloudflare.net; spf=pass smtp.mailfrom(c)=evil.example",
        "mx.cloudflare.net; spf=pass smtp.helo = mail.evil.example",
        "mx.cloudflare.net; spf=pass smtp.helo(c)=mail.evil.example",
        'mx.cloudflare.net; spf=pass smtp.mailfrom="faktura\\ @supplier.no"',
    ):
        parsed = email_parser.parse_inbound_email(
            _raw_email(auth_results=ar),
            envelope_from="faktura@supplier.no",
        )
        assert parsed.spf_result is None, f"expected spf fail-closed for: {ar}"

    # Legitimate RFC 8601 CFWS around '=' and SRS '=' values MUST still align cleanly.
    ok_dkim = email_parser.parse_inbound_email(
        _raw_email(auth_results="mx.cloudflare.net; dkim=pass header.d = supplier.no"),
        envelope_from="faktura@supplier.no",
    )
    assert ok_dkim.dkim_result == "pass"
    assert ok_dkim.dkim_aligned is True

    ok_dmarc = email_parser.parse_inbound_email(
        _raw_email(auth_results="mx.cloudflare.net; dmarc=pass header.from = supplier.no"),
        envelope_from="faktura@supplier.no",
    )
    assert ok_dmarc.dmarc_result == "pass"

    ok_srs = email_parser.parse_inbound_email(
        _raw_email(
            auth_results=(
                "mx.cloudflare.net; "
                "spf=pass smtp.mailfrom = srs0=abc=xy=supplier.no=inv@supplier.no "
                "smtp.helo = mail.supplier.no"
            )
        ),
        envelope_from="srs0=abc=xy=supplier.no=inv@supplier.no",
    )
    assert ok_srs.spf_result == "pass"


# ======================================================================================
# 2. HTML extractor: HTML5 table/cell scope boundaries & </body>/</html> end tags
# ======================================================================================


def test_html_extractor_enforces_html5_table_scope_boundaries_and_body_html_endtags() -> None:
    """Stray outer end tags cannot unwind across table/cell boundaries or via </body>/</html>."""
    payloads = [
        ('<div><table style="display:none"><tr><td></div>LEAK_1</td></tr></table>', "LEAK_1"),
        ('<div><table style="display:none"></div><tr><td>LEAK_2</td></tr></table>', "LEAK_2"),
        ('<div><table><tr><td style="display:none"></div>LEAK_3</td></tr></table>', "LEAK_3"),
        (
            '<div><table><tr><td><span style="display:none"></div>LEAK_4</span></td></tr></table>',
            "LEAK_4",
        ),
        (
            '<table><tr><td><table style="display:none">'
            "<tr></td>LEAK_5</tr></table></td></tr></table>",
            "LEAK_5",
        ),
        ('<div><caption style="display:none"></div>LEAK_6</caption>', "LEAK_6"),
        ('<body><div style="display:none"></body>LEAK_7</div>', "LEAK_7"),
        ('<html><body><b style="display:none"></html>LEAK_8</b></body></html>', "LEAK_8"),
    ]
    for html_doc, leak in payloads:
        extracted = email_pdf.extract_readable_body_text(body_html=html_doc, body_text=None)
        assert leak not in extracted, f"{leak} leaked from {html_doc!r}: got {extracted!r}"

    # Legitimate receipt table with stray </div> inside a cell keeps visible cells intact.
    legit_html = (
        "<html><body><div>"
        "<table><tr><th>Beskrivelse</th><th>Beløp</th></tr>"
        "<tr><td><span>Abonnement</div> april</td><td>1 250,00 kr</td></tr>"
        "</table>"
        '<div style="display:none">SKJULT</div>'
        "<p>Takk for handelen</p>"
        "</div></body></html>"
    )
    out = email_pdf.extract_readable_body_text(body_html=legit_html, body_text=None)
    assert "Abonnement" in out
    assert "1 250,00 kr" in out
    assert "Takk for handelen" in out
    assert "SKJULT" not in out


# ======================================================================================
# 3. Autopost MVA/Brreg/EHF gates: unverified OMVENDT, indeterminate Brreg, EHF totals
# ======================================================================================


def test_autopost_holds_unverified_reverse_charge_indeterminate_brreg_and_ehf_totals_mismatch(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unverified reverse-charge, indeterminate Brreg VAT status, and EHF total mismatch hold."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        settings = await autopost_rules.update_settings(
            db,
            company=company,
            user_id=None,
            enabled=True,
            require_supplier_rule=True,
            require_vat_registered_supplier=True,
            book_as_supplier_invoice=True,
        )
        rule_rc = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="ForeignCloud",
            account_number="6810",
            tax_code="86",
        )
        rule_vat = await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_orgnr=CUSTOMER_ORGNR,
            account_number="6810",
            tax_code="1",
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="NullMvaEhf AS",
            account_number="6800",
            tax_code="0",
        )
        (
            valid_accounts,
            valid_tax_codes,
            active_dim_ids,
        ) = await autopost_gates._load_valid_purchase_accounts_and_tax(db, company)

        # A: Unverified scanned receipt / PDF (verify_printed_vat=False, vat_percent=None)
        #    matching a reverse-charge rule (code 86) MUST hold in both NB and EN!
        ev_rc_unverified_nb = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_rc],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EPOST,
            source_id=601,
            invoice_number="P6-RC-UNVERIFIED",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="ForeignCloud Inc",
            supplier_orgnr=None,
            currency="NOK",
            amount_nok=Decimal("1000.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Cloud",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("1000.00"),
                    vat_percent=None,
                )
            ],
            lines_match_total=True,
            verify_printed_vat=False,
        )
        assert ev_rc_unverified_nb.eligible is False
        assert any(
            "kunne ikke bekreftes for omvendt avgiftsplikt" in r
            for r in ev_rc_unverified_nb.hold_reasons
        )

        lang_tok = core_i18n._current_lang.set("en")
        try:
            ev_rc_unverified_en = await autopost_eval._evaluate_parsed_invoice(
                db,
                company=company,
                settings=settings,
                rules=[rule_rc],
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                active_dim_ids=active_dim_ids,
                source_kind=AutopostSourceKind.EPOST,
                source_id=602,
                invoice_number="P6-RC-UNVERIFIED-EN",
                invoice_date=date(THIS_YEAR, 4, 10),
                due_date=date(THIS_YEAR, 4, 24),
                supplier_name="ForeignCloud Inc",
                supplier_orgnr=None,
                currency="NOK",
                amount_nok=Decimal("1000.00"),
                is_credit_note=False,
                lines=[
                    IncomingLineForCoding(
                        line_id="1",
                        description="Cloud",
                        net_amount=Decimal("1000.00"),
                        vat_amount=Decimal("0.00"),
                        gross_amount=Decimal("1000.00"),
                        vat_percent=None,
                    )
                ],
                lines_match_total=True,
                verify_printed_vat=False,
            )
        finally:
            core_i18n._current_lang.reset(lang_tok)
        assert ev_rc_unverified_en.eligible is False
        assert any(
            "could not be verified on the invoice for reverse-charge" in r
            for r in ev_rc_unverified_en.hold_reasons
        )

        # B: Verified 0%-VAT document with code 86 remains ELIGIBLE!
        ev_rc_verified = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_rc],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EPOST,
            source_id=603,
            invoice_number="P6-RC-OK",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="ForeignCloud Inc",
            supplier_orgnr=None,
            currency="NOK",
            amount_nok=Decimal("1000.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Cloud",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                    gross_amount=Decimal("1000.00"),
                    vat_percent=Decimal("0.00"),
                )
            ],
            lines_match_total=True,
            verify_printed_vat=True,
            doc_vat_amount=Decimal("0.00"),
        )
        assert ev_rc_verified.eligible is True

        # C: Indeterminate Brreg result (registered_in_vat_register=None, status="ok") MUST hold!
        async def _indeterminate_check(
            orgnr: str, *, charges_vat: bool = False, lookup_fn: Any = None
        ) -> parter_warnings.CounterpartyCheckResult:
            _ = charges_vat, lookup_fn
            return parter_warnings.CounterpartyCheckResult(
                party_pk=None,
                party_name=None,
                party_type=None,
                orgnr=orgnr,
                checked=True,
                register_status="ok",
                registered_in_vat_register=None,
                bankrupt=False,
            )

        monkeypatch.setattr(parter_warnings, "check_orgnr", _indeterminate_check)
        ev_indet_brreg = await autopost_eval._evaluate_parsed_invoice(
            db,
            company=company,
            settings=settings,
            rules=[rule_vat],
            valid_accounts=valid_accounts,
            valid_tax_codes=valid_tax_codes,
            active_dim_ids=active_dim_ids,
            source_kind=AutopostSourceKind.EHF,
            source_id=604,
            invoice_number="P6-BRREG-NONE",
            invoice_date=date(THIS_YEAR, 4, 10),
            due_date=date(THIS_YEAR, 4, 24),
            supplier_name="Uavklart AS",
            supplier_orgnr=CUSTOMER_ORGNR,
            currency="NOK",
            amount_nok=Decimal("1250.00"),
            is_credit_note=False,
            lines=[
                IncomingLineForCoding(
                    line_id="1",
                    description="Lisens",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                    gross_amount=Decimal("1250.00"),
                    vat_percent=Decimal("25.00"),
                )
            ],
            lines_match_total=True,
            verify_printed_vat=True,
            doc_vat_amount=Decimal("250.00"),
        )
        assert ev_indet_brreg.eligible is False
        assert any("mva-registrering" in r for r in ev_indet_brreg.hold_reasons)

        # D: EHF with net + vat != gross on a tax_code="0" rule MUST hold (BR-CO-15),
        #    while matching net + vat == gross stays ELIGIBLE!
        now = utc_now()
        ehf_bad_totals = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p6-ehf-bad-totals",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P6-EHF-BAD-TOTALS",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="NullMvaEhf AS",
            seller_peppol_id="0192:000000000",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1500.00"),
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml="<Invoice/>",
            ehf_sha256="e" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        ehf_good_totals = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p6-ehf-good-totals",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P6-EHF-GOOD-TOTALS",
            issue_date=date(THIS_YEAR, 4, 11),
            due_date=date(THIS_YEAR, 4, 25),
            seller_name="NullMvaEhf AS",
            seller_peppol_id="0192:000000000",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("1000.00"),
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml="<Invoice/>",
            ehf_sha256="f" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add_all([ehf_bad_totals, ehf_good_totals])
        await db.flush()

        preview = await autopost_eval.preview_incoming_batch(
            db, storage=None, company=company, source_kind=AutopostSourceKind.EHF
        )
        by_inv = {item.invoice_number: item for item in preview.items}
        assert by_inv["P6-EHF-BAD-TOTALS"].eligible is False
        assert any("Sum netto + mva" in r for r in by_inv["P6-EHF-BAD-TOTALS"].hold_reasons)
        assert by_inv["P6-EHF-GOOD-TOTALS"].eligible is True

    in_app(client, _run)


# ======================================================================================
# 4. Autopost Phase 2 drift guard (deactivated account) & EHF Bidi/control sanitisation
# ======================================================================================


def test_autopost_phase2_holds_on_concurrent_account_deactivation_and_sanitises_ehf_bidi(
    client: TestClient,
) -> None:
    """Concurrent account deactivation holds cleanly without KeyError; EHF Bidi chars stripped."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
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
            supplier_name_contains="BidiLeverandør",
            account_number="6800",
            tax_code="0",
        )
        await autopost_rules.create_rule(
            db,
            company=company,
            user_id=None,
            supplier_name_contains="DriftKonto AS",
            account_number="6810",
            tax_code="0",
        )
        now = utc_now()

        # 1) EHF with Bidi override (\u202e) and control char (\x07) in seller/invoice/KID
        ehf_xml_bidi = f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>P6-BIDI-1</cbc:ID>
  <cbc:IssueDate>{THIS_YEAR}-04-12</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty><cac:Party><cac:PartyLegalEntity>
    <cbc:RegistrationName>BidiLeverandør AS</cbc:RegistrationName>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="NOK">500.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="NOK">500.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="NOK">500.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>"""
        ehf_bidi = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p6-bidi-ehf",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P6-\u202eBIDI-\x071",
            issue_date=date(THIS_YEAR, 4, 12),
            due_date=date(THIS_YEAR, 4, 26),
            seller_name="BidiLeverandør\u202e \x07AS",
            seller_peppol_id="0192:000000001",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("500.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("500.00"),
            payment_reference="KID\u202e12345\x07",
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml=ehf_xml_bidi,
            ehf_sha256=hashlib.sha256(ehf_xml_bidi.encode()).hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add(ehf_bidi)
        await db.commit()

        storage_bidi = _MemoryStorage()
        res_bidi = await autopost_posting.run_autopost_batch(
            db,
            storage_bidi,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_bidi.id],
            commit=True,
        )
        assert res_bidi.booked_count == 1
        entry = res_bidi.entries[0]
        assert "\u202e" not in entry.supplier_name
        assert "\x07" not in entry.supplier_name
        assert entry.supplier_invoice_id is not None
        inv = await db.get(SupplierInvoice, entry.supplier_invoice_id)
        assert inv is not None
        assert inv.invoice_number == "P6-BIDI-1"
        assert inv.payment_reference == "KID12345"
        party = await db.get(Party, inv.party_id)
        assert party is not None
        assert party.name == "BidiLeverandør AS"
        tx = await db.get(Transaction, inv.transaction_pk)
        assert tx is not None
        assert "\u202e" not in tx.description
        assert "\x07" not in tx.description

        # 2) Simulate account 6810 being deactivated DURING Phase 1 R2 upload before Phase 2!
        ehf_drift = PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="p6-drift-ehf",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="P6-DRIFT-6810",
            issue_date=date(THIS_YEAR, 4, 13),
            due_date=date(THIS_YEAR, 4, 27),
            seller_name="DriftKonto AS",
            seller_peppol_id="0192:000000002",
            seller_orgnr=None,
            currency="NOK",
            net_amount=Decimal("300.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("300.00"),
            lines_json="[]",
            tax_subtotals_json="[]",
            ehf_xml=ehf_xml_bidi,
            ehf_sha256=hashlib.sha256(b"p6-drift").hexdigest(),
            status=IncomingStatus.NY,
            received_at=now,
        )
        db.add(ehf_drift)
        await db.commit()

        class _DeactivatingStorage(_MemoryStorage):
            def __init__(self) -> None:
                super().__init__()
                self.triggered = False

            async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
                key = await super().save(
                    content=content, filename=filename, content_type=content_type
                )
                if not self.triggered:
                    self.triggered = True
                    acc = await db.scalar(
                        select(Account).where(
                            Account.company_id == cid, Account.account_number == "6810"
                        )
                    )
                    assert acc is not None
                    acc.is_active = False
                    await db.commit()
                return key

        drift_storage = _DeactivatingStorage()
        res_drift = await autopost_posting.run_autopost_batch(
            db,
            drift_storage,
            company=company,
            user_id=None,
            source_kind=AutopostSourceKind.EHF,
            ehf_ids=[ehf_drift.id],
            commit=True,
        )
        assert res_drift.booked_count == 0
        assert res_drift.failed_count == 0
        assert res_drift.held_count == 1
        assert res_drift.entries[0].decision == AutopostDecision.HOLDT_TILBAKE.value
        assert "deaktivert" in res_drift.entries[0].reason
        # Unused pre-uploaded blobs from Phase 1 must be cleaned up.
        assert drift_storage.blobs == {}
        assert len(drift_storage.deleted) >= 1

    in_app(client, _run)


# ======================================================================================
# 5. Composite booking total bound & hints foreign currency / whitespace normalisation
# ======================================================================================


def test_mottak_composite_total_cap_and_hints_declared_foreign_currency(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized composite sums return 422; hints respect declared foreign currency and ' nok '."""
    cid: int = signed_in_company(client)["id"]
    upload = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("cap.pdf", _MINIMAL_PDF, "application/pdf"))],
    )
    assert upload.status_code == 201, upload.text
    mail_id = int(upload.json()[0]["id"])

    # Two lines each below _MAX_MONEY_AMOUNT (1e15) whose sum exceeds 1e15 -> 422 before DB/R2.
    overflow_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "occurred_on": _BOOK_DATE,
            "description": "Overflow composite",
            "lines": [
                {"type_code": "kontorrekvisita", "gross_amount": "900000000000000.00"},
                {"type_code": "datakostnad", "gross_amount": "900000000000000.00"},
            ],
        },
    )
    assert overflow_resp.status_code == 422
    assert "for stort" in overflow_resp.text.lower()

    # Hints: explicit document-level foreign currency header blocks unlabeled total regex.
    monkeypatch.setattr(ext, "interpret_mail_pdf", lambda *_a, **_kw: None)
    eur_hints = mottak_hints.extract_hints_from_text(
        text="Invoice #42\nCurrency: EUR\nSome long description line here\nTotal: 500.00\n",
        filename="inv.pdf",
    )
    assert eur_hints.gross_amount is None

    # Hints: explicit 'kr' on the total line still extracts NOK even if Valuta appears elsewhere.
    nok_explicit = mottak_hints.extract_hints_from_text(
        text="Valuta: USD (omregnet til NOK)\nTotalt å betale: 1 250,00 kr\n",
        filename="inv.pdf",
    )
    assert nok_explicit.gross_amount == Decimal("1250.00")

    # Hints: whitespace-padded lowercase " nok " from interpret_mail_pdf is treated as NOK.
    monkeypatch.setattr(
        ext,
        "interpret_mail_pdf",
        lambda *_a, **_kw: ext.MailPdfReading(
            seller_name="Norsk Leverandør AS",
            currency_code=" nok ",
            gross_amount=Decimal("750.00"),
            invoice_date=date(THIS_YEAR, 4, 15),
        ),
    )
    padded_nok = mottak_hints.extract_hints_from_text(
        text="Norsk Leverandør AS\nTotalt 750,00\n",
        filename="norsk.pdf",
    )
    assert padded_nok.gross_amount == Decimal("750.00")
