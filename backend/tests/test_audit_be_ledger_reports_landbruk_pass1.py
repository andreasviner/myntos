"""Pass-1 audit regression tests for be-ledger-reports-landbruk.

Covers:
1. CSV formula, control-byte, Unicode line-break, and header injection defenses
   plus ROUND_HALF_UP / negative-zero normalization in ``report_csv.py``.
2. PDF overflow truncation, O(N) ``_fit``, note wrapping, control-char safety,
   empty-pages guard, and >6-year label accuracy in ``report_pdf.py``.
3. Opening-PDF O(N) header/dash DoS defense, double-negation rejection in
   ``parse_norwegian_amount``, control-char stripping, and incremental page text
   budgeting in ``opening_pdf.py``.
4. Decimal ROUND_HALF_UP & SQLite float-drift protection in ``report.py`` and
   ``statutory/common.py``, whitespace filter normalization in
   ``statutory/general_ledger.py``, and ``omvendtAvgiftsplikt`` output-only VAT
   reconciliation in ``statutory/vat_report.py``.
5. Single-query ``landbruk.ensure_accounts`` and ``NaN``/``Infinity``/combined-
   basis bounds validation in ``api/v1/landbruk_arsoppgjor.py``.
"""

from __future__ import annotations

import csv
import io
import json
import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.faktura.pdf import _build_pdf, _Page
from myntos.domain.ledger import landbruk, opening_pdf, report, report_csv, report_pdf, statutory
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.statutory import common as statutory_common
from myntos.domain.mva.codes import Meldingskategori
from tests.conftest import register, write
from tests.test_kontoplan import in_app

# --- 1. CSV injection, control chars, and rounding ---------------------------------


def test_csv_company_header_and_safe_text_block_formulas_and_control_bytes() -> None:
    company = Company(name="Test AS", orgnr="=123456789")
    header = report_csv._company_header(
        company,
        title="=SUM(A1:A2)\r\nInjected",
        period_label="=CMD|' /C calc'!A0\nRow2",
    )
    assert header[0] == ["'=SUM(A1:A2) Injected"]
    assert header[1] == ["Selskap", "Test AS", "Org.nr.", "'=123456789"]
    assert header[2] == ["Periode", "'=CMD|' /C calc'!A0 Row2"]

    # Control-byte and zero-width / BOM bypasses must all be neutralized.
    assert report_csv._safe_text("\x00=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert report_csv._safe_text("\x1b+1+1") == "'+1+1"
    assert report_csv._safe_text("\ufeff=1+1").startswith("'")
    assert report_csv._safe_text("\u200b-1+1").startswith("'")
    assert report_csv._safe_text("\tfoo") == "'\tfoo"
    assert report_csv._safe_text("Linje1\u2028Linje2\u2029Linje3\x0b\x0cSlutt") == (
        "Linje1 Linje2 Linje3  Slutt"
    )
    assert report_csv._safe_text("Normal tekst") == "Normal tekst"


def test_csv_subledger_and_vat_escape_control_accounts_and_round_half_up() -> None:
    company = Company(name="Nord AS", orgnr="910000004")
    sub = statutory.SubledgerReport(
        party_type=PartyType.KUNDE,
        as_of=date(2025, 12, 31),
        period_start=date(2025, 1, 1),
        control_accounts=("=1500\nBAD",),
        parties=(),
        totals=statutory.SubledgerTotals(
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            statutory.AgingBreakdown(),
        ),
        control_account_balance=Decimal("0.00"),
        unallocated_balance=Decimal("0.00"),
        reconciles=True,
    )
    decoded = report_csv.render_subledger_csv(company, sub).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(decoded), delimiter=";"))
    sum_row = next(r for r in rows if r and r[0] == "SUM")
    avst_row = next(r for r in rows if r and r[0] == "AVSTEMMING")
    assert sum_row[3] == "'=1500 BAD"
    assert "\n" not in avst_row[1]
    assert "=1500 BAD" in avst_row[1]

    # ROUND_HALF_UP and no negative zero.
    assert report_csv._fmt_amount(Decimal("0.005")) == "0,01"
    assert report_csv._fmt_amount(Decimal("0.025")) == "0,03"
    assert report_csv._fmt_amount(Decimal("-0.00")) == "0,00"
    assert report_csv.format_vat_rate(Decimal("-0.00")) == "0 %"
    assert report_csv.format_vat_rate(Decimal("0.11115")) == "11,12 %"

    vat_rep = statutory.VatReport(
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        summary=(
            statutory.VatSummaryRow(
                standard_tax_code="3",
                tax_code="3",
                description="Utgående mva",
                side="=INJECT",
                is_reportable=True,
                rate=Decimal("0.25"),
                vat_specification=None,
                basis=Decimal("100.00"),
                vat_amount=Decimal("25.00"),
                line_count=1,
            ),
        ),
        lines=(),
        total_output_vat=Decimal("25.00"),
        total_input_vat=Decimal("0.00"),
        net_vat=Decimal("25.00"),
    )
    vat_rows = list(
        csv.reader(
            io.StringIO(report_csv.render_vat_report_csv(company, vat_rep).decode("utf-8-sig")),
            delimiter=";",
        )
    )
    assert any(r and len(r) > 3 and r[3] == "'=INJECT" for r in vat_rows)


