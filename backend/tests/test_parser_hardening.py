"""Regression tests for parser, Decimal, CSV, XML, and PDF hardening fixes.

Covers every confirmed edge case across:
1. A-melding PDF parser (Unicode minus, metadata/date/percentage/KID exclusions,
   due/print date filtering, multi-page A07 PDF extraction up to 50 pages) and
   XML BOM/whitespace stripping (A07 XML + camt.054 OCR) + OCR import pagination.
2. Corporate card CSV parser (single-column ``Belastet`` sign preservation,
   multi-dot European thousands).
3. MVA Altinn Dialogporten matcher (prior-year receipt filed in new year,
   earliest-month matching for ``MAANED``).
4. Extended expense spreadsheet import (reverse-charge ``86``/``87`` and
   ``vat_only`` ``14``/``15`` with ``netto`` + ``mva_belop``).
5. CSV NUL-byte and ``csv.Error`` hardening across all CSV importers.
6. Decimal ``NaN``/``Infinity``/huge-exponent/``.quantize()`` hardening across
   all monetary parsers + ISO-8859-1 RF-1086 XML preservation of ``æøå``.
7. SAF-T PDF detector owner-locked/password-protected PDF handling and
   ``regnskap-dump`` manifest count / non-finite decimal hardening.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from myntos.aarsregnskap import prior_import as aarsregnskap_prior
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.aksjonaer import xmlwriter as aksjonaer_xml
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.core import amount_parse, xml_safe
from myntos.db.session import get_session
from myntos.domain.arsoppgjor import saldobalanse
from myntos.domain.arsoppgjor.errors import InvalidSaldobalanseError
from myntos.domain.bank import camt, ocr
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.bilag import text as bilag_text
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.firmakort.errors import InvalidCardStatementError
from myntos.domain.ledger.models import Company
from myntos.domain.mva import altinn_import as mva_altinn
from myntos.domain.mva.errors import MeldingNotBuildableError
from myntos.domain.mva.periods import PeriodType
from myntos.domain.oppgjor import parsers as oppgjor_parsers
from myntos.domain.oppgjor.errors import UnsupportedSettlementFormatError
from myntos.domain.reise import autopass
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.skatt_ekstra import _common as skatt_common
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.integrations.altinn.dialogporten import DialogSummary
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.saft import reader as saft_reader
from myntos.saft.detect import archives as saft_detect_archives
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats import gbat10, regnskap_dump, tripletex_csv
from myntos.skattemelding import prior_import as skatt_prior
from myntos.storage.local import LocalDocumentStorage
from tests._ocr_helpers import build_nets_ocr_file
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR

ORGNR = "910000012"


def _make_multipage_pdf(pages: list[list[str]]) -> bytes:
    """Build a minimal valid multi-page PDF with real WinAnsi text on each page."""

    def _esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objs: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font, then pairs (Page, Contents)
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[tuple[int, int, bytes]] = []
    for lines in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        cmds = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
        for line in lines:
            cmds.append(f"({_esc(line)}) Tj T*")
        cmds.append("ET")
        stream = "\n".join(cmds).encode("latin-1", errors="replace")
        page_objs.append((page_id, content_id, stream))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objs.append(
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >> endobj\n".encode()
    )
    objs.append(
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >> endobj\n"
    )
    for page_id, content_id, stream in page_objs:
        objs.append(
            (
                f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >> endobj\n"
            ).encode()
        )
        objs.append(
            f"{content_id} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _encrypt_pdf(raw_pdf: bytes, *, user_password: str, owner_password: str) -> bytes:
    reader = PdfReader(io.BytesIO(raw_pdf))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(user_password=user_password, owner_password=owner_password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# --- 1. A-melding PDF parser, bilag/text max_pages, XML BOM, OCR offset ---------


def test_amelding_pdf_unicode_minus_percentage_date_and_metadata_exclusions() -> None:
    assert ske_amelding._parse_pdf_amount("\u221245 000,00") == Decimal("-45000.00")
    assert ske_amelding._parse_pdf_amount("NaN") is None
    assert ske_amelding._parse_pdf_amount("Infinity") is None
    assert ske_amelding._parse_pdf_amount("1e1000") is None

    # Percentage inside label line must NOT be captured as the AGA amount.
    assert ske_amelding._extract_pdf_labeled_amount(
        "Arbeidsgiveravgift (14,1 %): 7 050,00",
        r"arbeidsgiveravgift",
    ) == Decimal("7050.00")
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Arbeidsgiveravgift (14,1%)",
            r"arbeidsgiveravgift",
        )
        is None
    )

    # Due date / payment metadata lines must NOT yield DD.MM or KID/account numbers.
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk forfallsdato: 15.05.2026",
            r"forskuddstrekk",
        )
        is None
    )
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk betalingsfrist: 15.05.2026",
            r"forskuddstrekk",
        )
        is None
    )
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk KID: 12345678901234",
            r"forskuddstrekk",
        )
        is None
    )
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk kontonummer: 76940512345",
            r"forskuddstrekk",
        )
        is None
    )
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk: 123456789012",
            r"forskuddstrekk",
        )
        is None
    )
    assert (
        ske_amelding._extract_pdf_labeled_amount(
            "Forskuddstrekk dato: 15.05.2026",
            r"forskuddstrekk",
        )
        is None
    )

    # Full realistic A03/A07 PDF with Unicode minus, percentage, and payment footer.
    pdf_text = (
        "Skatteetaten - A-melding tilbakemelding (A03)\n"
        f"Opplysningspliktig: {ORGNR}\n"
        "Kalendermåned: 2026-04\n"
        "Avgiftssone: 1\n"
        "Sum bruttolønn: 50 000,00\n"
        "Sum forskuddstrekk: \u221215 000,00\n"
        "Grunnlag for arbeidsgiveravgift: 50 000,00\n"
        "Arbeidsgiveravgift (14,1 %): 7 050,00\n"
        "Forskuddstrekk forfallsdato: 15.05.2026\n"
        "Arbeidsgiveravgift KID: 98765432109876\n"
        "Kontonummer for betaling: 76940512345\n"
        "Forfallsdato: 2026-05-15\n"
        "Betalingsfrist: 15. mai 2026\n"
        "Utskrevet: 2026-05-02\n"
        "Skrevet ut 02. mai 2026\n"
        "Kvittering sendt dato: 2026-05-01\n"
    )
    report = ske_amelding.parse_amelding_pdf_text(pdf_text)
    assert report.year == 2026
    assert report.month_from == 4
    assert report.month_to == 4
    assert [m.period for m in report.months] == ["2026-04"]
    assert report.sum_gross == Decimal("50000.00")
    assert report.sum_forskuddstrekk == Decimal("15000.00")
    assert report.sum_aga_basis == Decimal("50000.00")
    assert report.sum_aga == Decimal("7050.00")


def test_amelding_pdf_months_legitimate_headers_and_due_date_exclusions() -> None:
    assert ske_amelding._extract_pdf_months("Periode: 2026-01 til 2026-03") == [
        (2026, 1),
        (2026, 2),
        (2026, 3),
    ]
    assert ske_amelding._extract_pdf_months("Kalendermåned: 2026-04") == [(2026, 4)]
    assert ske_amelding._extract_pdf_months("A-melding april 2026") == [(2026, 4)]
    assert ske_amelding._extract_pdf_months("januar 2026 - mars 2026") == [
        (2026, 1),
        (2026, 2),
        (2026, 3),
    ]
    assert ske_amelding._extract_pdf_months("Periode: 04.2026") == [(2026, 4)]

    # Due / print / full dates must NOT be extracted as periods.
    assert ske_amelding._extract_pdf_months("Forfallsdato: 2026-05-15") == []
    assert ske_amelding._extract_pdf_months("Betalingsfrist: 15. mai 2026") == []
    assert ske_amelding._extract_pdf_months("Utskrevet: 2026-06-01") == []
    assert ske_amelding._extract_pdf_months("Skrevet ut 02. juni 2026") == []
    assert ske_amelding._extract_pdf_months("Kvittering mottatt: 2026-06-02") == []
    assert ske_amelding._extract_pdf_months("Sendt dato: 2026-06-03") == []
    assert ske_amelding._extract_pdf_months("Dato: 15. mai 2026") == []


@pytest.mark.asyncio
async def test_extract_text_isolated_max_pages_and_multipage_a07_pdf(
    client: TestClient,
) -> None:
    pages = [[f"A-melding avstemmingsrapport (A07) side {i}"] for i in range(1, 7)]
    pages.append(
        [
            "Oppsummering A-melding (A07)",
            f"Opplysningspliktig: {ORGNR}",
            f"Periode: {THIS_YEAR - 1}-01 til {THIS_YEAR - 1}-03",
            "Sum bruttolonn: 240 000,00",
            "Sum forskuddstrekk: 72 000,00",
            "Sum arbeidsgiveravgift: 33 840,00",
        ]
    )
    pdf_bytes = _make_multipage_pdf(pages)

    default_res = await bilag_text.extract_text_isolated(pdf_bytes)
    assert default_res.page_count == 7
    assert "240 000,00" not in default_res.text

    expanded_res = await bilag_text.extract_text_isolated(pdf_bytes, max_pages=50)
    assert expanded_res.page_count == 7
    assert "240 000,00" in expanded_res.text

    # Verify the A07 PDF upload endpoint reads totals from page 7 via max_pages=50.
    session = register(client, "multipage-a07@example.no")
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Flerside AS",
            "first_financial_year": THIS_YEAR - 1,
        },
    ).json()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/amelding/import-a07/fil?dry_run=true",
        files={"file": ("a07-multipage.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sum_gross"] == "240000.00"
    assert body["sum_forskuddstrekk"] == "72000.00"
    assert body["sum_aga"] == "33840.00"


def test_xml_leading_bom_and_whitespace_stripped_for_a07_and_camt054() -> None:
    a07_xml = (
        b"\xef\xbb\xbf  \r\n\t<?xml version='1.0' encoding='UTF-8'?>"
        b"<avstemmingsrapport><mottatt>"
        b"<opplysningspliktig><norskIdentifikator>910000012</norskIdentifikator></opplysningspliktig>"
        b"<kalendermaaned>2026-03</kalendermaaned>"
        b"<oppgave><oppsummering><sumLoenn>50000.00</sumLoenn></oppsummering></oppgave>"
        b"</mottatt></avstemmingsrapport>"
    )
    parsed_a07 = ske_amelding.parse_a07_file(a07_xml)
    assert parsed_a07.opplysningspliktig_orgnr == "910000012"
    assert parsed_a07.sum_gross == Decimal("50000.00")

    camt054_xml = (
        b"\xef\xbb\xbf  \n  <?xml version='1.0' encoding='UTF-8'?>"
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.04">'
        b"<BkToCstmrDbtCdtNtfctn><GrpHdr><MsgId>MSG-BOM-1</MsgId></GrpHdr>"
        b"<Ntfctn><Id>N1</Id><Acct><Id><Othr><Id>12345678903</Id></Othr></Id></Acct>"
        b"<Ntry><Amt Ccy='NOK'>1250.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>"
        b"<Sts>BOOK</Sts><BookgDt><Dt>2026-04-10</Dt></BookgDt>"
        b"<NtryDtls><TxDtls><RmtInf><Strd><CdtrRefInf><Ref>00012345</Ref></CdtrRefInf>"
        b"</Strd></RmtInf></TxDtls></NtryDtls></Ntry>"
        b"</Ntfctn></BkToCstmrDbtCdtNtfctn></Document>"
    )
    parsed_ocr = ocr.parse_ocr_file(camt054_xml)
    assert parsed_ocr.message_id == "MSG-BOM-1"
    assert len(parsed_ocr.payments) == 1
    assert parsed_ocr.payments[0].amount == Decimal("1250.00")
    assert parsed_ocr.payments[0].kid == "00012345"


@pytest.mark.asyncio
async def test_ocr_list_imports_supports_offset_pagination(
    client: TestClient, tmp_path: Any
) -> None:
    session = register(client, "ocr-offset@example.no")
    comp_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "OCR Paginering AS",
            "first_financial_year": THIS_YEAR,
        },
    )
    assert comp_resp.status_code == 201
    company_id = comp_resp.json()["id"]

    storage = LocalDocumentStorage(tmp_path / "ocr-docs")
    app = cast(FastAPI, client.app)
    async for db in app.dependency_overrides[get_session]():
        company = await db.get(Company, company_id)
        assert company is not None
        for idx in range(1, 4):
            content = build_nets_ocr_file(
                account_number="12345678903",
                payments=[(f"00000{idx}", Decimal(f"{idx}00.00"), date(THIS_YEAR, 4, idx), None)],
                transmission_no=f"000000{idx}",
            )
            await ocr.import_ocr_file(
                db,
                storage,
                company=company,
                content=content,
                filename=f"ocr-{idx}.txt",
                uploaded_by_user_id=None,
            )
        await db.flush()

        all_views = await ocr.list_ocr_imports(db, company=company, limit=10, offset=0)
        assert len(all_views) == 3

        page_2 = await ocr.list_ocr_imports(db, company=company, limit=1, offset=1)
        assert len(page_2) == 1
        assert page_2[0].record.id == all_views[1].record.id

        page_3 = await ocr.list_ocr_imports(db, company=company, limit=2, offset=2)
        assert len(page_3) == 1
        assert page_3[0].record.id == all_views[2].record.id

        # Negative offset clamps safely to 0.
        clamped = await ocr.list_ocr_imports(db, company=company, limit=2, offset=-5)
        assert [v.record.id for v in clamped] == [all_views[0].record.id, all_views[1].record.id]
        break


# --- 2. Corporate card CSV parser ----------------------------------------------


def test_firmakort_single_belastet_preserves_refund_sign_and_multidot_thousands() -> None:
    single_belastet_csv = (
        "Dato;Brukersted;Belastet\n"
        "10.04.2026;SAS Airlines;1 200,00\n"
        "12.04.2026;SAS Airlines Refusjon;-450,00\n"
        "13.04.2026;Storleverandør;1.234.567\n"
    ).encode()
    parsed = firmakort_parsers.parse_card_csv(single_belastet_csv)
    assert [r.amount for r in parsed.rows] == [
        Decimal("1200.00"),
        Decimal("-450.00"),
        Decimal("1234567.00"),
    ]

    # Split Belastet + Kreditert pair must still act as unsigned debit/credit columns.
    split_csv = (
        b"Dato;Brukersted;Belastet;Kreditert\n"
        b"10.04.2026;Hotell;850,00;\n"
        b"11.04.2026;Hotell refusjon;;450,00\n"
    )
    split_parsed = firmakort_parsers.parse_card_csv(split_csv)
    assert [r.amount for r in split_parsed.rows] == [Decimal("850.00"), Decimal("-450.00")]

    assert firmakort_parsers.parse_decimal_amount("1.234.567") == Decimal("1234567.00")
    assert firmakort_parsers.parse_decimal_amount("1.2.3") is None


# --- 3. MVA Altinn Dialogporten matcher ----------------------------------------


def _make_dialog(
    *,
    dialog_id: str,
    title: str,
    summary: str = "Mva-meldingen er levert og mottatt.",
    updated_at: datetime | None = None,
) -> DialogSummary:
    ts = updated_at or datetime(2026, 2, 10, 12, 0, tzinfo=UTC)
    return DialogSummary(
        dialog_id=dialog_id,
        org="skd",
        service_resource="urn:altinn:resource:skd-mva-melding",
        party=f"urn:altinn:organization:identifier-no:{ORGNR}",
        title=title,
        summary=summary,
        sender_name="Skatteetaten",
        status="Completed",
        extended_status=None,
        created_at=ts,
        updated_at=ts,
        due_at=None,
        has_unopened_content=False,
        is_unread=False,
        from_service_owner_transmissions_count=1,
        altinn_url=f"https://af.altinn.no/inbox/{dialog_id}",
    )


def test_mva_dialogporten_prior_year_filed_in_new_year_and_monthly_order() -> None:
    t6_2025_filed_in_2026 = _make_dialog(
        dialog_id="dlg-t6-2025",
        title="Mva-melding 6. termin 2025, levert 10.02.2026",
        summary="Kvittering mottatt.",
        updated_at=datetime(2026, 2, 10, 9, 0, tzinfo=UTC),
    )
    # Must NOT match year=2026!
    receipts_2026 = mva_altinn._extract_mva_receipts_from_dialogs(
        (t6_2025_filed_in_2026,),
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.TO_MAANEDER,
    )
    assert receipts_2026 == {}

    # Must match year=2025, termin 6!
    receipts_2025 = mva_altinn._extract_mva_receipts_from_dialogs(
        (t6_2025_filed_in_2026,),
        orgnr=ORGNR,
        year=2025,
        period_type=PeriodType.TO_MAANEDER,
    )
    assert list(receipts_2025) == [6]
    assert receipts_2025[6].reference == "dlg-t6-2025"

    # Monthly (MAANED): "desember 2025, levert 10. januar 2026" must match month 12 of 2025.
    dec_2025_filed_in_jan_2026 = _make_dialog(
        dialog_id="dlg-dec-2025",
        title="Mva-melding desember 2025, levert 10. januar 2026",
        summary="Kvittering mottatt.",
        updated_at=datetime(2026, 1, 10, 9, 0, tzinfo=UTC),
    )
    monthly_2026 = mva_altinn._extract_mva_receipts_from_dialogs(
        (dec_2025_filed_in_jan_2026,),
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.MAANED,
    )
    assert monthly_2026 == {}

    monthly_2025 = mva_altinn._extract_mva_receipts_from_dialogs(
        (dec_2025_filed_in_jan_2026,),
        orgnr=ORGNR,
        year=2025,
        period_type=PeriodType.MAANED,
    )
    assert list(monthly_2025) == [12]
    assert (
        mva_altinn._extract_dialog_termin_index(
            "desember 2025, levert 10. januar 2026", PeriodType.MAANED
        )
        == 12
    )


# --- 4. Extended expense spreadsheet import reverse-charge / vat_only ----------


def test_expense_spreadsheet_reverse_charge_and_vat_only_do_not_inflate_gross(
    client: TestClient,
) -> None:
    session = register(client, "expense-rc@example.no")
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Omvendt MVA AS",
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
        },
    ).json()
    cid = comp["id"]

    csv_payload = (
        "Dato;Leverandør;Beskrivelse;Kategori;Netto;Mva-beløp;Mva-kode;Status\n"
        f"{THIS_YEAR}-03-10;AWS Ireland;Skytjenester;Programvare;1000,00;250,00;86;betalt\n"
        f"{THIS_YEAR}-03-11;Tolletaten;Innførselsmva;Annen kostnad;500,00;500,00;14;betalt\n"
        f"{THIS_YEAR}-03-12;Norsk Leverandør;Utstyr;Kontorrekvisita;1000,00;250,00;1;betalt\n"
    ).encode()

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/migrering/utgifter-csv?dry_run=true",
        files={"file": ("utgifter.csv", csv_payload, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert len(rows) == 3

    # Reverse-charge code 86: gross == 1000.00 (NOT 1250.00), vat == 250.00 (NOT 312.50).
    assert rows[0]["status"] == "preview"
    assert rows[0]["tax_code"] == "86"
    assert rows[0]["gross_amount"] == "1000.00"
    assert rows[0]["net_amount"] == "1000.00"
    assert rows[0]["vat_amount"] == "250.00"

    # VAT-only code 14: gross == 500.00 (NOT 1000.00), net == 0.00, vat == 500.00.
    assert rows[1]["status"] == "preview"
    assert rows[1]["tax_code"] == "14"
    assert rows[1]["gross_amount"] == "500.00"
    assert rows[1]["net_amount"] == "0.00"
    assert rows[1]["vat_amount"] == "500.00"

    # Ordinary domestic VAT code 1: gross == net + vat == 1250.00.
    assert rows[2]["status"] == "preview"
    assert rows[2]["tax_code"] == "1"
    assert rows[2]["gross_amount"] == "1250.00"
    assert rows[2]["net_amount"] == "1000.00"
    assert rows[2]["vat_amount"] == "250.00"


# --- 5. CSV NUL-byte & csv.Error hardening across all 8 parsers ----------------


def test_csv_nul_byte_and_csv_error_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    nul_card = b"Dato;Brukersted;Belop\n10.04.2026;Butikk\x00;100,00\n"
    with pytest.raises(InvalidCardStatementError):
        firmakort_parsers.parse_card_csv(nul_card)

    nul_skatt = b"Dato;Belop\n2026-01-01;100\x00\n"
    with pytest.raises(InvalidMigrationDataError):
        skatt_common.parse_csv_rows(nul_skatt)
    with pytest.raises(InvalidMigrationDataError):
        skatt_common.parse_tabular_rows(nul_skatt)

    nul_autopass = b"Dato;Bomstasjon;Belop\n2026-04-01;Fjellinjen\x00;45,00\n"
    with pytest.raises(InvalidTravelClaimError):
        autopass.parse_autopass_csv(nul_autopass)

    nul_saldo = b"Konto;Navn;Saldo\n1920;Bank\x00;1000,00\n"
    with pytest.raises(InvalidSaldobalanseError):
        saldobalanse.parse(nul_saldo)

    nul_oppgjor = b"SettlementDate;TransactionType;Amount\n2026-04-01;Sale;100\x00\n"
    with pytest.raises(UnsupportedSettlementFormatError):
        oppgjor_parsers.parse_settlement_csv(nul_oppgjor)

    nul_aars = b"Konto;Kontonavn;UB\n1920;Bank\x00;1000,00\n"
    with pytest.raises(InvalidAarsregnskapDataError):
        aarsregnskap_prior.parse_prior_year_uploads([("saldo.csv", nul_aars)], for_year=2026)

    nul_tripletex = (
        b"Bilagsnummer;Dato;Kontonummer;Belop;Bilagsar\n1;2026-01-01;1920;100\x00;2026\n"
    )
    with pytest.raises(InvalidSaftFileError):
        tripletex_csv.parse_tripletex_dump(
            [("Kontospesifikasjon.csv", nul_tripletex)],
            company_orgnr=ORGNR,
            company_name="Test AS",
        )
    assert tripletex_csv.is_tripletex_ledger_csv(nul_tripletex) is False

    nul_gbat = b"GBAT10;1;20260101;1;1;2026;1920;0;100\x00\n"
    assert gbat10.is_gbat10(nul_gbat) is False
    with pytest.raises(InvalidSaftFileError):
        gbat10.parse_gbat10(nul_gbat, company_orgnr=ORGNR, company_name="Test AS")
    assert gbat10.sniff_gbat10_years(nul_gbat) == []

    # Simulate csv.Error raised during csv.reader / csv.DictReader iteration.
    def _boom_reader(*_args: Any, **_kwargs: Any) -> Any:
        def _gen() -> Any:
            raise csv.Error("simulated malformed quoting")
            yield []  # pragma: no cover

        return _gen()

    class _BoomDictReader:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        @property
        def fieldnames(self) -> list[str]:
            raise csv.Error("simulated malformed quoting")

    monkeypatch.setattr(csv, "reader", _boom_reader)
    monkeypatch.setattr(csv, "DictReader", _BoomDictReader)

    with pytest.raises(InvalidCardStatementError):
        firmakort_parsers.parse_card_csv(b"Dato;Brukersted;Belop\n10.04.2026;A;10,00\n")
    with pytest.raises(InvalidMigrationDataError):
        skatt_common.parse_csv_rows(b"Dato;Belop\n2026-01-01;10\n")
    with pytest.raises(InvalidMigrationDataError):
        skatt_common.parse_tabular_rows(b"Dato;Belop\n2026-01-01;10\n")
    with pytest.raises(InvalidTravelClaimError):
        autopass.parse_autopass_csv(b"Dato;Bomstasjon;Belop\n2026-04-01;Bom;45,00\n")
    with pytest.raises(InvalidSaldobalanseError):
        saldobalanse.parse(b"Konto;Navn;Saldo\n1920;Bank;1000,00\n")
    with pytest.raises(UnsupportedSettlementFormatError):
        oppgjor_parsers.parse_settlement_csv(
            b"SettlementDate;TransactionType;Amount\n2026-04-01;Sale;100\n"
        )
    with pytest.raises(InvalidAarsregnskapDataError):
        aarsregnskap_prior.parse_prior_year_uploads(
            [("saldo.csv", b"Konto;Kontonavn;UB\n1920;Bank;1000,00\n")], for_year=2026
        )
    with pytest.raises(InvalidSaftFileError):
        tripletex_csv.parse_tripletex_dump(
            [
                (
                    "Kontospesifikasjon.csv",
                    b"Bilagsnummer;Dato;Kontonummer;Belop;Bilagsar\n1;2026-01-01;1920;100;2026\n",
                )
            ],
            company_orgnr=ORGNR,
            company_name="Test AS",
        )
    assert gbat10.sniff_gbat10_years(b"GBAT10;1;20260101;1;1;2026;1920;0;100\n") == []


# --- 6. Decimal NaN / Infinity / huge-exponent & ISO-8859-1 RF-1086 XML --------


@pytest.mark.parametrize("bad_num", ["NaN", "Infinity", "-Infinity", "1e1000", "1e-1000"])
def test_decimal_non_finite_and_huge_exponent_hardening(bad_num: str) -> None:
    # 1. camt.053 XML
    camt_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        "<BkToCstmrStmt><Stmt><Id>S1</Id>"
        "<Acct><Id><Othr><Id>12345678903</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        f"<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>{bad_num}</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-01</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>0.00</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-31</Dt></Dt></Bal>"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()
    with pytest.raises(InvalidBankStatementError):
        camt.parse(camt_xml)

    # 2. SAF-T XML
    saft_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
        "<Header><AuditFileVersion>1.30</AuditFileVersion>"
        f"<Company><RegistrationNumber>{ORGNR}</RegistrationNumber><Name>Test</Name></Company>"
        "<SelectionCriteria><SelectionStartDate>2026-01-01</SelectionStartDate>"
        "<SelectionEndDate>2026-12-31</SelectionEndDate></SelectionCriteria></Header>"
        "<MasterFiles><GeneralLedgerAccounts><Account><AccountID>1920</AccountID>"
        f"<AccountDescription>Bank</AccountDescription><OpeningDebitBalance>{bad_num}</OpeningDebitBalance>"
        "</Account></GeneralLedgerAccounts></MasterFiles></AuditFile>"
    ).encode()
    with pytest.raises(InvalidSaftFileError):
        saft_reader.read_bytes(saft_xml)

    # 3. MVA XML
    mva_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<mvaMeldingDto><skattegrunnlagOgBeregnetSkatt>"
        "<skattleggingsperiode><periode><skattleggingsperiodeToMaaneder>januar-februar"
        "</skattleggingsperiodeToMaaneder></periode><aar>2025</aar></skattleggingsperiode>"
        f"<fastsattMerverdiavgift>{bad_num}</fastsattMerverdiavgift>"
        "</skattegrunnlagOgBeregnetSkatt></mvaMeldingDto>"
    ).encode()
    with pytest.raises(MeldingNotBuildableError):
        mva_altinn.parse_mva_melding_xml(mva_xml)

    # 4. Firmakort & AutoPASS
    assert firmakort_parsers.parse_decimal_amount(bad_num) is None
    assert autopass._parse_amount(bad_num) is None

    # 5. Saldobalanse
    with pytest.raises(InvalidSaldobalanseError):
        saldobalanse.parse(f"Konto;Navn;Saldo\n1920;Bank;{bad_num}\n".encode())

    # 6. Oppgjor
    with pytest.raises(UnsupportedSettlementFormatError):
        oppgjor_parsers.parse_decimal(bad_num, row_number=2, field="amount")

    # 7. Aarsregnskap & Skattemelding prior import
    assert aarsregnskap_prior._parse_amount(bad_num) is None
    assert aarsregnskap_prior._round_opt(bad_num) is None
    assert amount_parse.parse_optional_decimal_or_none(bad_num) is None
    assert (
        getattr(skatt_prior, "_parse_decimal")  # noqa: B009
        is amount_parse.parse_optional_decimal_or_none
    )

    # 8. Aksjonaer RF-1086 _find_decimal / _find_int
    root = xml_safe.parse_xml_bytes(f"<Skjema><Val>{bad_num}</Val></Skjema>".encode())
    with pytest.raises(InvalidAksjonaerDataError):
        aksjonaer_xml._find_decimal(root, "Val")
    with pytest.raises(InvalidAksjonaerDataError):
        aksjonaer_xml._find_int(root, "Val")

    # 9. regnskap_dump _parse_opt_dec
    assert regnskap_dump._parse_opt_dec(bad_num) is None


def test_saldobalanse_huge_integer_and_autopass_multidot_thousands() -> None:
    huge_digits = "9" * 40
    with pytest.raises(InvalidSaldobalanseError):
        saldobalanse.parse(f"Konto;Navn;Saldo\n1920;Bank;{huge_digits}\n".encode())

    assert autopass._parse_amount("1.234.567") == Decimal("1234567.00")
    assert autopass._parse_amount("1.2.3") is None


def test_aksjonaer_rf1086_iso8859_1_preserves_norwegian_characters() -> None:
    iso_single = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>'
        '<Skjema blankettnummer="RF-1086-U" skjemanummer="923">'
        f"<EnhetOrganisasjonsnummer-datadef-18>{ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        "<Inntektsar-datadef-692>2025</Inntektsar-datadef-692>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        "<AksjonarNavn-datadef-1153>Øystein Ås-Ærø</AksjonarNavn-datadef-1153>"
        "<AksjonarPoststed-datadef-7599>Bærum</AksjonarPoststed-datadef-7599>"
        "<AksjonarAksjerAntall-datadef-17741>100</AksjonarAksjerAntall-datadef-17741>"
        "</Skjema>"
    ).encode("iso-8859-1")

    docs = aksjonaer_xml.extract_xml_documents_from_uploads([("rf1086u.xml", iso_single)])
    parsed = aksjonaer_xml.parse_prefill_documents(
        docs, for_year=2026, expected_orgnr=ORGNR, strict=True
    )
    assert len(parsed.shareholders) == 1
    assert parsed.shareholders[0].name == "Øystein Ås-Ærø"
    assert parsed.shareholders[0].city == "Bærum"
    assert "\ufffd" not in parsed.shareholders[0].name

    # Concatenated ISO-8859-1 <Skjema> elements in one file also preserve æøå.
    iso_concat = (
        iso_single
        + b"\n"
        + iso_single.replace("Øystein".encode("iso-8859-1"), "Åse".encode("iso-8859-1"))
    )
    docs_concat = aksjonaer_xml.extract_xml_documents_from_uploads([("concat.xml", iso_concat)])
    parsed_concat = aksjonaer_xml.parse_prefill_documents(
        docs_concat, for_year=2026, expected_orgnr=ORGNR, strict=True
    )
    assert [h.name for h in parsed_concat.shareholders] == ["Øystein Ås-Ærø", "Åse Ås-Ærø"]


# --- 7. saft/detect PDF encryption & regnskap_dump manifest count hardening ----


def test_saft_detect_pdf_handles_owner_locked_and_user_password_pdfs() -> None:
    base_pdf = _make_multipage_pdf(
        [
            [
                "Bilag nummer 42-2025",
                f"Org.nr.: {ORGNR}",
                "Konteringssammendrag",
                "1920 Bankinnskudd 1 000,00",
            ]
        ]
    )
    # Owner-locked (empty user password): must decrypt cleanly and detect Tripletex printout!
    owner_locked = _encrypt_pdf(base_pdf, user_password="", owner_password="owner-only-lock")
    detected_ok = saft_detect_archives._detect_pdf(
        "tripletex.pdf", io.BytesIO(owner_locked), len(owner_locked), ORGNR
    )
    assert detected_ok.export_type == "tripletex_printout_pdf"
    assert detected_ok.years == [2025]

    # User-password-protected: must return unsupported cleanly (never crash).
    user_locked = _encrypt_pdf(base_pdf, user_password="secret-password", owner_password="owner")
    detected_locked = saft_detect_archives._detect_pdf(
        "locked.pdf", io.BytesIO(user_locked), len(user_locked), ORGNR
    )
    assert detected_locked.export_type == "unsupported"
    assert "passordbeskyttet" in detected_locked.summary.lower()


def test_regnskap_dump_manifest_guards_bad_counts() -> None:
    buf = io.BytesIO()
    manifest = {
        "format": "regnskap-dump",
        "format_version": "1.0",
        "source_program": "kronel",
        "company": {"name": "Test AS", "orgnr": ORGNR},
        "fiscal_years": [2025, True, "bad"],
        "counts": {
            "vouchers": "not-an-int",
            "attachments": {"nested": 1},
            "sales_invoices": -5,
            "products": None,
        },
    }
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("data/bilag.json", "[]")
    buf.seek(0)
    with zipfile.ZipFile(buf) as zf:
        parsed = regnskap_dump.inspect_regnskap_dump_zip(zf)
    assert parsed is not None
    assert parsed.fiscal_years == (2025,)
    assert parsed.voucher_count == 0
    assert parsed.attachment_count == 0
    assert parsed.invoice_count == 0
    assert parsed.product_count == 0


def test_parse_xml_clark_preserves_namespaces_and_refuses_xxe() -> None:
    """parse_xml_clark matches ElementTree Clark notation while blocking DTD/XXE declarations."""
    from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_clark

    xml_bytes = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<root xmlns="urn:myntos:test" xmlns:skatt="urn:skatt">'
        b'<item skatt:erAvledet="true">42</item>'
        b"</root>"
    )
    root = parse_xml_clark(xml_bytes)
    assert root.tag == "{urn:myntos:test}root"
    item = root.find("{urn:myntos:test}item")
    assert item is not None
    assert item.text == "42"
    assert item.attrib == {"{urn:skatt}erAvledet": "true"}

    xxe = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'
    with pytest.raises(DeclarationRefusedError):
        parse_xml_clark(xxe)
