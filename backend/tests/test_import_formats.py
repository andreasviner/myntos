"""Multi-program accounting export parsers, SAF-T upgrades, and enhanced migration tools.

Covers synthetic fixtures (never real customer data) for:
- Tripletex Årsregnskap CSV dump ZIP & loose monthly CSVs (cross-joining
  Kontospesifikasjon + Bilagsoversikt + Saldobalanse, dotted accounts, MVA, IB)
- Nordic SIE4 (.se in CP437/PC8 and UTF-8, orgnr check, IB/VER/TRANS/BTRANS/DIM)
- Norwegian GBAT10 (multi-year split, parties, dimensions, VAT)
- Multi-vendor Hovedbok CSV & Excel (.xlsx): PowerOffice, Fiken Excel with
  companion Saldobalanse sheet, Xero Account Transactions, QuickBooks GL
- SAF-T upgrades: SoftwareID, multi-journal colliding TransactionIDs, 1-level
  nested SAF-T ZIP inside complete exports (Visma eAccounting), zero-padded VAT
- Enhanced Saldobalanse (.xlsx, banner rows, English YTD Debit/Credit, dotted accounts)
- Enhanced Migration CSV/XLSX (products, parties with auto customer/supplier detection)
- Enhanced Bilag ZIP (Bilag-240-2026.pdf pattern & date-split vouchers)
"""

from __future__ import annotations

import io
import zipfile
from decimal import Decimal

from fastapi.testclient import TestClient

from myntos.domain.arsoppgjor import saldobalanse
from myntos.saft import reader
from myntos.saft.formats import gbat10, journal_tabular, sie4, tripletex_csv
from tests.conftest import write
from tests.test_arsoppgjor_api import LAST_YEAR, _books
from tests.test_saft_import import ORGNR
from tests.test_xlsx_reader import make_xlsx

EARLIER = LAST_YEAR - 1


def _zip(*members: tuple[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            zf.writestr(name, data)
    return buf.getvalue()


def _upload_and_post(
    client: TestClient,
    company_id: int,
    files: list[tuple[str, tuple[str, bytes, str]]],
    data: dict[str, str] | None = None,
) -> dict[str, object]:
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/saft/innlesing",
        files=files,
        data=data or {},
    )
    assert up.status_code == 202, up.text
    import_id = up.json()["id"]
    ready = client.get(f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}").json()
    assert ready["status"] == "ready", ready
    assert ready["may_post"] is True, ready
    posted_req = write(
        client, "POST", f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}/foring"
    )
    assert posted_req.status_code == 202, posted_req.text
    done = client.get(f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}").json()
    assert isinstance(done, dict)
    assert done["status"] == "posted", done
    return done


# --- 1. Tripletex CSV dump ZIP & loose CSVs ---------------------------------------