# --- 2. PDF overflow, O(N) _fit, control chars, and >6-year header -----------------


def test_pdf_writer_handles_long_text_control_chars_empty_pages_and_six_plus_years() -> None:
    # O(min(N, limit)) _fit must stay sub-millisecond even on a 50k-char string.
    huge = "A" * 50_000
    t0 = time.perf_counter()
    fitted = report_pdf._fit(huge, 9.0, 120.0, bold=True)
    assert time.perf_counter() - t0 < 0.05
    assert fitted.endswith("…")
    assert len(fitted) < 40

    # Empty pages list still produces a valid single-page PDF.
    empty_pdf = report_pdf._build_pdf_sized([], width=595, height=842)
    assert len(PdfReader(io.BytesIO(empty_pdf)).pages) == 1

    # Long company name, title, period label, and note with control characters stay parseable.
    company = Company(
        name="Ekstra Langt Gårds- og Regnskapsselskap " * 5 + "\x00\r\n(AS)",
        orgnr="910000004",
        vat_registered=True,
    )
    writer = report_pdf._ReportWriter(
        company=company,
        title="Rapport\x00\n" + "Tittel " * 30,
        period_label="Periode " * 20,
        landscape=False,
        generated_on=date(2025, 12, 31),
    )
    writer.section("Seksjon " * 30)
    writer.note("Lang merknad med kontrolltegn\x00 og mange ord. " * 20, size=8)
    writer._new_page()
    pdf_bytes = writer.finalize()
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 2
    full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "910 000 004 MVA" in full_text
    assert "\u2014" not in full_text

    # >6 years: period_label reflects the 6 shown years and adds explanatory note.
    years = [
        report.YearFigures(
            year=yr,
            start_date=date(yr, 1, 1),
            end_date=date(yr, 12, 31),
            closed=yr < 2026,
            voucher_count=0,
            last_entry=None,
            result_lines=[],
            balance_lines=[],
        )
        for yr in range(2026, 2018, -1)
    ]
    accounts_pdf = report_pdf.render_accounts_pdf(
        Company(name="Lang Historikk AS", orgnr="910000004"),
        years=years,
        generated_on=date(2026, 12, 31),
    )
    acc_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(accounts_pdf)).pages)
    assert "Regnskapsår 2021 - 2026" in acc_text
    assert "Viser de 6 nyeste av 8 regnskapsår." in acc_text


# --- 3. Opening PDF DoS, amount signs, control chars, incremental page cap ---------


@pytest.mark.parametrize(
    "malformed",
    ["(-100,00)", "-100,00-", "(100,00-)", "(-100,00-)", "(+100,00)", "+100,00-", [], {}],
)
def test_opening_pdf_amount_parser_rejects_double_signs_and_non_strings(malformed: Any) -> None:
    with pytest.raises(ValueError):
        opening_pdf.parse_norwegian_amount(malformed)


