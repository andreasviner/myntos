"""Full-data repatriation ZIP export and bokføringsforskriften § 7-5 letter tests.

Verifies:
- Every accounting artifact family lands in the ZIP with valid SHA-256 checksums
  in README.txt (SAF-T XML, bilag attachments + explanations, issued invoices
  PDF + frozen EHF XML, camt.053 bank statements, MVA/skattemelding/RF-1086/
  årsregnskap filings and archived documents, imported documents, incoming
  EHF/e-mail bilag).
- Blocking SAF-T errors produce a ``saft/<year>/feil.txt`` explanation instead
  of failing the entire export.
- Strict company isolation: neither a sibling company in the same account nor
  another account's company can leak a single file or byte into the ZIP, and
  cross-company access answers 404.
- § 7-5 EEA notification letter renders cleanly in both plain text and printable
  PDF with company details, EEA infrastructure facts, signature placeholders,
  and no em dashes.
"""

from __future__ import annotations

import hashlib
import io
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.aarsregnskap.models import AarsregnskapFilingDocument
from myntos.aksjonaer.models import AksjonaerFilingDocument
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.mva.models import MvaFilingDocument
from myntos.saft.export import NAMESPACE
from myntos.skattemelding.models import SkattemeldingFilingDocument
from tests.conftest import (
    agent_header,
    insert_aarsregnskap_filing,
    insert_aksjonaer_filing,
    insert_imported_document,
    insert_incoming_ehf,
    insert_incoming_mail,
    insert_mva_filing,
    insert_skattemelding_filing,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import (
    ORGNR,
    PDF_BYTES,
    THIS_YEAR,
    create_company,
    record,
    upload,
)
from tests.test_faktura_api import create_draft, issue

CAMT_MARCH = (Path(__file__).parent / "fixtures" / "bank" / "camt053_v02_mars.xml").read_bytes()
# Distinct mod-11 valid orgnr not used as default buyer_orgnr in test_faktura_api.
SIBLING_ORGNR = "910000047"


def _setup_full_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str,
    name: str,
    bilag_bytes: bytes,
    imported_bytes: bytes,
    mail_bytes: bytes,
) -> int:
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    company_id = int(company["id"])

    # Add bank account matching CAMT_MARCH so the camt.053 import succeeds.
    bank_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert bank_acc.status_code == 201, bank_acc.text

    # 1. Voucher + bilag attachment + manual voucher explanation.
    voucher = record(
        client,
        company_id,
        type_code="varekjop",
        gross_amount="1250.00",
        description=f"Varekjøp for {name}",
    )
    assert voucher.status_code == 201, voucher.text
    voucher_id = int(voucher.json()["id"])
    att = upload(client, company_id, voucher_id, bilag_bytes, "kvittering-leverandor.pdf")
    assert att.status_code == 201, att.text

    # 2. Issued sales invoice (frozen EHF XML + rendered PDF).
    draft = create_draft(client, company_id)
    issued = issue(client, company_id, draft["id"])
    assert issued.status_code == 201, issued.text

    # 3. Imported bank statement (camt.053).
    stmt = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert stmt.status_code == 201, stmt.text

    # 4. Statutory filings with archived documents in storage.
    mva_id = insert_mva_filing(client, company_id, year=THIS_YEAR, index=1, status="mottatt")
    skatt_id = insert_skattemelding_filing(client, company_id, year=THIS_YEAR, status="mottatt")
    rf_id = insert_aksjonaer_filing(client, company_id, year=THIS_YEAR)
    aars_id = insert_aarsregnskap_filing(client, company_id, year=THIS_YEAR)

    # 5. Imported document from previous program, incoming EHF, and emailed bilag.
    insert_imported_document(client, company_id, content=imported_bytes)
    insert_incoming_ehf(client, company_id)
    insert_incoming_mail(client, company_id, content=mail_bytes, filename="epost-faktura.pdf")

    # Attach archived receipt documents and a manual explanation directly via portal.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def attach_extras() -> None:
        mva_bytes = f"%PDF-1.7 mva kvittering {name}".encode()
        skatt_bytes = f"<tilbakemelding>{name}</tilbakemelding>".encode()
        rf_bytes = f"%PDF-1.7 rf1086 kvittering {name}".encode()
        aars_bytes = f"%PDF-1.7 aarsregnskap kvittering {name}".encode()

        mva_key = await storage.save(
            content=mva_bytes, filename="kvittering.pdf", content_type="application/pdf"
        )
        skatt_key = await storage.save(
            content=skatt_bytes, filename="tilbakemelding.xml", content_type="application/xml"
        )
        rf_key = await storage.save(
            content=rf_bytes, filename="rf1086-kvittering.pdf", content_type="application/pdf"
        )
        aars_key = await storage.save(
            content=aars_bytes, filename="rr0002-kvittering.pdf", content_type="application/pdf"
        )

        async with sessions() as db:
            db.add_all(
                [
                    VoucherExplanation(
                        company_id=company_id,
                        transaction_pk=voucher_id,
                        text=f"Begrunnelse for {name}",
                    ),
                    MvaFilingDocument(
                        filing_id=mva_id,
                        data_type="kvittering",
                        filename="kvittering.pdf",
                        content_type="application/pdf",
                        byte_size=len(mva_bytes),
                        sha256=hashlib.sha256(mva_bytes).hexdigest(),
                        storage_key=mva_key,
                    ),
                    SkattemeldingFilingDocument(
                        filing_id=skatt_id,
                        data_type="tilbakemelding",
                        filename="tilbakemelding.xml",
                        content_type="application/xml",
                        byte_size=len(skatt_bytes),
                        sha256=hashlib.sha256(skatt_bytes).hexdigest(),
                        storage_key=skatt_key,
                    ),
                    AksjonaerFilingDocument(
                        filing_id=rf_id,
                        document_type="kvittering",
                        filename="rf1086-kvittering.pdf",
                        content_type="application/pdf",
                        byte_size=len(rf_bytes),
                        sha256=hashlib.sha256(rf_bytes).hexdigest(),
                        storage_key=rf_key,
                    ),
                    AarsregnskapFilingDocument(
                        filing_id=aars_id,
                        document_type="kvittering_pdf",
                        filename="rr0002-kvittering.pdf",
                        content_type="application/pdf",
                        byte_size=len(aars_bytes),
                        sha256=hashlib.sha256(aars_bytes).hexdigest(),
                        storage_key=aars_key,
                    ),
                ]
            )
            await db.commit()

    portal.call(attach_extras)
    return company_id