def _tripletex_csv_fixture(year: int) -> tuple[bytes, bytes, bytes]:
    konto_csv = (
        "Bilagsnummer;Bilagsår;Bilagsbeskrivelse;Dato;Forfallsdato;Kontonummer;Kontonavn;"
        "Kundenummer;Kundenavn;Kunde organisasjonsnummer;Leverandørnummer;Leverandørnavn;"
        "Leverandør organisasjonsnummer;Avdelingsnummer;Avdelingsnavn;Prosjektnummer;"
        "Prosjektnavn;Mva-kode;Mva Navn;Beskrivelse;Beløp;Mva-beløp;Valuta;Beløp valuta\n"
        f";;;{year}-01-01;;1920;Bankinnskudd;;;;;;;;;;;;;Inngående saldo;50 000,00;;;\n"
        f"10;{year};Salg til kunde;{year}-02-10;;1500;Kundefordringer;10001;Nordic Kunde AS;"
        "987654321;;;;10;Drift;;;;;Faktura 10;12 500,00;;NOK;12 500,00\n"
        f"10;{year};Salg til kunde;{year}-02-10;;3000;Salgsinntekt;;;;;;;;;;;;;"
        "Faktura 10;-10 000,00;-2 500,00;NOK;-10 000,00\n"
        f"10;{year};Salg til kunde;{year}-02-10;;2700;Utgående mva;;;;;;;;;;;;;"
        "Mva 25%;-2 500,00;;NOK;-2 500,00\n"
        f"10;{year};Salg til kunde;{year}-02-18;;1920;Bankinnskudd;;;;;;;;;;;;;"
        "Betaling faktura 10;12 500,00;;NOK;12 500,00\n"
        f"10;{year};Salg til kunde;{year}-02-18;;1500;Kundefordringer;10001;Nordic Kunde AS;"
        "987654321;;;;;;;;;;Betaling faktura 10;-12 500,00;;NOK;-12 500,00\n"
    ).encode("cp1252")

    bilagsoversikt_csv = (
        "Bilagsnummer;Bilagsår;Bilagsbeskrivelse;Dato;Kontonummer;Kontonavn;Mva-kode;Mva Navn;"
        "Beskrivelse;Beløp\n"
        f"10;{year};Salg til kunde;{year}-02-10;3000;Salgsinntekt;3;Utgående mva høy sats;"
        "Faktura 10;-10 000,00\n"
    ).encode("cp1252")

    saldobalanse_csv = (
        "Kontonummer;Kontonavn;Inngående saldo;Endring;Utgående saldo\n"
        "1920;Bankinnskudd;50 000,00;12 500,00;62 500,00\n"
        "2000;Aksjekapital;-50 000,00;0,00;-50 000,00\n"
        "3000;Salgsinntekt;0,00;-10 000,00;-10 000,00\n"
        "2700;Utgående mva;0,00;-2 500,00;-2 500,00\n"
    ).encode("cp1252")
    return konto_csv, bilagsoversikt_csv, saldobalanse_csv


def test_tripletex_csv_dump_zip_imports_end_to_end(client: TestClient) -> None:
    company = _books(client)
    konto_csv, bilag_csv, saldo_csv = _tripletex_csv_fixture(LAST_YEAR)
    dump_zip = _zip(
        (f"Kontospesifikasjon (hovedbok) - (Februar {LAST_YEAR}).csv", konto_csv),
        (f"Bilagsoversikt (journal) - (Februar {LAST_YEAR}).csv", bilag_csv),
        (f"Saldobalanse - (Januar {LAST_YEAR}).csv", saldo_csv),
    )

    # Pure parser check: MVA code 3 cross-joined from Bilagsoversikt onto Kontospesifikasjon
    parsed = tripletex_csv.parse_tripletex_zip(
        dump_zip, company_orgnr=ORGNR, company_name="Test AS"
    )
    assert len(parsed) == 1
    assert parsed[0].balances.software == "Tripletex"
    sale_line = next(ln for ln in parsed[0].transactions[0].lines if ln.account_id == "3000")
    assert sale_line.taxes[0].code == "3"
    assert sale_line.taxes[0].credit_tax == Decimal("2500.00")

    # End-to-end API upload -> review -> post
    done = _upload_and_post(
        client,
        company["id"],
        [("files", (f"Årsregnskap ({LAST_YEAR}) - Åpent.zip", dump_zip, "application/zip"))],
    )
    result = done["result"]
    assert isinstance(result, dict)
    # Voucher 10 splits by ValueDate (10 Feb invoice + 18 Feb payment = 2 vouchers)
    assert result["vouchers"] == 2
    assert result["opening"]["action"] == "post"
    assert Decimal(result["opening"]["total"]) == Decimal("50000.00")


def test_loose_tripletex_csvs_are_bundled_and_imported_together(client: TestClient) -> None:
    company = _books(client)
    konto_csv, bilag_csv, saldo_csv = _tripletex_csv_fixture(LAST_YEAR)
    done = _upload_and_post(
        client,
        company["id"],
        [
            (
                "files",
                (
                    f"Kontospesifikasjon (hovedbok) - (Februar {LAST_YEAR}).csv",
                    konto_csv,
                    "text/csv",
                ),
            ),
            (
                "files",
                (f"Bilagsoversikt (journal) - (Februar {LAST_YEAR}).csv", bilag_csv, "text/csv"),
            ),
            ("files", (f"Saldobalanse - (Januar {LAST_YEAR}).csv", saldo_csv, "text/csv")),
        ],
    )
    result = done["result"]
    assert isinstance(result, dict)
    assert result["vouchers"] == 2
    assert result["opening"]["action"] == "post"