def test_opening_pdf_normalizes_negative_zero_and_strips_control_chars() -> None:
    assert str(opening_pdf.parse_norwegian_amount("-0,00")) == "0.00"
    assert str(opening_pdf.parse_norwegian_amount("(0,00)")) == "0.00"

    parsed = opening_pdf.parse_saldobalanse_text(
        "Konto  Kontonavn          Debet     Kredit\n"
        "1920   Bank\x00\x1bKonto    1000,00\n"
        "2000   Egenkapital                1000,00\n"
    )
    assert parsed.balanced is True
    assert parsed.balance_rows[0].account_name == "Bank Konto"

    ki_rows = opening_pdf._parse_ki_rows(
        json.dumps(
            {
                "rows": [
                    {
                        "account_number": "1920",
                        "account_name": "Bank\x00\r\nTest",
                        "debit": "500.00",
                        "credit": "0.00",
                    }
                ]
            }
        )
    )
    assert ki_rows[0].account_name == "Bank Test"


def test_opening_pdf_parser_resists_quadratic_dos_on_adversarial_250kb_lines() -> None:
    header_attack = "Konto " + "2025 " * 45_000
    dash_attack = "1920 Bank " + "1  -  " * 35_000

    t0 = time.perf_counter()
    opening_pdf.parse_saldobalanse_text(header_attack)
    opening_pdf.parse_saldobalanse_text(dash_attack)
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"expected linear parsing (<1.0s), took {elapsed:.2f}s"


def test_opening_pdf_extract_pdf_text_caps_memory_incrementally_across_pages() -> None:
    pages: list[_Page] = []
    for _ in range(5):
        p = _Page()
        p.text(48, 750, "A" * 1000, size=9)
        pages.append(p)
    pdf_bytes = _build_pdf(pages)
    text, page_count = opening_pdf.extract_pdf_text(pdf_bytes)
    assert page_count == 5
    assert len(text) <= opening_pdf.MAX_TEXT_CHARS


# --- 4. Decimal rounding, whitespace GL filter, and omvendtAvgiftsplikt VAT --------


def test_decimal_coercion_handles_sqlite_float_drift_and_half_up() -> None:
    assert report._to_decimal(0.1 + 0.2) == Decimal("0.30")
    assert report._to_decimal(Decimal("0.005")) == Decimal("0.01")
    assert str(report._to_decimal(Decimal("-0.00"))) == "0.00"
    assert statutory_common._to_decimal(0.1 + 0.2) == Decimal("0.30")
    assert statutory_common._to_decimal(Decimal("0.025")) == Decimal("0.03")
    assert str(statutory_common._to_decimal(Decimal("-0.00"))) == "0.00"