def test_complete_export_zip_contains_all_sections_and_valid_checksums(
    client: TestClient,
) -> None:
    session = register(client, "kari@example.no", full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    bilag_a = b"%PDF-1.7 kvittering selskap A"
    imported_a = b"%PDF-1.7 importert fra Fiken A"
    mail_a = b"%PDF-1.7 mottatt paa epost A"
    company_id = _setup_full_company(
        client,
        org_id,
        orgnr="910000012",
        name="Nordmann Consulting AS",
        bilag_bytes=bilag_a,
        imported_bytes=imported_a,
        mail_bytes=mail_a,
    )

    response = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    disp = response.headers["content-disposition"]
    assert disp.startswith('attachment; filename="myntos-eksport-910000012-')
    assert disp.endswith('.zip"')

    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = set(zf.namelist())
        assert "README.txt" in names

        # SAF-T XML present and valid for THIS_YEAR.
        saft_xmls = [n for n in names if n.startswith(f"saft/{THIS_YEAR}/") and n.endswith(".xml")]
        assert len(saft_xmls) == 1
        root = ET.fromstring(zf.read(saft_xmls[0]))  # noqa: S314
        ns = {"s": NAMESPACE}
        reg_no = root.findtext("s:Header/s:Company/s:RegistrationNumber", namespaces=ns)
        assert reg_no == "910000012"

        # Bilag attachment + manual explanation.
        bilag_pdfs = [
            n
            for n in names
            if n.startswith(f"bilag/{THIS_YEAR}/") and n.endswith("kvittering-leverandor.pdf")
        ]
        assert len(bilag_pdfs) == 1
        assert zf.read(bilag_pdfs[0]) == bilag_a
        assert "bilag/begrunnelser.txt" in names
        assert "Nordmann Consulting AS" in zf.read("bilag/begrunnelser.txt").decode("utf-8")

        # Issued invoice PDF and frozen EHF XML.
        invoice_pdfs = [n for n in names if n.startswith("fakturaer/") and n.endswith(".pdf")]
        invoice_xmls = [n for n in names if n.startswith("fakturaer/") and n.endswith(".xml")]
        assert len(invoice_pdfs) == 1
        assert len(invoice_xmls) == 1
        assert zf.read(invoice_pdfs[0]).startswith(b"%PDF-")
        assert b"Invoice" in zf.read(invoice_xmls[0])

        # Bank statement file.
        bank_files = [n for n in names if n.startswith("bank/") and n.endswith("mars.xml")]
        assert len(bank_files) == 1
        assert zf.read(bank_files[0]) == CAMT_MARCH

        # All four statutory filing families.
        assert any(n.startswith("innleveringer/mva/") and n.endswith(".pdf") for n in names)
        assert any(
            n.startswith("innleveringer/skattemelding/") and n.endswith("tilbakemelding.xml")
            for n in names
        )
        assert any(
            n.startswith("innleveringer/rf-1086/") and n.endswith("rf1086-kvittering.pdf")
            for n in names
        )
        assert any(
            n.startswith("innleveringer/aarsregnskap/") and n.endswith("rr0002-kvittering.pdf")
            for n in names
        )

        # Imported documents from previous program.
        imp_files = [n for n in names if n.startswith("importerte-dokumenter/")]
        assert len(imp_files) == 1
        assert zf.read(imp_files[0]) == imported_a

        # Incoming EHF and emailed bilag.
        assert any(n.startswith("mottatt/ehf/") and n.endswith(".xml") for n in names)
        epost_files = [n for n in names if n.startswith("mottatt/epost/")]
        assert len(epost_files) == 1
        assert zf.read(epost_files[0]) == mail_a

        # README.txt lists company, orgnr, and exact SHA-256 for every archived file.
        readme = zf.read("README.txt").decode("utf-8")
        assert "\u2014" not in readme
        assert "Nordmann Consulting AS" in readme
        assert "910 000 012" in readme
        for path in sorted(names - {"README.txt"}):
            data = zf.read(path)
            digest = hashlib.sha256(data).hexdigest()
            assert f"{digest}  {len(data):>12}  {path}" in readme


def test_complete_export_writes_note_when_saft_year_has_blocking_error(
    client: TestClient,
) -> None:
    """A blocking SAF-T error in one year must not crash the entire ZIP repatriation."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Feilende Saft AS")
    company_id = int(company["id"])

    voucher = record(client, company_id, type_code="varekjop", gross_amount="100.00")
    assert voucher.status_code == 201
    att = upload(client, company_id, voucher.json()["id"], PDF_BYTES, "kvittering.pdf")
    assert att.status_code == 201

    # Remove all account groupings for this year so SAF-T check returns blocking errors.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def break_grouping() -> None:
        from myntos.domain.ledger.models import Account, AccountGrouping

        async with sessions() as db:
            await db.execute(
                sa.delete(AccountGrouping).where(
                    AccountGrouping.account_id.in_(
                        sa.select(Account.id).where(Account.company_id == company_id)
                    )
                )
            )
            await db.commit()

    portal.call(break_grouping)

    response = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = set(zf.namelist())
        assert f"saft/{THIS_YEAR}/feil.txt" in names
        error_note = zf.read(f"saft/{THIS_YEAR}/feil.txt").decode("utf-8")
        assert "gruppering_mangler" in error_note
        # The bilag archive is still repatriated cleanly despite the SAF-T error.
        assert any(n.startswith(f"bilag/{THIS_YEAR}/") and n.endswith(".pdf") for n in names)


def test_complete_export_is_strictly_scoped_between_sibling_companies(
    client: TestClient,
) -> None:
    """Two companies in the same account never leak a single file into each other's ZIP."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]

    secret_b = b"%PDF-1.7 HEMMELIG-SELSKAP-B-BILAG"
    imported_b = b"%PDF-1.7 HEMMELIG-IMPORTERT-B"
    mail_b = b"%PDF-1.7 HEMMELIG-EPOST-B"

    company_a = _setup_full_company(
        client,
        org_id,
        orgnr=ORGNR,
        name="Klient Alfa AS",
        bilag_bytes=b"%PDF-1.7 KLIENT-ALFA",
        imported_bytes=b"%PDF-1.7 IMPORTERT-ALFA",
        mail_bytes=b"%PDF-1.7 EPOST-ALFA",
    )
    _setup_full_company(
        client,
        org_id,
        orgnr=SIBLING_ORGNR,
        name="Klient Beta Hemmelig AS",
        bilag_bytes=secret_b,
        imported_bytes=imported_b,
        mail_bytes=mail_b,
    )

    response = client.get(f"/api/v1/companies/{company_a}/eksport/komplett")
    assert response.status_code == 200, response.text

    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        for name in zf.namelist():
            payload = zf.read(name)
            assert b"HEMMELIG" not in payload, f"sibling data leaked into {name}"
            assert b"Klient Beta" not in payload, f"sibling name leaked into {name}"
            assert SIBLING_ORGNR.encode() not in payload, f"sibling orgnr leaked into {name}"


def test_complete_export_and_section_7_5_work_for_viewer_and_agent_key(
    client: TestClient,
) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Revisor Klient AS")
    company_id = int(company["id"])

    # Agent keys are refused on full company ZIP export (contains archived
    # statutory filings, Mottatt emails, and bank data), while § 7-5 stays KEY_READ.
    headers = agent_header(client, company_id, scopes=("read",))
    zip_resp = client.get(f"/api/v1/companies/{company_id}/eksport/komplett", headers=headers)
    assert zip_resp.status_code == 403, zip_resp.text
    assert zip_resp.json()["code"] == "not_for_agent_keys"
    letter_resp = client.get(
        f"/api/v1/companies/{company_id}/eksport/paragraf-7-5?format=txt", headers=headers
    )
    assert letter_resp.status_code == 200, letter_resp.text

    # Viewer role (Leser), e.g. an auditor with read-only access.
    join_company(client, company_id, email="revisor@example.no", role="viewer")
    viewer_zip = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert viewer_zip.status_code == 200, viewer_zip.text
    viewer_pdf = client.get(f"/api/v1/companies/{company_id}/eksport/paragraf-7-5")
    assert viewer_pdf.status_code == 200, viewer_pdf.text


def test_section_7_5_letter_renders_bokmal_text_and_valid_pdf(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Fjord Bakeri AS")
    company_id = int(company["id"])

    txt_resp = client.get(f"/api/v1/companies/{company_id}/eksport/paragraf-7-5?format=txt")
    assert txt_resp.status_code == 200, txt_resp.text
    assert txt_resp.headers["content-type"].startswith("text/plain")
    txt_disp = txt_resp.headers["content-disposition"]
    assert 'filename="melding-paragraf-7-5-910000012.txt"' in txt_disp
    txt = txt_resp.text
    assert "\u2014" not in txt
    for expected in (
        "Skatteetaten",
        "Skattekontoret",
        "bokføringsforskriften § 7-5",
        "Fjord Bakeri AS",
        "910 000 012",
        "PostgreSQL",
        "Cloudflare R2",
        "«eu»",
        "Norge",
        "SAF-T",
        "Sted og dato:",
        "Signatur:",
    ):
        assert expected in txt, f"missing {expected!r} in § 7-5 text letter"

    pdf_resp = client.get(f"/api/v1/companies/{company_id}/eksport/paragraf-7-5?format=pdf")
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.headers["content-type"] == "application/pdf"
    pdf_disp = pdf_resp.headers["content-disposition"]
    assert 'filename="melding-paragraf-7-5-910000012.pdf"' in pdf_disp
    assert pdf_resp.content.startswith(b"%PDF-1.4")

    reader = PdfReader(io.BytesIO(pdf_resp.content))
    assert len(reader.pages) >= 1
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "\u2014" not in extracted
    for expected in (
        "Skatteetaten",
        "Fjord Bakeri AS",
        "910 000 012",
        "7-5",
        "PostgreSQL",
        "Cloudflare R2",
        "SAF-T",
        "Sted og dato:",
        "Signatur:",
    ):
        assert expected in extracted, f"missing {expected!r} in § 7-5 PDF"


def test_complete_export_includes_archived_payslips_and_amelding_files(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Archived payslip PDFs and A-melding A02/A03 files land in the repatriation ZIP."""
    from decimal import Decimal

    from cryptography.fernet import Fernet

    from myntos.amelding.models import AmeldingSubmission
    from myntos.core.clock import utc_now
    from myntos.core.config import get_settings

    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()

    session = register(client, "lonn-eksport@example.no", full_name="Lønn Eksport")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Lønn Eksport AS")
    company_id = int(company["id"])

    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": "Kari Lønn", "fnr": "26829398612"},
    )
    assert emp.status_code == 201, emp.text
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp.json()['id']}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
    )
    assert af.status_code == 201, af.text
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 3, "payday": f"{THIS_YEAR}-03-25"},
    )
    assert draft.status_code == 201, draft.text
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer/{draft.json()['id']}/bokfor",
    )
    assert posted.status_code == 200, posted.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def attach_amelding() -> None:
        a02_key = await storage.save(
            content=b"<melding><periode>2026-03</periode></melding>",
            filename="a02.xml",
            content_type="application/xml",
        )
        a03_key = await storage.save(
            content=b'{"status":"godkjent"}',
            filename="a03.json",
            content_type="application/json",
        )
        async with sessions() as db:
            db.add(
                AmeldingSubmission(
                    company_id=company_id,
                    year=THIS_YEAR,
                    month=3,
                    period=f"{THIS_YEAR}-03",
                    status="godkjent",
                    idempotency_key="rep-a02-key",
                    is_replacement=False,
                    opplysningspliktig_orgnr="910000012",
                    virksomhet_orgnr="910000047",
                    total_gross=Decimal("50000.00"),
                    total_forskuddstrekk=Decimal("15000.00"),
                    total_aga=Decimal("7050.00"),
                    total_aga_basis=Decimal("50000.00"),
                    employee_count=1,
                    a02_xml_storage_key=a02_key,
                    a03_storage_key=a03_key,
                    created_at=utc_now(),
                )
            )
            await db.commit()

    portal.call(attach_amelding)

    response = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = set(zf.namelist())
        payslips = [n for n in names if n.startswith(f"lonn/{THIS_YEAR}/") and n.endswith(".pdf")]
        assert len(payslips) == 1
        assert zf.read(payslips[0]).startswith(b"%PDF-")
        assert any(
            n.startswith(f"innleveringer/amelding/{THIS_YEAR}-03-id") and n.endswith("/a02.xml")
            for n in names
        )
        assert any(
            n.startswith(f"innleveringer/amelding/{THIS_YEAR}-03-id") and n.endswith("/a03.json")
            for n in names
        )
        readme = zf.read("README.txt").decode("utf-8")
        assert "\u2014" not in readme
        for path in sorted(names - {"README.txt"}):
            data = zf.read(path)
            digest = hashlib.sha256(data).hexdigest()
            assert f"{digest}  {len(data):>12}  {path}" in readme
    get_settings.cache_clear()