# --- 2. Nordic SIE4 (.se) ---------------------------------------------------------


def _sie4_fixture(year: int, orgnr: str) -> bytes:
    lines = [
        "#FLAGGA 0",
        "#FORMAT PC8",
        "#SIETYP 4",
        '#PROGRAM "Visma eAccounting" 1.0',
        '#FNAMN "Test Selskap AS"',
        f"#ORGNR {orgnr}",
        f"#RAR 0 {year}0101 {year}1231",
        '#KONTO 1920 "Bankinnskudd"',
        '#KONTO 2000 "Aksjekapital"',
        '#KONTO 3000 "Salgsinntekt"',
        '#KONTO 6800 "Kontorrekvisita"',
        '#DIM 1 "Avdeling"',
        '#OBJEKT 1 "10" "Oslo"',
        "#IB 0 1920 25000.00",
        "#IB 0 2000 -25000.00",
        f'#VER A 1 {year}0315 "Salg til kunde"',
        "{",
        '   #TRANS 1920 {} 5000.00 "" "Innbetaling"',
        '   #TRANS 3000 {1 "10"} -5000.00 "" "Konsulenttjenester"',
        '   #BTRANS 9999 {} 99999.00 "" "Slettet linje ignoreres"',
        "}",
    ]
    return "\r\n".join(lines).encode("cp437")


def test_sie4_imports_end_to_end_and_refuses_wrong_orgnr(client: TestClient) -> None:
    company = _books(client)
    good_sie = _sie4_fixture(LAST_YEAR, ORGNR)
    parsed = sie4.parse_sie4(good_sie, company_orgnr=ORGNR, company_name="Test AS")
    assert parsed[0].balances.software == "Visma eAccounting 1.0"
    assert len(parsed[0].transactions) == 1
    # #BTRANS deleted row was excluded so voucher balances
    assert len(parsed[0].transactions[0].lines) == 2

    # Wrong orgnr must be refused (company isolation!)
    wrong_sie = _sie4_fixture(LAST_YEAR, "812345672")
    up_wrong = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", ("visma.se", wrong_sie, "text/plain"))],
    )
    assert up_wrong.status_code == 202
    failed = client.get(
        f"/api/v1/companies/{company['id']}/saft/innlesing/{up_wrong.json()['id']}"
    ).json()
    assert failed["status"] == "failed"
    assert failed["error_code"] == "saft_wrong_company"

    # Matching company imports cleanly
    done = _upload_and_post(
        client,
        company["id"],
        [("files", ("visma-eaccounting.se", good_sie, "text/plain"))],
    )
    result = done["result"]
    assert isinstance(result, dict)
    assert result["vouchers"] == 1
    assert result["opening"]["action"] == "post"
    assert Decimal(result["opening"]["total"]) == Decimal("25000.00")


# --- 3. Norwegian GBAT10 (multi-year) ---------------------------------------------


def test_gbat10_multi_year_splits_and_imports_end_to_end(client: TestClient) -> None:
    company = _books(client)
    raw = (
        f"GBAT10;1;{EARLIER}0615;1;6;{EARLIER};1920;0;12500,00;100;0;Kunde AS;;;;;;;"
        ";;Salg 2024;10;\n"
        f"GBAT10;1;{EARLIER}0615;1;6;{EARLIER};3000;3;-10000,00;0;0;;;;;;;;;;Salg 2024;10;\n"
        f"GBAT10;1;{EARLIER}0615;1;6;{EARLIER};2700;0;-2500,00;0;0;;;;;;;;;;Mva 25%;;\n"
        f"GBAT10;1;{LAST_YEAR}0210;1;2;{LAST_YEAR};6800;0;1000,00;0;200;Lev AS;;;;;;;"
        ";;Kontorrekvisita;;\n"
        f"GBAT10;1;{LAST_YEAR}0210;1;2;{LAST_YEAR};1920;0;-1000,00;0;0;;;;;;;;;;Betalt;;\n"
    ).encode("cp1252")

    entries = gbat10.parse_gbat10(raw, company_orgnr=ORGNR, company_name="Test AS")
    assert [e.balances.start.year for e in entries] == [EARLIER, LAST_YEAR]

    done = _upload_and_post(
        client,
        company["id"],
        [("files", ("mamut.gbat", raw, "text/plain"))],
        data={"program": "visma-business"},
    )
    result = done["result"]
    assert isinstance(result, dict)
    assert [y["year"] for y in result["years"]] == [EARLIER, LAST_YEAR]
    assert result["vouchers"] == 2


