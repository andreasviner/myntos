"""PDF bank statement parsing, balance checks, KI fallback, and API import tests."""

from __future__ import annotations

import io
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from myntos import ext
from myntos.core import i18n
from myntos.domain.bank import pdf_import
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.ledger.cashflow import CashFlowDirection
from tests.conftest import PASSWORD, agent_header, join_company, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH_CAMT = (FIXTURES / "camt053_v02_mars.xml").read_bytes()

ACCOUNT = "15062033158"
ACCOUNT_IBAN = "NO65 1506 2033 158"
YEAR = 2026


def _make_pdf_pages(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page WinAnsi PDF containing Norwegian text readable by pypdf."""
    objects: list[bytes] = [b"", b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n", b""]
    page_ids, font_id = [], 3 + len(pages) * 2
    for page_lines in pages:
        pid, sid = len(objects), len(objects) + 1
        page_ids.append(pid)
        ops = ["BT", "/F1 10 Tf", "40 780 Td", "14 TL"] + [
            f"{'' if i == 0 else 'T* '}("
            + ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            + ") Tj"
            for i, ln in enumerate(page_lines)
        ]
        stream = "\n".join([*ops, "ET"]).encode("cp1252")
        page_obj = (
            f"{pid} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {sid} 0 R >> endobj\n"
        )
        objects.append(page_obj.encode())
        objects.append(
            f"{sid} 0 obj << /Length {len(stream)} >> stream\n".encode()
            + stream
            + b"\nendstream endobj\n"
        )
    objects.append(
        f"{font_id} 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        f"/Encoding /WinAnsiEncoding >> endobj\n".encode()
    )
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = (
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >> endobj\n".encode()
    )
    out, offsets = bytearray(b"%PDF-1.4\n"), [0]
    for obj in objects[1:]:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    out.extend("".join(f"{off:010d} 00000 n \n" for off in offsets[1:]).encode())
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def _make_pdf(text: str | list[str]) -> bytes:
    return _make_pdf_pages([text.strip().splitlines() if isinstance(text, str) else text])


def _make_encrypted_pdf(lines: list[str], secret: str) -> bytes:
    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(_make_pdf(lines))).pages:
        writer.add_page(page)
    writer.encrypt(secret)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _post_pdf(
    client: TestClient,
    url: str,
    pdf: bytes,
    *,
    name: str = "test.pdf",
    data: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    files = {"file": (name, pdf, "application/pdf")}
    if headers is not None:
        return client.post(url, data=data, files=files, headers=headers)
    return write(client, "POST", url, data=data, files=files)


def _company(
    client: TestClient, *, orgnr: str = "910000004", session: dict[str, Any] | None = None
) -> dict[str, Any]:
    session = session or register(client)
    payload: dict[str, Any] = {
        "organization_id": session["memberships"][0]["organization_id"],
        "orgnr": orgnr,
        "name": "PDF Bank Test AS",
        "first_financial_year": YEAR,
        "vat_registered": True,
        "bank_account": ACCOUNT,
    }
    resp = write(client, "POST", "/api/v1/companies", json=payload)
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- Deterministic Norwegian bank parsers -------------------------------------------


async def test_parse_dnb_pdf_verified_balance_and_continuations() -> None:
    pdf = _make_pdf(
        """
DNB Bank ASA
Kontoutskrift
Kontonummer: 1506.20.33158
Periode: 01.03.2026 - 31.03.2026
Saldo fra forrige kontoutskrift: 10 000,00
Dato  Forklaring  Rentedato  Ut fra konto  Inn på konto
05.03  Innbetaling Kunde Nord AS  05.03  5 000,00
KID: 0000123456
12.03  Varekjøp Kontorland AS  12.03  1 250,00
Ref: DNB-2026-002
18.03  Gebyr kontohold  18.03  49,00
Ny saldo: 13 701,00
"""
    )
    parsed = await pdf_import.parse_pdf_statement(pdf)
    assert (parsed.detected_bank, parsed.detected_account_number) == ("DNB", ACCOUNT)
    assert (parsed.from_date, parsed.to_date) == (date(2026, 3, 1), date(2026, 3, 31))
    assert (parsed.opening_balance, parsed.closing_balance) == (
        Decimal("10000.00"),
        Decimal("13701.00"),
    )
    assert parsed.has_verified_balance is True and parsed.extraction_method == "deterministic"
    e0, e1, e2 = parsed.entries
    assert (e0.booking_date, e0.value_date, e0.direction, e0.amount, e0.kid) == (
        date(2026, 3, 5),
        date(2026, 3, 5),
        CashFlowDirection.INN,
        Decimal("5000.00"),
        "0000123456",
    )
    assert (e1.direction, e1.amount, e1.bank_reference) == (
        CashFlowDirection.UT,
        Decimal("1250.00"),
        "DNB-2026-002",
    )
    assert (e2.direction, e2.amount) == (CashFlowDirection.UT, Decimal("49.00"))


async def test_parse_sparebank1_trailing_minus_and_unbooked_skip() -> None:
    pdf = _make_pdf(
        """
SpareBank 1 Østlandet
Kontoutskrift
Kontonr.: 1506 20 33158
Periode: 01.03.2026 - 31.03.2026
Inngående saldo 25 000,00
Dato  Beskrivelse  Rentedato  Ut av konto  Inn på konto
04.03.2026  Strømregning Fjordkraft  04.03.2026  890,50-
10.03.2026  Vipps oppgjør  10.03.2026  3 200,00
15.03.2026  Avtalegiro Telenor Norge AS  15.03.2026  599,00-
KID: 99887766
Reserverte transaksjoner
20.03.2026  Kortkjøp Kafe  20.03.2026  89,00-
Utgående saldo 26 710,50
"""
    )
    parsed = await pdf_import.parse_pdf_statement(pdf)
    assert (parsed.detected_bank, parsed.detected_account_number) == ("SpareBank 1", ACCOUNT)
    assert (parsed.skipped_unbooked, parsed.has_verified_balance) == (1, True)
    assert (parsed.opening_balance, parsed.closing_balance) == (
        Decimal("25000.00"),
        Decimal("26710.50"),
    )
    assert len(parsed.entries) == 3
    assert (parsed.entries[0].direction, parsed.entries[0].amount) == (
        CashFlowDirection.UT,
        Decimal("890.50"),
    )
    assert parsed.entries[2].kid == "99887766"


async def test_parse_nordea_sbanken_folio_and_generic_multipage() -> None:
    # Nordea: ISO dates + signed Beløp + running Saldo
    nordea = await pdf_import.parse_pdf_statement(
        _make_pdf(
            """
Nordea Bank Abp, filial i Norge
Kontonummer: 1506.20.33158
Periode: 2026-03-01 - 2026-03-31
Inngående saldo: 50 000,00 NOK
Bokføringsdato  Tekst  Rentedato  Beløp  Saldo
2026-03-03  Innbetaling Faktura 204  2026-03-03  12 500,00  62 500,00
2026-03-08  Leverandørbetaling Skyservice AS  2026-03-08  -4 375,00  58 125,00
2026-03-20  Bankgebyr  2026-03-20  -65,00  58 060,00
Utgående saldo: 58 060,00 NOK
"""
        )
    )
    assert (nordea.detected_bank, nordea.has_verified_balance) == ("Nordea", True)
    assert [e.amount for e in nordea.entries] == [
        Decimal("12500.00"),
        Decimal("4375.00"),
        Decimal("65.00"),
    ]

    # Sbanken: DD.MM.YY + dual dates + Arkivreferanse + dual Ut/Inn 0,00 columns
    sbanken = await pdf_import.parse_pdf_statement(
        _make_pdf(
            """
Sbanken
Kontonummer: 1506 20 33158
Periode: 01.03.2026 til 31.03.2026
Inngående saldo  8 000,00
Bokført  Rentedato  Arkivreferanse  Tekst  Ut fra konto  Inn på konto
06.03.26  06.03.26  SBK-1001  Betaling Posten Bring AS  450,00  0,00
14.03.26  14.03.26  SBK-1002  Overføring fra kunde  0,00  2 500,00
Utgående saldo  10 050,00
"""
        )
    )
    assert (sbanken.detected_bank, sbanken.has_verified_balance) == ("Sbanken", True)
    assert (sbanken.entries[0].booking_date, sbanken.entries[0].bank_reference) == (
        date(2026, 3, 6),
        "SBK-1001",
    )
    assert [e.direction for e in sbanken.entries] == [CashFlowDirection.UT, CashFlowDirection.INN]

    # Folio: Norwegian IBAN + signed amounts + running Saldo
    folio = await pdf_import.parse_pdf_statement(
        _make_pdf(
            f"""
Folio AS
Kontoutskrift Driftskonto
Kontonummer: {ACCOUNT_IBAN}
Periode: 01.03.2026 - 31.03.2026
Inngående saldo: 15 000,00
Dato  Beskrivelse  Beløp  Saldo
01.03.2026  Stripe utbetaling  +8 400,00  23 400,00
09.03.2026  Figma kortkjøp  -320,50  23 079,50
25.03.2026  Husleie Næringsbygg AS  -9 500,00  13 579,50
Utgående saldo: 13 579,50
"""
        )
    )
    assert (folio.detected_bank, folio.detected_account_number, folio.has_verified_balance) == (
        "Folio",
        ACCOUNT,
        True,
    )

    # Generic multi-page with year wrap and missing balances (honest False)
    p1 = [
        "Kontoutskrift Bedrift",
        "Periode: 15.12.2025 - 15.01.2026",
        "Side 1 av 2",
        "Dato  Tekst  Beløp",
        "28.12  Kundeinnbetaling Prosjekt A  4 000,00",
    ]
    p2 = ["Side 2 av 2", "Dato  Tekst  Beløp", "05.01  Kontorrekvisita Staples  -600,00"]
    gen = await pdf_import.parse_pdf_statement(_make_pdf_pages([p1, p2]))
    assert (gen.detected_bank, gen.page_count, gen.has_verified_balance) == (
        "Generisk PDF",
        2,
        False,
    )
    assert gen.opening_balance is None and gen.closing_balance is None
    assert [e.booking_date for e in gen.entries] == [date(2025, 12, 28), date(2026, 1, 5)]


# --- Balance verification, KI fallback, and malformed PDF rejections ----------------


async def test_balance_mismatch_ki_fallback_and_prompt_i18n() -> None:
    bad_bal_pdf = _make_pdf(
        """
DNB Bank ASA
Kontonummer: 1506.20.33158
Periode: 01.03.2026 - 31.03.2026
Inngående saldo: 10 000,00
Dato  Forklaring  Beløp
05.03.2026  Innbetaling  5 000,00
12.03.2026  Varekjøp  -1 000,00
Utgående saldo: 15 500,00
"""
    )
    det = await pdf_import.parse_pdf_statement(bad_bal_pdf)
    assert det.has_verified_balance is False and det.extraction_method == "deterministic"
    assert any("stemmer ikke" in w for w in det.warnings)

    calls: list[str] = []

    async def _mock_ai(text: str) -> str:
        calls.append(text)
        return json.dumps(
            {
                "bank": "DNB",
                "account_number": ACCOUNT,
                "currency": "NOK",
                "opening_balance": "10000.00",
                "closing_balance": "15500.00",
                "transactions": [
                    {"booking_date": "2026-03-05", "direction": "inn", "amount": "5000.00"},
                    {"booking_date": "2026-03-12", "direction": "ut", "amount": "1000.00"},
                    {"booking_date": "2026-03-19", "direction": "inn", "amount": 1500.00},
                ],
            }
        )

    ai_res = await pdf_import.parse_pdf_statement(bad_bal_pdf, ai_extract_fn=_mock_ai)
    assert len(calls) == 1 and ai_res.extraction_method == "ai_assisted"
    assert ai_res.has_verified_balance is True and isinstance(ai_res.entries[2].amount, Decimal)
    assert any("KI-hjelp" in w for w in ai_res.warnings)

    # KI must NOT run when deterministic succeeds with verified balance.
    good_pdf = _make_pdf(
        "Folio AS\nInngående saldo: 1 000,00\nDato  Tekst  Beløp\n"
        "01.03.2026  Betaling  -250,00\nUtgående saldo: 750,00"
    )
    await pdf_import.parse_pdf_statement(good_pdf, ai_extract_fn=_mock_ai)
    assert len(calls) == 1

    # Language parity for prompts (nb default, en when active, zero em dashes).
    sys_nb, pr_nb = pdf_import.build_ai_extraction_prompts("tekst")
    assert "norsk bankkontoutskrift" in sys_nb and "\u2014" not in sys_nb + pr_nb
    tok = i18n._current_lang.set("en")
    try:
        sys_en, pr_en = pdf_import.build_ai_extraction_prompts("sample")
        assert "Norwegian bank statement" in sys_en and "Extract the bank statement" in pr_en
    finally:
        i18n._current_lang.reset(tok)


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        (b"", "tom"),
        (b"Dato;Tekst;Belop\n2026-03-01;X;100,00\n", "%PDF-"),
        (b"%PDF-1.7\nnot-a-valid-xref-stream\n", "kunne ikke lese PDF"),
    ],
)
async def test_rejects_bad_encrypted_scanned_and_oversized(raw: bytes, fragment: str) -> None:
    with pytest.raises(InvalidBankStatementError, match=fragment):
        await pdf_import.parse_pdf_statement(raw)


async def test_rejects_encrypted_scanned_and_oversized_pdfs() -> None:
    with pytest.raises(DocumentTooLargeError, match="25 MB"):
        pdf_import.validate_pdf_bytes(b"%PDF-1.4\n" + b"0" * MAX_ATTACHMENT_BYTES)
    with pytest.raises(InvalidBankStatementError, match="passordbeskyttet"):
        await pdf_import.parse_pdf_statement(_make_encrypted_pdf(["Kontoutskrift"], "hemmelig"))
    with pytest.raises(InvalidBankStatementError, match="ingen lesbar tekst"):
        await pdf_import.parse_pdf_statement(_make_pdf([""]))


# --- API preview, import, dedup, KI gating & isolation tests ------------------------


def test_pdf_api_preview_import_download_override_and_dedup(client: TestClient) -> None:
    company = _company(client)
    cid, ba_id = company["id"], company["bank_accounts"][0]["id"]
    dnb_pdf = _make_pdf(
        """
DNB Bank ASA
Kontoutskrift
Kontonummer: 1506.20.33158
Periode: 01.03.2026 - 31.03.2026
Inngående saldo: 10 000,00
Dato  Forklaring  Rentedato  Beløp
10.03.2026  Innbetaling faktura KID: 100001  10.03.2026  +12 500,00
14.03.2026  Kontorland AS  14.03.2026  -1 250,00
Utgående saldo: 21 250,00
"""
    )

    prev = _post_pdf(
        client, f"/api/v1/companies/{cid}/bank/pdf/forhandsvis", dnb_pdf, name="dnb-mars.pdf"
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert (p["company_id"], p["detected_bank"], p["account_number"]) == (cid, "DNB", ACCOUNT)
    assert p["suggested_bank_account_id"] == ba_id
    assert p["period"] == {"from_date": "2026-03-01", "to_date": "2026-03-31"}
    assert (p["opening_balance"], p["closing_balance"], p["has_verified_balance"]) == (
        "10000.00",
        "21250.00",
        True,
    )
    assert (
        p["extraction_method"] == "deterministic" and p["transactions"][0]["amount"] == "12500.00"
    )
    assert client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter").json() == []

    # Import auto-matches detected registered account and archives PDF verbatim.
    imp = _post_pdf(client, f"/api/v1/companies/{cid}/bank/pdf", dnb_pdf, name="dnb-mars.pdf")
    assert imp.status_code == 201, imp.text
    stmt = imp.json()["statements"][0]
    assert (stmt["camt_version"], stmt["has_verified_balance"], stmt["lines_new"]) == (
        "pdf-v1",
        True,
        2,
    )
    dl = client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter/{stmt['id']}/fil")
    assert dl.status_code == 200 and dl.headers["content-type"].startswith("application/pdf")
    assert dl.content == dnb_pdf

    # Re-uploading identical PDF is idempotent.
    imp2 = _post_pdf(client, f"/api/v1/companies/{cid}/bank/pdf", dnb_pdf, name="dnb-mars.pdf")
    assert imp2.status_code == 201 and imp2.json()["already_imported"] is True

    # Reviewed transactions_json override skips overlap and recomputes verified balance.
    overlap_pdf = _make_pdf(["Folio AS", "Kontoutskrift mars 2026 del 2"])
    override = [
        {
            "booking_date": "2026-03-14",
            "direction": "ut",
            "amount": "1250.00",
            "remittance": "Overlapp",
        },
        {
            "booking_date": "2026-03-22",
            "direction": "ut",
            "amount": "350.00",
            "remittance": "Ny post",
        },
    ]
    imp_ov = _post_pdf(
        client,
        f"/api/v1/companies/{cid}/bank/pdf",
        overlap_pdf,
        name="overlapp.pdf",
        data={
            "bank_account_id": str(ba_id),
            "transactions_json": json.dumps(override),
            "opening_balance": "22500.00",
            "closing_balance": "20900.00",
        },
    )
    assert imp_ov.status_code == 201, imp_ov.text
    ov = imp_ov.json()["statements"][0]
    assert (ov["has_verified_balance"], ov["lines_new"], ov["lines_known"]) == (True, 1, 1)
    assert len(client.get(f"/api/v1/companies/{cid}/bank/linjer").json()) == 3


def test_pdf_api_ki_fallback_respects_company_ki_enabled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _company(client)["id"]
    unstructured = _make_pdf(
        [
            "Sær Bank AS",
            "Kontonummer 1506.20.33158",
            "Betaling til Leverandør AS på fem hundre kroner den tiende mars.",
        ]
    )
    ai_calls = 0

    async def _fake_complete(
        _db: Any, _cid: int, *, system: str, prompt: str, max_tokens: int = 2400
    ) -> str:
        nonlocal ai_calls
        del system, prompt, max_tokens
        ai_calls += 1
        return json.dumps(
            {
                "bank": "Sær Bank AS",
                "account_number": ACCOUNT,
                "currency": "NOK",
                "opening_balance": None,
                "closing_balance": None,
                "transactions": [
                    {
                        "booking_date": "2026-03-10",
                        "direction": "ut",
                        "amount": "500.00",
                        "remittance": "Leverandør AS",
                    }
                ],
            }
        )

    monkeypatch.setattr(ext, "complete_structured_extraction", _fake_complete)
    r_on = _post_pdf(
        client, f"/api/v1/companies/{cid}/bank/pdf/forhandsvis", unstructured, name="saer.pdf"
    )
    assert r_on.status_code == 200, r_on.text
    assert ai_calls == 1 and r_on.json()["extraction_method"] == "ai_assisted"
    assert r_on.json()["has_verified_balance"] is False

    # Turn off company.ki_enabled -> KI must NOT be invoked, returns 422.
    assert (
        write(client, "PATCH", f"/api/v1/companies/{cid}", json={"ki_enabled": False}).status_code
        == 200
    )
    r_off = _post_pdf(
        client, f"/api/v1/companies/{cid}/bank/pdf/forhandsvis", unstructured, name="saer.pdf"
    )
    assert r_off.status_code == 422 and r_off.json()["code"] == "invalid_bank_statement"
    assert ai_calls == 1


def test_pdf_api_company_isolation_permissions_and_agent_keys(client: TestClient) -> None:
    session = register(client)
    c1 = _company(client, orgnr="910000004", session=session)
    c2 = _company(client, orgnr="910000012", session=session)
    sample_pdf = _make_pdf(
        [
            "Folio AS",
            "Inngående saldo: 2 000,00",
            "Dato  Tekst  Beløp",
            "10.03.2026  Testkostnad  -200,00",
            "Utgående saldo: 1 800,00",
        ]
    )
    c1_prev = f"/api/v1/companies/{c1['id']}/bank/pdf/forhandsvis"
    c1_imp = f"/api/v1/companies/{c1['id']}/bank/pdf"

    # Sibling company's bank_account_id is refused.
    cross = _post_pdf(
        client, c1_imp, sample_pdf, data={"bank_account_id": str(c2["bank_accounts"][0]["id"])}
    )
    assert cross.status_code == 422 and cross.json()["code"] == "unknown_statement_account"

    # Cross-source overlap against camt.053 on c1.
    camt_r = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH_CAMT, "application/xml")},
    )
    assert camt_r.status_code == 201
    ex = client.get(f"/api/v1/companies/{c1['id']}/bank/linjer").json()[0]
    sign = "+" if ex["direction"] == "inn" else "-"
    amt_no = ex["amount"].replace(".", ",")
    camt_ov = _make_pdf(
        [
            "Nordea",
            "Dato  Tekst  Beløp",
            f"{ex['booking_date']}  Overlapp  {sign}{amt_no}",
            "2026-03-29  Kun i PDF  -125,00",
        ]
    )
    prev = _post_pdf(
        client,
        c1_prev,
        camt_ov,
        name="overlap.pdf",
        data={"bank_account_id": str(c1["bank_accounts"][0]["id"])},
    )
    assert prev.status_code == 200 and prev.json()["overlap_skipped_rows"] == 1
    assert prev.json()["new_rows"] == 1

    # Viewer gets 403.
    join_company(client, c1["id"], email="leser-pdf@example.no", role="viewer")
    assert _post_pdf(client, c1_prev, sample_pdf).status_code == 403

    # Owner agent key with ask-first write+post: preview succeeds (200), write-only
    # import is refused (403 missing_scope), post-capable import holds (202), c2 -> 404.
    login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200
    hdr_write_only = agent_header(client, c1["id"], scopes=["read"], approval_scopes=["write"])
    assert _post_pdf(client, c1_prev, sample_pdf, headers=hdr_write_only).status_code == 200
    k_denied = _post_pdf(
        client,
        c1_imp,
        sample_pdf,
        data={"bank_account_id": str(c1["bank_accounts"][0]["id"])},
        headers={**hdr_write_only, "Myntos-Note": "Importerer%20PDF-kontoutskrift"},
    )
    assert k_denied.status_code == 403 and k_denied.json()["code"] == "missing_scope"

    hdr = agent_header(client, c1["id"], scopes=["read"], approval_scopes=["write", "post"])
    assert _post_pdf(client, c1_prev, sample_pdf, headers=hdr).status_code == 200
    k_imp = _post_pdf(
        client,
        c1_imp,
        sample_pdf,
        data={"bank_account_id": str(c1["bank_accounts"][0]["id"])},
        headers={**hdr, "Myntos-Note": "Importerer%20PDF-kontoutskrift"},
    )
    assert k_imp.status_code == 202 and k_imp.json()["code"] == "approval_pending"
    c2_prev = f"/api/v1/companies/{c2['id']}/bank/pdf/forhandsvis"
    assert _post_pdf(client, c2_prev, sample_pdf, headers=hdr).status_code == 404
