"""Pass-2 audit regression tests for be-ledger-reports-landbruk.

Covers:
1. Direct non-HTTP NUL-byte guard and single-account query scoping in
   ``statutory/general_ledger.py`` (handoff from ``be-ledger-core`` pass 6).
2. Standalone customer credit-note reference prefix (``Kreditnota ...``) in
   ``statutory/subledger.py``.
3. C1 control-character formula-injection hardening in ``report_csv.py``.
4. NFC Unicode normalization, Unicode line-break normalization, and C1 control
   stripping in ``report_pdf.py``.
5. ASCII-only digit matching, C1 stripping, strict JSON constant rejection,
   and presentation-signed negative equity (udekket tap) passiva flipping in
   ``opening_pdf.py``.
6. Decimal exponent-overflow / zero-exponent-bomb guards and NUL / illegal XML
   control-char rejection across ``api/v1/landbruk_arsoppgjor.py``.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.ledger import opening_pdf, report_csv, report_pdf, statutory
from myntos.domain.ledger.errors import AccountNotFoundError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from tests.conftest import register, write
from tests.test_kontoplan import in_app

# --- 1. General ledger NUL guard and single-account scoping -----------------------


def test_general_ledger_domain_guards_nul_bytes_directly_and_queries_cleanly(
    client: TestClient,
) -> None:
    session = register(client, "gl-nul-pass2@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Hovedbok Nul AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2025-03-10",
                "gross_amount": "1250.00",
                "description": "Salg mars",
                "payment_method": "bank",
            },
        ).status_code
        == 201
    )

    async def verify(db: AsyncSession) -> None:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None

        for bad in ("1920\x00", "\x00", "  \x00  ", "19\x0020"):
            with pytest.raises(AccountNotFoundError) as exc_info:
                await statutory.general_ledger(
                    db,
                    company=company,
                    start_date=date(2025, 1, 1),
                    end_date=date(2025, 12, 31),
                    account_number=bad,
                )
            assert "\x00" not in str(exc_info.value)

        # Whole-ledger query (no account_filter) and single-account query agree.
        full = await statutory.general_ledger(
            db,
            company=company,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
        )
        single = await statutory.general_ledger(
            db,
            company=company,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            account_number="1920",
        )
        assert len(single.accounts) == 1
        assert single.accounts[0].closing_balance == Decimal("1250.00")
        full_1920 = next(a for a in full.accounts if a.account_number == "1920")
        assert full_1920.closing_balance == single.accounts[0].closing_balance
        assert full.total_debit == full.total_credit

    in_app(client, verify)


# --- 2. Subledger standalone customer credit note label ---------------------------


def test_subledger_labels_standalone_customer_credit_note_as_kreditnota(
    client: TestClient,
) -> None:
    session = register(client, "subledger-cn-pass2@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Kreditnota Test AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    party_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Kredit AS",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert party_resp.status_code == 201, party_resp.text
    party_id = party_resp.json()["id"]

    async def setup_and_check(db: AsyncSession) -> None:
        company = await db.scalar(select(Company).where(Company.id == cid))
        journal = await db.scalar(select(Journal).where(Journal.company_id == cid).limit(1))
        acc_ar = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1500")
        )
        acc_rev = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "3000")
        )
        party = await db.scalar(select(Party).where(Party.id == party_id))
        assert company and journal and acc_ar and acc_rev and party

        tx = Transaction(
            journal_id=journal.id,
            transaction_id="99",
            financial_year=2025,
            period=4,
            transaction_date=date(2025, 4, 10),
            gl_posting_date=date(2025, 4, 10),
            description="Frittstående kreditnota",
            posted_at=utc_now(),
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=acc_rev.id,
                description="Kreditering",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=acc_ar.id,
                party_id=party.id,
                description="Kreditering kunde",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
        ]
        db.add(tx)
        await db.flush()

        cn = SalesDocument(
            company_id=cid,
            party_id=party.id,
            document_type=DocumentType.KREDITNOTA,
            status=InvoiceStatus.UTSTEDT,
            document_number="1001",
            issue_date=date(2025, 4, 10),
            due_date=date(2025, 4, 24),
            issued_at=utc_now(),
            buyer_name=party.name,
            seller_name=company.name,
            transaction_pk=tx.id,
        )
        db.add(cn)
        await db.flush()

        rep = await statutory.subledger(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            as_of=date(2025, 5, 1),
            period_start=date(2025, 1, 1),
        )
        assert rep.reconciles is True
        assert len(rep.parties) == 1
        row = rep.parties[0]
        assert row.closing_balance == Decimal("-500.00")
        assert row.aging.total == row.closing_balance
        assert len(row.open_items) == 1
        assert row.open_items[0].reference == "Kreditnota 1001"

    in_app(client, setup_and_check)


# --- 3. CSV C1 control-character formula bypass hardening -------------------------


def test_csv_safe_text_strips_c1_controls_and_neutralizes_formulas() -> None:
    assert report_csv._safe_text("\x90=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert report_csv._safe_text("\x80+1+1") == "'+1+1"
    assert report_csv._safe_text("\x9f-2*3") == "'-2*3"
    assert report_csv._safe_text("\x85=SUM(A1:A2)") == "' =SUM(A1:A2)"
    assert report_csv._safe_text("Hei\x81Verden") == "HeiVerden"


# --- 4. PDF NFC normalization and Unicode line-break / C1 stripping ---------------


def test_report_pdf_normalizes_nfd_and_strips_c1_and_unicode_line_breaks() -> None:
    # NFD-decomposed Norwegian "Årsregnskap gård" must normalize to NFC before width/slice.
    nfd = "A\u030arsregnskap ga\u030ard\u2028linje2\x90slutt"
    cleaned = report_pdf._clean_line(nfd)
    assert cleaned == "Årsregnskap gård linje2slutt"
    assert "\u030a" not in cleaned
    assert "\u2028" not in cleaned
    assert "\x90" not in cleaned

    # Truncating repeated NFD "a\u030a" must never leave a dangling "a…" without its ring.
    nfd_long = "a\u030a" * 60
    fitted = report_pdf._fit(nfd_long, 9.0, 50.0)
    assert fitted.endswith("…")
    assert all(ch == "å" for ch in fitted[:-1])

    company = Company(name="Ga\u030ard\x90 AS", orgnr="910000004")
    writer = report_pdf._ReportWriter(
        company=company,
        title="Rapport\u2029Tittel",
        period_label="2025",
        generated_on=date(2025, 12, 31),
    )
    writer.note("Merknad med A\u030a og\x80kontroll.")
    pdf_bytes = writer.finalize()
    text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    assert "Gård AS" in text
    assert "?" not in text


# --- 5. Opening PDF ASCII digits, JSON constants, and negative equity passiva -----


def test_opening_pdf_ignores_non_ascii_digits_and_rejects_json_nan() -> None:
    # Fullwidth / Arabic-Indic digits must NOT be accepted as NS 4102 account numbers.
    text = (
        "Konto  Kontonavn          Debet     Kredit\n"
        "1\uff19\uff12\uff10   FullwidthBank     5000,00\n"
        "1\u0669\u0662\u0660   ArabicBank        5000,00\n"
        "1920   Bank\x90Konto       10000,00\n"
        "2000   Aksjekapital                10000,00\n"
    )
    parsed = opening_pdf.parse_saldobalanse_text(text)
    assert parsed.balanced is True
    assert [r.account_number for r in parsed.balance_rows] == ["1920", "2000"]
    assert parsed.balance_rows[0].account_name == "Bank Konto"

    # KI fallback ignores non-ASCII account numbers and rejects bare NaN/Infinity tokens.
    ki_rows = opening_pdf._parse_ki_rows(
        '{"rows": ['
        '{"account_number": "1\\uff19\\uff12\\uff10", "debit": "500.00", "credit": "0.00"},'
        '{"account_number": "1920", "account_name": "Bank\\u0090AS",'
        ' "debit": "500.00", "credit": "0.00"}'
        "]}"
    )
    assert [(r.account_number, r.account_name) for r in ki_rows] == [("1920", "Bank AS")]

    for bad_json in (
        '{"rows": [{"account_number": "1920", "debit": NaN, "credit": 0}]}',
        '{"rows": [{"account_number": "1920", "debit": Infinity, "credit": 0}]}',
        '{"rows": [{"account_number": "1920", "debit": -Infinity, "credit": 0}]}',
    ):
        with pytest.raises(ValueError):
            opening_pdf._parse_ki_rows(bad_json)


def test_opening_pdf_flips_presentation_signed_passiva_with_negative_equity() -> None:
    """Årsregnskap with udekket tap (-10 000 under Egenkapital og gjeld) balances cleanly."""
    text = (
        "Balanse pr. 31.12.2025\n"
        "Konto  Post / konto                       2025          2024\n"
        "Eiendeler\n"
        "1920   Bankinnskudd                     50 000        40 000\n"
        "Egenkapital og gjeld\n"
        "2000   Aksjekapital                     30 000        30 000\n"
        "2050   Udekket tap                     -10 000       -15 000\n"
        "2400   Leverandørgjeld                  30 000        25 000\n"
    )
    result = opening_pdf.parse_saldobalanse_text(text)
    assert result.balanced is True
    assert result.total_debit == Decimal("60000.00")
    assert result.total_credit == Decimal("60000.00")
    assert [(r.account_number, r.debit, r.credit) for r in result.balance_rows] == [
        ("1920", Decimal("50000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("10000.00"), Decimal("0.00")),
        ("2400", Decimal("0.00"), Decimal("30000.00")),
    ]

    # Genuinely unbalanced sheet under Egenkapital og gjeld is NOT falsely flipped.
    unbalanced_text = (
        "Balanse pr. 31.12.2025\n"
        "Konto  Post / konto                       2025          2024\n"
        "Eiendeler\n"
        "1920   Bankinnskudd                     50 000        40 000\n"
        "Egenkapital og gjeld\n"
        "2000   Aksjekapital                     30 000        30 000\n"
        "2050   Udekket tap                      -5 000       -15 000\n"
    )
    unbalanced = opening_pdf.parse_saldobalanse_text(unbalanced_text)
    assert unbalanced.balanced is False


# --- 6. Landbruk API Decimal exponent bombs and NUL/control-byte rejection --------


def test_landbruk_api_blocks_decimal_overflow_exponent_bombs_and_nul_bytes(
    client: TestClient,
) -> None:
    session = register(client, "bonde-pass2@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Nordgard Pass2 ENK",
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

    # 1. Extreme exponents (previously unhandled HTTP 500 decimal.Overflow!) -> HTTP 422.
    for payload in (
        {"aar": 2025, "jordbruk_sats": "1e1000000"},
        {"aar": 2025, "jordbruk_sats": "-1e1000000"},
        {"aar": 2025, "toemmer_sats": "1e1000000"},
        {"aar": 2025, "jordbruk_inngaaende_saldo": "0e1000000"},
        {"aar": 2025, "ektefelle_andel_prosent": "0e-10000000"},
        {"aar": 2025, "jordbruk_sats": "85." + "0" * 5000},
    ):
        resp = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk/skattekort", json=payload)
        assert resp.status_code == 422, f"{payload}: {resp.status_code} {resp.text}"

    # Normal out-of-range rate still produces domain 422 invalid_farm_tax_card.
    out_of_range = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={"aar": 2025, "jordbruk_sats": "150"},
    )
    assert out_of_range.status_code == 422
    assert out_of_range.json()["code"] == "invalid_farm_tax_card"

    # Count and uttak reject extreme Decimal exponents too.
    for bad_num in ("1e1000000", "0e-10000000", "1." + "0" * 5000):
        r_cnt = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
            json={
                "aar": 2025,
                "lines": [{"side": "utgaende", "category": "korn", "quantity": bad_num}],
            },
        )
        assert r_cnt.status_code == 422, r_cnt.text

        r_ut = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/uttak/kontroll",
            json={
                "aar": 2025,
                "lines": [{"product": "melk", "quantity": "1", "unit_value": bad_num}],
            },
        )
        assert r_ut.status_code == 422, r_ut.text

    # 2. NUL and illegal XML C0 control characters rejected across all three endpoints.
    for bad_str in ("Nord\x00gard", "Nord\x07gard", "Nord\x1bgard"):
        r_card = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/landbruk/skattekort",
            json={"aar": 2025, "driftsenhet": bad_str},
        )
        assert r_card.status_code == 422, r_card.text

        r_cnt = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
            json={
                "aar": 2025,
                "lines": [
                    {
                        "side": "utgaende",
                        "category": "korn",
                        "quantity": "10",
                        "description": bad_str,
                    }
                ],
            },
        )
        assert r_cnt.status_code == 422, r_cnt.text

        r_ut = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/landbruk/uttak/kontroll",
            json={
                "aar": 2025,
                "lines": [
                    {
                        "product": "melk",
                        "quantity": "1",
                        "description": bad_str,
                    }
                ],
            },
        )
        assert r_ut.status_code == 422, r_ut.text