def test_general_ledger_whitespace_filter_and_vat_report_omvendt_reconciliation(
    client: TestClient,
) -> None:
    session = register(client, "omvendt-audit@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Omvendt Test AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Switch company to omvendtAvgiftsplikt (mval § 3-30, output VAT only on code 86).
    async def setup_reverse_charge(db: AsyncSession) -> None:
        await db.execute(
            update(Company)
            .where(Company.id == cid)
            .values(vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value)
        )
        journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
        acc_cost = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "6800")
        )
        acc_bank = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        acc_vat = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2700")
        )
        tax_86 = await db.scalar(
            select(TaxCode).where(TaxCode.company_id == cid, TaxCode.standard_tax_code == "86")
        )
        assert journal and acc_cost and acc_bank and acc_vat and tax_86
        tx = Transaction(
            journal_id=journal.id,
            transaction_id="1",
            financial_year=2025,
            period=2,
            transaction_date=date(2025, 2, 15),
            gl_posting_date=date(2025, 2, 15),
            description="Kjøp av programvare fra utlandet",
            posted_at=utc_now(),
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=acc_cost.id,
                description="Programvare",
                debit=Decimal("10000.00"),
                credit=Decimal("0.00"),
                tax_code_id=tax_86.id,
                tax_rate=Decimal("0.250000"),
                tax_base=Decimal("10000.00"),
                debit_tax_amount=Decimal("2500.00"),
                credit_tax_amount=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=acc_cost.id,
                description="Ikke-fradragsberettiget mva",
                debit=Decimal("2500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="3",
                account_id=acc_vat.id,
                description="Utgående omvendt mva",
                debit=Decimal("0.00"),
                credit=Decimal("2500.00"),
            ),
            TransactionLine(
                record_id="4",
                account_id=acc_bank.id,
                description="Betaling",
                debit=Decimal("0.00"),
                credit=Decimal("10000.00"),
            ),
        ]
        db.add(tx)
        await db.flush()

    in_app(client, setup_reverse_charge)

    # Whitespace-only konto filter returns None account_filter (not "").
    gl_resp = client.get(
        f"/api/v1/companies/{cid}/regnskap/hovedbok",
        params={"fra": "2025-01-01", "til": "2025-12-31", "konto": "   "},
    )
    assert gl_resp.status_code == 200, gl_resp.text
    assert gl_resp.json()["account_filter"] is None

    # VAT report for omvendtAvgiftsplikt reports output VAT 2 500 and ZERO input deduction!
    vat_resp = client.get(
        f"/api/v1/companies/{cid}/regnskap/mva-spesifikasjon",
        params={"fra": "2025-01-01", "til": "2025-03-31"},
    )
    assert vat_resp.status_code == 200, vat_resp.text
    body = vat_resp.json()
    assert Decimal(body["total_output_vat"]) == Decimal("2500.00")
    assert Decimal(body["total_input_vat"]) == Decimal("0.00")
    assert Decimal(body["net_vat"]) == Decimal("2500.00")
    assert [row["side"] for row in body["summary"]] == ["utgaaende"]


# --- 5. Landbruk single-query ensure_accounts and Decimal API bounds ---------------


def test_landbruk_api_rejects_non_finite_and_combined_basis_overflow(client: TestClient) -> None:
    session = register(client, "bonde-bounds@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Fjordgard ENK",
            "first_financial_year": 2025,
            "organisation_form": "ENK",
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True}
        ).status_code
        == 200
    )

    # ensure_accounts idempotency on second call (no N+1, custom account preserved).
    async def check_ensure(db: AsyncSession) -> None:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        acc = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "4020")
        )
        assert acc is not None
        acc.description = "Egen bruk 4020"
        await db.flush()
        result = await landbruk.ensure_accounts(db, company=company)
        assert result.added == ()
        assert result.kept == ("4020",)

    in_app(client, check_ensure)

    # Non-finite Decimals refused on telling, uttak, and skattekort routes.
    for bad in ("NaN", "Infinity", "-Infinity"):
        r_count = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
            json={
                "aar": 2025,
                "lines": [{"side": "utgaende", "category": "korn", "quantity": bad}],
            },
        )
        assert r_count.status_code == 422, r_count.text

        r_uttak = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/uttak/kontroll",
            json={
                "aar": 2025,
                "lines": [{"product": "melk", "quantity": "1", "unit_value": bad}],
            },
        )
        assert r_uttak.status_code == 422, r_uttak.text

        r_card = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/landbruk/skattekort",
            json={"aar": 2025, "jordbruk_inngaaende_saldo": bad},
        )
        assert r_card.status_code == 422, r_card.text

    # Combined basis overflow even when jordbrukskonto_aktiv is False -> 422 invalid_farm_tax_card.
    r_sum = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2025,
            "jordbrukskonto_aktiv": False,
            "jordbruk_inngaaende_saldo": "999999999999.99",
            "jordbruk_overfoert_fra_drift": "999999999999.99",
        },
    )
    assert r_sum.status_code == 422, r_sum.text
    assert r_sum.json()["code"] == "invalid_farm_tax_card"

    # Individual out-of-range monetary value rejected at schema boundary.
    r_huge = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2025,
            "toemmer_inngaaende_saldo": "10000000000000.00",
        },
    )
    assert r_huge.status_code == 422, r_huge.text
