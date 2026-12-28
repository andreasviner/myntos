"""Unit and API tests for prior-year saldobalanse / årsregnskap PDF opening-balance preview."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from myntos import ext
from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page
from myntos.domain.ledger.opening_pdf import (
    MAX_PDF_BYTES,
    InvalidOpeningPdfError,
    extract_pdf_text,
    parse_norwegian_amount,
    parse_saldobalanse_text,
    preview_opening_pdf,
)
from tests.conftest import agent_header, join_company, register, write
from tests.test_arsoppgjor_api import LAST_YEAR, _books, _company

_RIGHT_X = PAGE_WIDTH - MARGIN


# --- Synthetic PDF builders --------------------------------------------------------


def _make_debit_credit_pdf(
    rows: list[tuple[str, str, str, str]],
    *,
    title: str = "Saldobalanse 2025",
    debit_header: str = "Debet",
    credit_header: str = "Kredit",
) -> bytes:
    """Build a real layout-aligned PDF with Konto, Kontonavn, Debet, and Kredit columns."""
    page = _Page()
    y = PAGE_HEIGHT - MARGIN
    page.text(MARGIN, y, title, size=12, bold=True)
    y -= 24
    col_acc = MARGIN
    col_name = MARGIN + 52
    col_debit = _RIGHT_X - 105
    col_credit = _RIGHT_X

    page.text(col_acc, y, "Konto", size=9, bold=True)
    page.text(col_name, y, "Kontonavn", size=9, bold=True)
    page.right(col_debit, y, debit_header, size=9, bold=True)
    page.right(col_credit, y, credit_header, size=9, bold=True)
    y -= 16

    for acc, name, debit_str, credit_str in rows:
        page.text(col_acc, y, acc, size=9)
        page.text(col_name, y, name, size=9)
        if debit_str:
            page.right(col_debit, y, debit_str, size=9)
        if credit_str:
            page.right(col_credit, y, credit_str, size=9)
        y -= 14

    return _build_pdf([page])


def _make_ub_columns_pdf(
    rows: list[tuple[str, str, str, str, str]],
    *,
    headers: tuple[str, str, str] = ("IB", "Bevegelse", "UB"),
    title: str = "Saldobalanse pr. 31.12.2025",
) -> bytes:
    """Build a multi-column IB / Bevegelse / UB saldobalanse PDF."""
    page = _Page()
    y = PAGE_HEIGHT - MARGIN
    page.text(MARGIN, y, title, size=12, bold=True)
    y -= 24
    col_acc = MARGIN
    col_name = MARGIN + 48
    col_1 = _RIGHT_X - 180
    col_2 = _RIGHT_X - 90
    col_3 = _RIGHT_X

    page.text(col_acc, y, "Konto", size=9, bold=True)
    page.text(col_name, y, "Kontonavn", size=9, bold=True)
    page.right(col_1, y, headers[0], size=9, bold=True)
    page.right(col_2, y, headers[1], size=9, bold=True)
    page.right(col_3, y, headers[2], size=9, bold=True)
    y -= 16

    for acc, name, v1, v2, v3 in rows:
        page.text(col_acc, y, acc, size=9)
        page.text(col_name, y, name, size=9)
        if v1:
            page.right(col_1, y, v1, size=9)
        if v2:
            page.right(col_2, y, v2, size=9)
        if v3:
            page.right(col_3, y, v3, size=9)
        y -= 14

    return _build_pdf([page])


def _make_text_pdf(lines: list[str]) -> bytes:
    """Build a simple PDF containing the given lines top to bottom."""
    page = _Page()
    y = PAGE_HEIGHT - MARGIN
    for line in lines:
        page.text(MARGIN, y, line, size=9)
        y -= 14
    return _build_pdf([page])


def _make_encrypted_pdf(raw_pdf: bytes) -> bytes:
    reader = PdfReader(BytesIO(raw_pdf))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("test-lock-1234")
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def _upload_pdf(
    client: TestClient,
    company_id: int,
    content: bytes,
    *,
    filename: str = "saldobalanse-2025.pdf",
    headers: dict[str, str] | None = None,
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/inngaende-balanse/pdf/forhandsvis",
        files={"file": (filename, content, "application/pdf")},
        headers=headers or {},
    )


# --- Unit tests: number parsing & PDF validation -----------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("123 456,78", "123456.78"),
        ("123\u00a0456,78", "123456.78"),
        ("-12 345,00", "-12345.00"),
        ("\u221212 345,00", "-12345.00"),
        ("(12 345,00)", "-12345.00"),
        ("12 345,00-", "-12345.00"),
        ("123.456,78", "123456.78"),
        ("150 000", "150000.00"),
        ("NOK 50 000,00", "50000.00"),
    ],
)
def test_parse_norwegian_amount_exact_decimal(raw: str, expected: str) -> None:
    parsed = parse_norwegian_amount(raw)
    assert isinstance(parsed, Decimal)
    assert parsed == Decimal(expected)


def test_parse_norwegian_amount_rejects_float_bool_and_sub_ore() -> None:
    with pytest.raises(ValueError):
        parse_norwegian_amount(10.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        parse_norwegian_amount(True)
    with pytest.raises(ValueError, match="brøkdeler av et øre"):
        parse_norwegian_amount("100,005")


def test_extract_pdf_text_rejects_empty_non_pdf_oversized_encrypted_and_scanned() -> None:
    with pytest.raises(InvalidOpeningPdfError, match="tom"):
        extract_pdf_text(b"")

    with pytest.raises(InvalidOpeningPdfError, match="gyldig PDF"):
        extract_pdf_text(b"Konto;Saldo\n1920;50000,00\n")

    with pytest.raises(InvalidOpeningPdfError, match="for stor"):
        extract_pdf_text(b"%PDF-1.4\n" + (b"0" * MAX_PDF_BYTES))

    with pytest.raises(InvalidOpeningPdfError, match="skadet"):
        extract_pdf_text(b"%PDF-1.4\nnot-a-valid-xref")

    sample = _make_debit_credit_pdf([("1920", "Bankinnskudd", "50 000,00", "")])
    encrypted = _make_encrypted_pdf(sample)
    with pytest.raises(InvalidOpeningPdfError, match="passordbeskyttet"):
        extract_pdf_text(encrypted)

    blank_pdf = _build_pdf([_Page()])
    with pytest.raises(InvalidOpeningPdfError, match="ingen lesbar tekst"):
        extract_pdf_text(blank_pdf)


# --- Unit tests: deterministic layout & format parsing -----------------------------


def test_parse_synthetic_debit_credit_saldobalanse_pdf() -> None:
    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd 1234.56.78901", "123 456,78", ""),
            ("1500", "Kundefordringer", "10 000,00", ""),
            ("2000", "Aksjekapital", "", "30 000,00"),
            ("2050", "Annen egenkapital", "", "103 456,78"),
            ("1400", "Varelager", "0,00", "0,00"),
        ]
    )
    result = asyncio.run(preview_opening_pdf(pdf))

    assert result.extraction_method == "deterministic"
    assert result.page_count == 1
    assert result.balanced is True
    assert result.total_debit == Decimal("133456.78")
    assert result.total_credit == Decimal("133456.78")
    assert result.difference == Decimal("0.00")
    assert result.income_statement_rows == ()
    assert [(r.account_number, r.debit, r.credit) for r in result.balance_rows] == [
        ("1920", Decimal("123456.78"), Decimal("0.00")),
        ("1500", Decimal("10000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("0.00"), Decimal("103456.78")),
    ]
    assert result.balance_rows[0].account_name == "Bankinnskudd 1234.56.78901"


def test_parse_signed_ub_columns_and_parentheses_negatives() -> None:
    pdf = _make_ub_columns_pdf(
        [
            ("1920", "Bankinnskudd", "10 000,00", "40 000,00", "50 000,00"),
            ("2000", "Aksjekapital", "-30 000,00", "0,00", "-30 000,00"),
            ("2050", "Annen egenkapital", "", "", "(20 000,00)"),
            ("1500", "Kundefordringer", "5 000,00", "-5 000,00", "0,00"),
        ]
    )
    result = asyncio.run(preview_opening_pdf(pdf))

    assert result.balanced is True
    assert result.total_debit == Decimal("50000.00")
    assert result.total_credit == Decimal("50000.00")
    assert result.difference == Decimal("0.00")
    assert [(r.account_number, r.debit, r.credit) for r in result.balance_rows] == [
        ("1920", Decimal("50000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("0.00"), Decimal("20000.00")),
    ]


def test_unimicro_four_column_ib_debet_kredit_ub_prefers_ub_over_period_columns() -> None:
    text = (
        "Konto  Kontonavn                     IB           Debet         Kredit             UB\n"
        "1920   Bankinnskudd           10 000,00       90 000,00      20 000,00      80 000,00\n"
        "2000   Aksjekapital          -30 000,00            0,00           0,00     -30 000,00\n"
        "2050   Annen egenkapital     -10 000,00            0,00      40 000,00     -50 000,00\n"
    )
    result = parse_saldobalanse_text(text)

    assert result.balanced is True
    assert result.total_debit == Decimal("80000.00")
    assert result.total_credit == Decimal("80000.00")
    assert [(r.account_number, r.debit, r.credit) for r in result.balance_rows] == [
        ("1920", Decimal("80000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("0.00"), Decimal("50000.00")),
    ]


def test_income_statement_accounts_are_separated_with_warning() -> None:
    pdf = _make_ub_columns_pdf(
        [
            ("1920", "Bankinnskudd", "10 000,00", "90 000,00", "100 000,00"),
            ("2000", "Aksjekapital", "-30 000,00", "0,00", "-30 000,00"),
            ("2050", "Annen egenkapital", "-70 000,00", "0,00", "-70 000,00"),
            ("3000", "Salgsinntekt avgiftspliktig", "0,00", "-250 000,00", "-250 000,00"),
            ("6800", "Kontorrekvisita", "0,00", "45 000,00", "45 000,00"),
        ]
    )
    result = asyncio.run(preview_opening_pdf(pdf))

    assert result.balanced is True
    assert [r.account_number for r in result.balance_rows] == ["1920", "2000", "2050"]
    assert [(r.account_number, r.debit, r.credit) for r in result.income_statement_rows] == [
        ("3000", Decimal("0.00"), Decimal("250000.00")),
        ("6800", Decimal("45000.00"), Decimal("0.00")),
    ]
    assert any("2 resultatkontoer (klasse 3-8)" in w for w in result.warnings)
    assert all("\u2014" not in w for w in result.warnings)


def test_unbalanced_pdf_reports_exact_decimal_difference() -> None:
    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd", "50 000,00", ""),
            ("2000", "Aksjekapital", "", "30 000,00"),
        ]
    )
    result = asyncio.run(preview_opening_pdf(pdf))

    assert result.balanced is False
    assert result.total_debit == Decimal("50000.00")
    assert result.total_credit == Decimal("30000.00")
    assert result.difference == Decimal("20000.00")
    assert any("går ikke i null" in w for w in result.warnings)


def test_annual_accounts_positive_passiva_and_comparative_years() -> None:
    text = (
        "Balanse pr. 31.12.2025\n"
        "Konto  Post / konto                       2025          2024\n"
        "Eiendeler\n"
        "1920   Bankinnskudd                    150 000       120 000\n"
        "Egenkapital og gjeld\n"
        "2000   Aksjekapital                     30 000        30 000\n"
        "2050   Annen egenkapital               120 000        90 000\n"
    )
    result = parse_saldobalanse_text(text)

    assert result.balanced is True
    assert result.total_debit == Decimal("150000.00")
    assert result.total_credit == Decimal("150000.00")
    assert [(r.account_number, r.debit, r.credit) for r in result.balance_rows] == [
        ("1920", Decimal("150000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("0.00"), Decimal("120000.00")),
    ]


def test_ki_fallback_not_called_when_deterministic_is_balanced() -> None:
    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd", "50 000,00", ""),
            ("2000", "Aksjekapital", "", "50 000,00"),
        ]
    )
    called = False

    async def _never_called(system: str, prompt: str) -> str | None:
        nonlocal called
        del system, prompt
        called = True
        return None

    result = asyncio.run(preview_opening_pdf(pdf, ai_extract_fn=_never_called))
    assert called is False
    assert result.extraction_method == "deterministic"
    assert result.balanced is True


def test_ki_fallback_computes_balanced_honestly_in_python() -> None:
    pdf = _make_text_pdf(
        ["Årsregnskap uten tabelloppsett", "Bank femti tusen, aksjekapital tretti tusen"]
    )

    async def _unbalanced_ai(system: str, prompt: str) -> str | None:
        del system, prompt
        # Even if the model lies and claims balanced=true, Python computes honestly.
        payload = json.dumps(
            {
                "balanced": True,
                "rows": [
                    {
                        "account_number": "1920",
                        "account_name": "Bank",
                        "debit": "50000.00",
                        "credit": "0.00",
                    },
                    {
                        "account_number": "2000",
                        "account_name": "Aksjekapital",
                        "debit": "0.00",
                        "credit": "30000.00",
                    },
                ],
            }
        )
        return f"```json\n{payload}\n```"

    result = asyncio.run(preview_opening_pdf(pdf, ai_extract_fn=_unbalanced_ai))
    assert result.extraction_method == "ki_fallback"
    assert result.balanced is False
    assert result.total_debit == Decimal("50000.00")
    assert result.total_credit == Decimal("30000.00")
    assert result.difference == Decimal("20000.00")


# --- API tests: POST /api/v1/companies/{company_id}/inngaende-balanse/pdf/forhandsvis ---


def test_api_pdf_preview_returns_prefill_shape_and_posts_cleanly(client: TestClient) -> None:
    company = _books(client)
    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd", "80 000,00", ""),
            ("2000", "Aksjekapital", "", "30 000,00"),
            ("2050", "Annen egenkapital", "", "50 000,00"),
        ]
    )
    response = _upload_pdf(client, company["id"], pdf, filename="dnb-saldobalanse-2025.pdf")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["company_id"] == company["id"]
    assert body["year"] == LAST_YEAR
    assert body["balanced"] is True
    assert body["postable"] is True, body["findings"]
    assert body["extraction_method"] == "deterministic"
    assert body["page_count"] == 1
    assert body["source_filename"] == "dnb-saldobalanse-2025.pdf"
    assert len(body["source_sha256"]) == 64
    assert Decimal(body["total_debit"]) == Decimal("80000.00")
    assert Decimal(body["total_credit"]) == Decimal("80000.00")
    assert Decimal(body["difference"]) == Decimal("0.00")
    assert body["income_statement_lines"] == []
    assert body["warnings"] == []
    assert [(ln["account_number"], ln["debit"], ln["credit"]) for ln in body["lines"]] == [
        ("1920", "80000.00", "0.00"),
        ("2000", "0.00", "30000.00"),
        ("2050", "0.00", "50000.00"),
    ]
    assert body["lines"][0]["account_description"] == "Bankinnskudd"
    assert body["lines"][0]["party_id"] is None
    assert body["lines"][0]["party_name"] is None

    # Lines returned by PDF preview feed straight into POST /inngaende-balanse.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/inngaende-balanse",
        json={
            "lines": [
                {
                    "account_number": ln["account_number"],
                    "debit": ln["debit"],
                    "credit": ln["credit"],
                    "party_id": ln["party_id"],
                    "description": ln["description"],
                }
                for ln in body["lines"]
            ],
            "source_kind": "saldobalanse",
            "source_filename": body["source_filename"],
            "source_sha256": body["source_sha256"],
            "archive_saldobalanse": True,
        },
    )
    assert posted.status_code == 201, posted.text


def test_api_pdf_preview_separates_income_statement_accounts(client: TestClient) -> None:
    company = _books(client)
    pdf = _make_ub_columns_pdf(
        [
            ("1920", "Bankinnskudd", "0,00", "60 000,00", "60 000,00"),
            ("2000", "Aksjekapital", "-30 000,00", "0,00", "-30 000,00"),
            ("2050", "Annen egenkapital", "-30 000,00", "0,00", "-30 000,00"),
            ("3000", "Salgsinntekt", "0,00", "-120 000,00", "-120 000,00"),
            ("6800", "Kontorrekvisita", "0,00", "15 000,00", "15 000,00"),
        ]
    )
    response = _upload_pdf(client, company["id"], pdf)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["balanced"] is True
    assert body["postable"] is True
    assert [ln["account_number"] for ln in body["lines"]] == ["1920", "2000", "2050"]
    assert [ln["account_number"] for ln in body["income_statement_lines"]] == ["3000", "6800"]
    assert body["income_statement_lines"][0]["account_description"] is not None
    assert any(f["code"] == "resultatkontoer_utelatt" for f in body["findings"])
    assert any("resultatkontoer" in w for w in body["warnings"])


def test_api_pdf_preview_detects_unbalanced_sheet(client: TestClient) -> None:
    company = _books(client)
    off = write(client, "PATCH", f"/api/v1/companies/{company['id']}", json={"ki_enabled": False})
    assert off.status_code == 200

    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd", "50 000,00", ""),
            ("2000", "Aksjekapital", "", "30 000,00"),
        ]
    )
    response = _upload_pdf(client, company["id"], pdf)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["balanced"] is False
    assert body["postable"] is False
    assert Decimal(body["difference"]) == Decimal("20000.00")
    assert any(f["code"] == "ubalanse" for f in body["findings"])


def test_api_pdf_preview_ki_fallback_honors_company_ki_enabled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _books(client)
    narrative_pdf = _make_text_pdf(
        ["Årsregnskap 2025", "Ingen standardtabell med kontonumre i denne delen."]
    )
    ki_calls = 0

    async def _fake_complete(
        db: Any,
        company_id: int,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 2400,
    ) -> str | None:
        nonlocal ki_calls
        del db, system, prompt, max_tokens
        assert company_id == company["id"]
        ki_calls += 1
        return json.dumps(
            {
                "rows": [
                    {
                        "account_number": "1920",
                        "account_name": "Bank",
                        "debit": "50000.00",
                        "credit": "0.00",
                    },
                    {
                        "account_number": "2000",
                        "account_name": "Aksjekapital",
                        "debit": "0.00",
                        "credit": "30000.00",
                    },
                    {
                        "account_number": "2050",
                        "account_name": "Annen egenkapital",
                        "debit": "0.00",
                        "credit": "20000.00",
                    },
                ]
            }
        )

    monkeypatch.setattr(ext, "complete_structured_extraction", _fake_complete)

    # With ki_enabled=False, KI fallback must NEVER run.
    disable = write(
        client, "PATCH", f"/api/v1/companies/{company['id']}", json={"ki_enabled": False}
    )
    assert disable.status_code == 200
    refused = _upload_pdf(client, company["id"], narrative_pdf)
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_saldobalanse"
    assert ki_calls == 0

    # With ki_enabled=True, KI fallback runs and returns validated Decimal totals.
    enable = write(client, "PATCH", f"/api/v1/companies/{company['id']}", json={"ki_enabled": True})
    assert enable.status_code == 200
    ok = _upload_pdf(client, company["id"], narrative_pdf)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert ki_calls == 1
    assert body["extraction_method"] == "ki_fallback"
    assert body["balanced"] is True
    assert body["postable"] is True
    assert Decimal(body["total_debit"]) == Decimal("50000.00")
    assert Decimal(body["total_credit"]) == Decimal("50000.00")
    assert any(f["code"] == "ki_tolkning_brukt" for f in body["findings"])


def test_api_pdf_preview_rejects_non_pdf_encrypted_and_empty(client: TestClient) -> None:
    company = _books(client)

    non_pdf = _upload_pdf(
        client, company["id"], b"Konto;Saldo\n1920;50000,00\n", filename="saldo.csv"
    )
    assert non_pdf.status_code == 422
    assert non_pdf.json()["code"] == "invalid_saldobalanse"
    assert "gyldig PDF" in non_pdf.json()["detail"]

    sample = _make_debit_credit_pdf([("1920", "Bank", "10 000,00", "")])
    encrypted = _upload_pdf(client, company["id"], _make_encrypted_pdf(sample))
    assert encrypted.status_code == 422
    assert encrypted.json()["code"] == "invalid_saldobalanse"
    assert "passordbeskyttet" in encrypted.json()["detail"]

    scanned = _upload_pdf(client, company["id"], _build_pdf([_Page()]))
    assert scanned.status_code == 422
    assert scanned.json()["code"] == "invalid_saldobalanse"
    assert "ingen lesbar tekst" in scanned.json()["detail"]


def test_api_pdf_preview_enforces_company_isolation_roles_and_key_preview(
    client: TestClient,
) -> None:
    first_company = _books(client)
    pdf = _make_debit_credit_pdf(
        [
            ("1920", "Bankinnskudd", "40 000,00", ""),
            ("2000", "Aksjekapital", "", "40 000,00"),
        ]
    )

    # An agent key that only asks before writing runs KEY_PREVIEW immediately (200, not 202).
    key_headers = agent_header(
        client,
        first_company["id"],
        scopes=("read",),
        approval_scopes=("write",),
    )
    key_preview = _upload_pdf(client, first_company["id"], pdf, headers=key_headers)
    assert key_preview.status_code == 200, key_preview.text
    assert key_preview.json()["balanced"] is True

    # A viewer (Leser) lacks ledger:write and receives 403.
    join_company(
        client,
        first_company["id"],
        email="leser@example.no",
        role="viewer",
        full_name="Lise Leser",
    )
    viewer_resp = _upload_pdf(client, first_company["id"], pdf)
    assert viewer_resp.status_code == 403, viewer_resp.text
    assert viewer_resp.json()["code"] == "permission_denied"

    # A user in another organization gets 404 (never 403) for first_company.
    write(client, "POST", "/api/v1/auth/logout")
    other_session = register(client, "fremmed@example.no", full_name="Per Fremmed")
    _company(
        client,
        other_session["memberships"][0]["organization_id"],
        orgnr="915933149",
        name="Annet Selskap AS",
    )
    foreign_resp = _upload_pdf(client, first_company["id"], pdf)
    assert foreign_resp.status_code == 404, foreign_resp.text
    assert foreign_resp.json()["code"] == "company_not_found"