# --- 4. Multi-vendor Tabular Journal CSV & XLSX -----------------------------------


def test_tabular_journal_xero_quickbooks_and_fiken_xlsx_import(client: TestClient) -> None:
    # Xero Account Transactions CSV with banner rows
    xero_csv = (
        "Account Transactions\n"
        "Demo Company Ltd\n"
        f"From 1 Jan {LAST_YEAR} to 31 Dec {LAST_YEAR}\n"
        "\n"
        "Date,Source Type,Reference,Description,Account Code,Account Name,Debit,Credit\n"
        f"15 Jan {LAST_YEAR},Invoice,INV-101,Consulting,1920,Bank,5000.00,\n"
        f"15 Jan {LAST_YEAR},Invoice,INV-101,Consulting,3000,Sales,,5000.00\n"
    ).encode()
    xero_entries = journal_tabular.parse_tabular_journal(
        xero_csv, company_orgnr=ORGNR, company_name="Demo"
    )
    assert xero_entries[0].balances.software == "Xero"
    assert len(xero_entries[0].transactions) == 1

    # QuickBooks General Ledger CSV with US dates MM/DD/YYYY and banner rows
    qb_csv = (
        "General Ledger\n"
        "QuickBooks Online Export\n"
        "Date,Transaction Type,Num,Name,Memo/Description,Account,Split,Debit,Credit\n"
        f"03/25/{LAST_YEAR},Expense,55,Vendor Inc,Office paper,6800 Office,1920,400.00,\n"
        f"03/25/{LAST_YEAR},Expense,55,Vendor Inc,Office paper,1920 Bank,6800,,400.00\n"
    ).encode()
    qb_entries = journal_tabular.parse_tabular_journal(
        qb_csv, company_orgnr=ORGNR, company_name="Demo"
    )
    assert qb_entries[0].balances.software == "QuickBooks"
    assert qb_entries[0].transactions[0].on.month == 3
    assert qb_entries[0].transactions[0].on.day == 25

    # Fiken-style multi-sheet Excel workbook (Hovedbok + companion Saldobalanse for IB)
    fiken_xlsx = make_xlsx(
        [
            (
                "Saldobalanse",
                [
                    ["Konto", "Kontonavn", "Inngående saldo", "Utgående saldo"],
                    [1920, "Bank", 10000, 12000],
                    [2000, "Aksjekapital", -10000, -10000],
                ],
            ),
            (
                "Hovedbok",
                [
                    ["Bilagsnr", "Dato", "Konto", "Kontonavn", "Beskrivelse", "Debet", "Kredit"],
                    ["1", f"{LAST_YEAR}-04-01", "1920", "Bank", "Salg", 2000, 0],
                    ["1", f"{LAST_YEAR}-04-01", "3000", "Salgsinntekt", "Salg", 0, 2000],
                ],
            ),
        ]
    )
    company = _books(client)
    done = _upload_and_post(
        client,
        company["id"],
        [
            (
                "files",
                (
                    f"fiken-regnskap-{LAST_YEAR}.xlsx",
                    fiken_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            )
        ],
    )
    result = done["result"]
    assert isinstance(result, dict)
    assert result["vouchers"] == 1
    assert result["opening"]["action"] == "post"
    assert Decimal(result["opening"]["total"]) == Decimal("10000.00")


# --- 5. SAF-T Upgrades: SoftwareID, Multi-Journal Collision, Nested ZIP, 03 VAT --


def _multi_journal_saft(year: int) -> bytes:
    """Visma eAccounting-style SAF-T: SoftwareID, colliding TransactionID=1, and 03 VAT."""
    ns = "urn:StandardAuditFile-Taxation-Financial:NO"
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<AuditFile xmlns="{ns}">
  <Header>
    <AuditFileVersion>1.30</AuditFileVersion>
    <AuditFileCountry>NO</AuditFileCountry>
    <SoftwareCompanyName>Visma Software AS</SoftwareCompanyName>
    <SoftwareID>Visma eAccounting</SoftwareID>
    <Company>
      <RegistrationNumber>{ORGNR}</RegistrationNumber>
      <Name>Test Selskap AS</Name>
    </Company>
    <DefaultCurrencyCode>NOK</DefaultCurrencyCode>
    <SelectionCriteria>
      <SelectionStartDate>{year}-01-01</SelectionStartDate>
      <SelectionEndDate>{year}-12-31</SelectionEndDate>
    </SelectionCriteria>
  </Header>
  <MasterFiles>
    <GeneralLedgerAccounts>
      <Account>
        <AccountID>1920</AccountID><AccountDescription>Bank</AccountDescription>
        <OpeningDebitBalance>0.00</OpeningDebitBalance>
        <ClosingDebitBalance>500.00</ClosingDebitBalance>
      </Account>
      <Account>
        <AccountID>3000</AccountID><AccountDescription>Salg</AccountDescription>
        <OpeningDebitBalance>0.00</OpeningDebitBalance>
        <ClosingCreditBalance>1000.00</ClosingCreditBalance>
      </Account>
      <Account>
        <AccountID>2700</AccountID><AccountDescription>Utg mva</AccountDescription>
        <OpeningDebitBalance>0.00</OpeningDebitBalance>
        <ClosingCreditBalance>250.00</ClosingCreditBalance>
      </Account>
      <Account>
        <AccountID>6800</AccountID><AccountDescription>Kontor</AccountDescription>
        <OpeningDebitBalance>0.00</OpeningDebitBalance>
        <ClosingDebitBalance>750.00</ClosingDebitBalance>
      </Account>
    </GeneralLedgerAccounts>
    <TaxTable>
      <TaxTableEntry>
        <TaxType>MVA</TaxType>
        <TaxCodeDetails>
          <TaxCode>03</TaxCode>
          <StandardTaxCode>03</StandardTaxCode>
          <TaxPercentage>25.00</TaxPercentage>
        </TaxCodeDetails>
      </TaxTableEntry>
    </TaxTable>
  </MasterFiles>
  <GeneralLedgerEntries>
    <NumberOfEntries>2</NumberOfEntries>
    <TotalDebit>2000.00</TotalDebit>
    <TotalCredit>2000.00</TotalCredit>
    <Journal>
      <JournalID>K</JournalID>
      <Description>Kundefaktura</Description>
      <Transaction>
        <TransactionID>1</TransactionID>
        <Period>2</Period>
        <PeriodYear>{year}</PeriodYear>
        <TransactionDate>{year}-02-05</TransactionDate>
        <Description>Salg 1</Description>
        <GLPostingDate>{year}-02-05</GLPostingDate>
        <Line><RecordID>1</RecordID><AccountID>1920</AccountID><Description>Inn</Description><DebitAmount><Amount>1250.00</Amount></DebitAmount></Line>
        <Line>
          <RecordID>2</RecordID><AccountID>3000</AccountID><Description>Salg</Description>
          <CreditAmount><Amount>1000.00</Amount></CreditAmount>
          <TaxInformation><TaxType>MVA</TaxType><TaxCode>03</TaxCode><TaxPercentage>25</TaxPercentage><TaxBase>1000.00</TaxBase><CreditTaxAmount><Amount>250.00</Amount></CreditTaxAmount></TaxInformation>
        </Line>
        <Line><RecordID>3</RecordID><AccountID>2700</AccountID><Description>Mva</Description><CreditAmount><Amount>250.00</Amount></CreditAmount></Line>
      </Transaction>
    </Journal>
    <Journal>
      <JournalID>L</JournalID>
      <Description>Leverandørfaktura</Description>
      <Transaction>
        <TransactionID>1</TransactionID>
        <Period>2</Period>
        <PeriodYear>{year}</PeriodYear>
        <TransactionDate>{year}-02-08</TransactionDate>
        <Description>Kjøp 1</Description>
        <GLPostingDate>{year}-02-08</GLPostingDate>
        <Line><RecordID>4</RecordID><AccountID>6800</AccountID><Description>Kontor</Description><DebitAmount><Amount>750.00</Amount></DebitAmount></Line>
        <Line><RecordID>5</RecordID><AccountID>1920</AccountID><Description>Ut</Description><CreditAmount><Amount>750.00</Amount></CreditAmount></Line>
      </Transaction>
    </Journal>
  </GeneralLedgerEntries>
</AuditFile>
"""
    return xml.encode("utf-8")


def test_saft_nested_zip_multi_journal_collision_software_id_and_padded_vat(
    client: TestClient,
) -> None:
    xml_bytes = _multi_journal_saft(LAST_YEAR)
    parsed = reader.read_entries_bytes(xml_bytes)
    assert parsed.balances.software == "Visma Software AS"
    assert parsed.balances.software_id == "Visma eAccounting"
    assert [tx.journal_id for tx in parsed.transactions] == ["K", "L"]

    # Wrap SAF-T XML in an inner ZIP inside an outer complete export ZIP with a PDF receipt
    inner_zip = _zip((f"SAF-T_{LAST_YEAR}.xml", xml_bytes))
    outer_zip = _zip(
        (f"SAF-T/saft-{LAST_YEAR}.zip", inner_zip),
        ("Vedlegg/kvittering-1.pdf", b"%PDF-1.7 dummy receipt"),
    )

    company = _books(client)
    done = _upload_and_post(
        client,
        company["id"],
        [("files", ("visma-eaccounting-komplett.zip", outer_zip, "application/zip"))],
    )
    result = done["result"]
    assert isinstance(result, dict)
    assert result["vouchers"] == 2
    assert result["years"][0]["software_id"] == "Visma eAccounting"
    assert result["archives"][0]["kept"] == 2  # outer archive keeps nested zip + receipt safely

    # Verify both colliding TransactionID="1" vouchers got distinct numbers (YEAR-K-1 & YEAR-L-1)
    bilag = client.get(
        f"/api/v1/companies/{company['id']}/bilag",
        params={"aar": LAST_YEAR, "journal": "IMPORT"},
    ).json()
    numbers = {item["voucher_no"] for item in bilag["vouchers"]}
    assert numbers == {f"{LAST_YEAR}-K-1", f"{LAST_YEAR}-L-1"}


# --- 6. Enhanced Saldobalanse (.xlsx + banners + English + dotted account) --------


def test_saldobalanse_supports_xlsx_banners_english_and_dotted_accounts(
    client: TestClient,
) -> None:
    xlsx = make_xlsx(
        [
            ("Forside", [["Info"], ["Eksport"]]),
            (
                "Saldobalanse",
                [
                    ["Demo AS"],
                    ["Saldobalanse per 31.12"],
                    ["Konto", "Kontonavn", "Utgående saldo"],
                    ["1920.10", "Driftskonto", 30000],
                    ["2000", "Aksjekapital", -30000],
                ],
            ),
        ]
    )
    rows = saldobalanse.parse(xlsx)
    assert [(r.account_number, r.debit, r.credit) for r in rows] == [
        ("1920", Decimal("30000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
    ]
    assert "1920.10" in (rows[0].name or "")

    # Xero English Trial Balance with banner rows + YTD Debit / YTD Credit
    xero_tb = (
        b"Trial Balance\n"
        b"Demo AS\n"
        b"As at 31 December\n"
        b"Account Code,Account Name,YTD Debit,YTD Credit\n"
        b"1920,Bank Account,45000.00,\n"
        b"2000,Share Capital,,45000.00\n"
    )
    tb_rows = saldobalanse.parse(xero_tb)
    assert [(r.account_number, r.debit, r.credit) for r in tb_rows] == [
        ("1920", Decimal("45000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("45000.00")),
    ]

    # Upload .xlsx directly to /inngaende-balanse/saldobalanse
    company = _books(client)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/inngaende-balanse/saldobalanse",
        files={
            "file": (
                "saldobalanse.xlsx",
                xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["postable"] is True


# --- 7. Enhanced Products/Parties .xlsx & Bilag ZIP matching ----------------------


def test_migration_xlsx_products_parties_and_bilag_zip_num_year_and_splits(
    client: TestClient,
) -> None:
    company = _books(client)

    # Products .xlsx with Xero-style headers (*ItemCode, ItemName, SalesUnitPrice, SalesTaxType)
    prod_xlsx = make_xlsx(
        [
            (
                "Products",
                [
                    ["*ItemCode", "ItemName", "SalesUnitPrice", "SalesTaxType", "SalesAccount"],
                    ["X-100", "Rådgivning", 1500, "25% (MVA)", "3000"],
                ],
            )
        ]
    )
    pr = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/utvidet/migrering/produkter-csv?dry_run=false",
        files={
            "file": (
                "xero-items.xlsx",
                prod_xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert pr.status_code == 200, pr.text
    assert pr.json()["created_count"] == 1

    # Parties .xlsx with unambiguous supplier headers -> auto-detected as leverandor
    party_xlsx = make_xlsx(
        [
            (
                "Leverandører",
                [
                    [
                        "Leverandørnr",
                        "Leverandørnavn",
                        "Organisasjonsnr",
                        "Gateadresse",
                        "Postnr",
                        "Poststed",
                    ],
                    ["20001", "Fjord Leverandør AS", "", "Storgata 1", "0150", "Oslo"],
                ],
            )
        ]
    )
    pa = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/utvidet/migrering/parter-csv?default_type=kunde&dry_run=false",
        files={
            "file": (
                "leverandorer.xlsx",
                party_xlsx,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert pa.status_code == 200, pa.text
    assert pa.json()["created_count"] == 1
    # Verify it was created as leverandor (not kunde)
    parties_list = client.get(
        f"/api/v1/companies/{company['id']}/parties", params={"party_type": "leverandor"}
    ).json()
    assert any(p["name"] == "Fjord Leverandør AS" for p in parties_list)

    # Import a Tripletex CSV voucher #10 that splits across 2 dates (YEAR-10 and YEAR-10-0218)
    konto_csv, bilag_csv, saldo_csv = _tripletex_csv_fixture(LAST_YEAR)
    dump_zip = _zip(
        (f"Kontospesifikasjon (hovedbok) - (Februar {LAST_YEAR}).csv", konto_csv),
        (f"Bilagsoversikt (journal) - (Februar {LAST_YEAR}).csv", bilag_csv),
        (f"Saldobalanse - (Januar {LAST_YEAR}).csv", saldo_csv),
    )
    _upload_and_post(
        client,
        company["id"],
        [("files", (f"Årsregnskap ({LAST_YEAR}) - Åpent.zip", dump_zip, "application/zip"))],
    )

    # Bilag ZIP containing Tripletex's Bilag-10-YEAR.pdf -> matches BOTH split parts!
    bilag_zip = _zip(
        (f"Bilag-10-{LAST_YEAR}.pdf", b"%PDF-1.7 tripletex invoice"),
        ("ukjent-kvittering.pdf", b"%PDF-1.7 unmatched receipt"),
    )
    bz = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/utvidet/migrering/bilag-zip?dry_run=false&software=Tripletex",
        files={"file": ("tripletex-bilag.zip", bilag_zip, "application/zip")},
    )
    assert bz.status_code == 200, bz.text
    body = bz.json()
    assert body["matched_count"] == 1
    assert body["archived_unmatched_count"] == 1
    matched_item = next(i for i in body["items"] if i["status"] == "matched")
    assert f"{LAST_YEAR}-10" in matched_item["message"]
    assert f"{LAST_YEAR}-10-0218" in matched_item["message"]
