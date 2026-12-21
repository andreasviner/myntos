"""Tests for SAF-T per-year streaming, ORM expunge, line caps, and zero-PII error logging."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.error_messages_en import localize_text
from myntos.domain.ledger.errors import ClosedFinancialYearError
from myntos.domain.ledger.models import (
    TaxCode,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.server_errors.recorder import RECORDER
from myntos.saft import move, reader
from myntos.saft.jobs import ledger_worker
from myntos.saft.move import runner as move_runner
from myntos.saft.reader import parser as saft_parser
from myntos.saft.voucher_import import poster as voucher_poster
from tests.conftest import register, write
from tests.test_arsoppgjor_api import LAST_YEAR, _books
from tests.test_saft_import import ORGNR, saft_file


def _zip(*members: tuple[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members:
            archive.writestr(name, content)
    return buf.getvalue()


def _get(
    client: TestClient, company_id: int, import_id: int, *, lang: str | None = None
) -> dict[str, Any]:
    headers = {"Accept-Language": lang} if lang else {}
    resp = client.get(
        f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return cast("dict[str, Any]", resp.json())


def _year_xml(
    year: int,
    *,
    orgnr: str = ORGNR,
    opening_cash: str = "1000.00",
    account_id: str = "3000",
    account_name: str = "Salgsinntekt",
    tax_code: str | None = None,
    tax_pct: str = "25",
    unbalanced: bool = False,
) -> bytes:
    net_amt = Decimal("500.00")
    tax_amt = (
        (net_amt * Decimal(tax_pct) / Decimal("100")).quantize(Decimal("0.01"))
        if tax_code is not None
        else Decimal("0.00")
    )
    debit_amt = net_amt + tax_amt
    credit_amt = Decimal("400.00") if unbalanced else net_amt
    total_credit = credit_amt + tax_amt

    tax_xml = ""
    tax_table = ""
    vat_line = ""
    if tax_code is not None:
        tax_table = (
            f"<TaxTable><TaxTableEntry><TaxType>MVA</TaxType><Description>MVA</Description>"
            f"<TaxCodeDetails><TaxCode>{tax_code}</TaxCode>"
            f"<StandardTaxCode>{tax_code}</StandardTaxCode>"
            f"<TaxPercentage>{tax_pct}</TaxPercentage></TaxCodeDetails>"
            f"</TaxTableEntry></TaxTable>"
        )
        tax_xml = (
            f"<TaxInformation><TaxType>MVA</TaxType><TaxCode>{tax_code}</TaxCode>"
            f"<TaxPercentage>{tax_pct}</TaxPercentage><TaxBase>{net_amt:.2f}</TaxBase>"
            f"<CreditTaxAmount><Amount>{tax_amt:.2f}</Amount></CreditTaxAmount>"
            f"</TaxInformation>"
        )
        vat_line = (
            f"<Line><RecordID>3</RecordID><AccountID>2700</AccountID>"
            f"<ValueDate>{year}-03-10</ValueDate><Description>Utgående mva</Description>"
            f"<CreditAmount><Amount>{tax_amt:.2f}</Amount></CreditAmount></Line>"
        )
    v = (
        f"<Transaction><TransactionID>1</TransactionID><Period>3</Period>"
        f"<PeriodYear>{year}</PeriodYear><TransactionDate>{year}-03-10</TransactionDate>"
        f"<Description>Salg {year}</Description><GLPostingDate>{year}-03-10</GLPostingDate>"
        f"<Line><RecordID>1</RecordID><AccountID>1920</AccountID>"
        f"<ValueDate>{year}-03-10</ValueDate><Description>Bank</Description>"
        f"<DebitAmount><Amount>{debit_amt:.2f}</Amount></DebitAmount></Line>"
        f"<Line><RecordID>2</RecordID><AccountID>{account_id}</AccountID>"
        f"<ValueDate>{year}-03-10</ValueDate><Description>Salg</Description>"
        f"<CreditAmount><Amount>{credit_amt:.2f}</Amount></CreditAmount>{tax_xml}</Line>"
        f"{vat_line}</Transaction>"
    )
    entries = (
        f"<GeneralLedgerEntries><NumberOfEntries>1</NumberOfEntries>"
        f"<TotalDebit>{debit_amt:.2f}</TotalDebit><TotalCredit>{total_credit:.2f}</TotalCredit>"
        f"<Journal><JournalID>GL</JournalID><Description>Hovedbok</Description><Type>GL</Type>"
        f"{v}</Journal></GeneralLedgerEntries>"
    )
    accounts: list[tuple[str, str, str | None, str | None, str, str]] = [
        (
            "1920",
            "Bankinnskudd",
            "balanseverdiForOmloepsmiddel",
            "1920",
            opening_cash,
            opening_cash,
        ),
        (
            "2050",
            "Annen egenkapital",
            "egenkapital",
            "2050",
            f"-{opening_cash}",
            f"-{opening_cash}",
        ),
        (account_id, account_name, "salgsinntekt", "3000", "0.00", f"-{credit_amt:.2f}"),
    ]
    if tax_code is not None:
        accounts.append(
            (
                "2700",
                "Utgående merverdiavgift",
                "kortsiktigGjeld",
                "2740",
                "0.00",
                f"-{tax_amt:.2f}",
            )
        )
    raw = saft_file(
        year=year,
        accounts=accounts,
        customers=[],
        suppliers=[],
        after_master=entries,
        orgnr=orgnr,
    )
    if tax_table:
        raw = raw.replace(b"</MasterFiles>", f"{tax_table}</MasterFiles>".encode())
    return raw


def test_saft_streams_one_year_at_a_time_and_expunges_voucher_orm_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stored SAF-T XMLs inspect headers upfront, stream 1 year at a time, and expunge ORM rows."""
    company = _books(client)
    years = [LAST_YEAR - 2, LAST_YEAR - 1, LAST_YEAR]

    events: list[str] = []
    loaded_order: list[int] = []
    identity_tx_counts_after_post: list[int] = []

    orig_inspect = ledger_worker._inspect_stored
    orig_read_xml = ledger_worker._read_stored_xml
    orig_post = voucher_poster.post

    def spy_inspect(*args: Any, **kwargs: Any) -> Any:
        result = orig_inspect(*args, **kwargs)
        assert isinstance(result, reader.SaftBalances)
        events.append(f"head:{result.start.year}")
        return result

    def spy_read_xml(*args: Any, **kwargs: Any) -> reader.SaftEntries:
        entries = orig_read_xml(*args, **kwargs)
        loaded_order.append(entries.balances.start.year)
        events.append(f"entries:{entries.balances.start.year}")
        return entries

    async def spy_post(db: Any, *args: Any, **kwargs: Any) -> Any:
        result = await orig_post(db, *args, **kwargs)
        tx_in_map = sum(
            1
            for obj in db.identity_map.values()
            if isinstance(obj, (Transaction, TransactionLine, TransactionLineAnalysis))
        )
        identity_tx_counts_after_post.append(tx_in_map)
        return result

    monkeypatch.setattr(ledger_worker, "_inspect_stored", spy_inspect)
    monkeypatch.setattr(ledger_worker, "_read_stored_xml", spy_read_xml)
    monkeypatch.setattr(move_runner, "post", spy_post)

    # Also verify custom account 3055 added in year 1 is reused in years 2 & 3 cleanly.
    export = _zip(
        *[
            (f"saft-{yr}.xml", _year_xml(yr, account_id="3055", account_name="Tjenestesalg"))
            for yr in years
        ]
    )
    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", ("tre-aar.zip", export, "application/zip"))],
    )
    assert resp.status_code == 202, resp.text
    job = _get(client, company["id"], resp.json()["id"])
    assert job["status"] == "ready", job
    assert [row["year"] for row in job["review"]["years"]] == years
    assert [a["number"] for a in job["review"]["accounts_to_add"]] == ["3055"]
    assert RECORDER.take() == []

    # All 3 headers were inspected BEFORE any full entries XML was loaded.
    first_entries_idx = next(i for i, e in enumerate(events) if e.startswith("entries:"))
    assert events[:first_entries_idx] == [f"head:{yr}" for yr in years]
    # Entries were loaded chronologically one year at a time.
    assert loaded_order == years
    # Flushed voucher ORM rows were expunged after each year's post so session
    # identity-map size stayed flat (or shrank once weakref GC cleared the IB
    # voucher) across all 3 years rather than growing with each imported year.
    assert len(identity_tx_counts_after_post) == 3
    assert all(count <= 5 for count in identity_tx_counts_after_post), identity_tx_counts_after_post
    assert identity_tx_counts_after_post[-1] <= identity_tx_counts_after_post[0]

    # Posting commits all 3 years cleanly with the new account.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing/{job['id']}/foring",
    )
    assert posted.status_code == 202, posted.text
    done = _get(client, company["id"], job["id"])
    assert done["status"] == "posted", done
    assert len(done["result"]["years"]) == 3


def test_streamed_pre_2022_years_extend_only_proven_vat_rates(client: TestClient) -> None:
    """Pre-2022 VAT rates observed consistently during streaming carry back; varied rates do not."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Streaming Historikk AS",
            "first_financial_year": 2022,
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    company = created.json()
    # 2020: code 3 at 25 %, 2021: code 33 at 6 % (pandemic rate).
    # Code 3 is proven at 25 % across 2020-2021 -> valid_from extends to 2020-01-01.
    # Code 33 used at 6 % (not current 12 %) -> valid_from stays at 2022-01-01.
    xml_2020 = _year_xml(2020, tax_code="3", tax_pct="25")
    xml_2021 = _year_xml(2021, tax_code="33", tax_pct="6")
    xml_2022 = _year_xml(2022, tax_code="3", tax_pct="25")

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[
            ("files", ("2020.xml", xml_2020, "application/xml")),
            ("files", ("2021.xml", xml_2021, "application/xml")),
            ("files", ("2022.xml", xml_2022, "application/xml")),
        ],
    )
    assert resp.status_code == 202, resp.text
    job = _get(client, company["id"], resp.json()["id"])
    assert job["status"] == "ready", job

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing/{job['id']}/foring",
    )
    assert posted.status_code == 202, posted.text
    done = _get(client, company["id"], job["id"])
    assert done["status"] == "posted", done

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def read_valid_from() -> dict[str, date]:
        async with sessions() as db:
            codes = list(
                await db.scalars(
                    select(TaxCode)
                    .where(TaxCode.company_id == company["id"], TaxCode.code.in_(("3", "33")))
                    .options(selectinload(TaxCode.rates))
                )
            )
            return {c.code: min(r.valid_from for r in c.rates) for c in codes}

    portal = client.portal
    assert portal is not None
    rates_start = portal.call(read_valid_from)
    assert rates_start["3"] == date(2020, 1, 1)
    assert rates_start["33"] == date(2022, 1, 1)


def test_cumulative_line_budget_refuses_and_logs_zero_pii_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exceeding ``MAX_TOTAL_LINES`` across years fails with NB+EN error and logs zero-PII ERROR."""
    company = _books(client)
    monkeypatch.setattr(move, "MAX_TOTAL_LINES", 3)

    RECORDER.take()
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[
            ("files", (f"{LAST_YEAR - 1}.xml", _year_xml(LAST_YEAR - 1), "application/xml")),
            ("files", (f"{LAST_YEAR}.xml", _year_xml(LAST_YEAR), "application/xml")),
        ],
    )
    assert resp.status_code == 202, resp.text
    job_nb = _get(client, company["id"], resp.json()["id"])
    assert job_nb["status"] == "failed", job_nb
    assert "mer enn 3 bilagslinjer" in job_nb["error"]
    assert "Flere valg" in job_nb["error"]

    job_en = _get(client, company["id"], resp.json()["id"], lang="en")
    assert "more than 3 voucher lines in total" in job_en["error"]
    assert 'under "More options"' in job_en["error"]

    recorded = RECORDER.take()
    assert any(
        item.template == "SAF-T import rejected: cumulative voucher lines exceeded MAX_TOTAL_LINES "
        "(lines=%d, limit=%d, years=%d)"
        for item in recorded
    )


def test_limit_vendor_blocker_and_post_errors_log_while_routine_mistakes_stay_quiet(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Operational limits, vendor blockers, and post failures reach RECORDER; user errors do not."""
    company = _books(client)

    # 1. Routine user mistakes must NOT spam RECORDER.
    RECORDER.take()
    # Wrong company SAF-T
    wrong_co = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", ("feil-firma.xml", _year_xml(LAST_YEAR, orgnr="987654325"), "text/xml"))],
    )
    assert wrong_co.status_code == 202
    assert _get(client, company["id"], wrong_co.json()["id"])["status"] == "failed"
    # PDF in SAF-T box
    pdf_err = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", ("bilag.pdf", b"%PDF-1.7\n%%EOF\n", "application/pdf"))],
    )
    assert pdf_err.status_code == 422
    # fra_aar after all files
    fra_err = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", ("2024.xml", _year_xml(LAST_YEAR - 1), "application/xml"))],
        data={"fra_aar": str(LAST_YEAR)},
    )
    assert fra_err.status_code == 422
    # Year gap (SaftWrongYearError)
    gap_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[
            ("files", (f"{LAST_YEAR - 2}.xml", _year_xml(LAST_YEAR - 2), "application/xml")),
            ("files", (f"{LAST_YEAR}.xml", _year_xml(LAST_YEAR), "application/xml")),
        ],
    )
    assert gap_resp.status_code == 202
    assert _get(client, company["id"], gap_resp.json()["id"])["status"] == "failed"
    assert RECORDER.take() == []

    # 2. Vendor-format blocking finding (unbalanced voucher) reaches RECORDER with static template.
    RECORDER.take()
    unbal = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[
            (
                "files",
                (f"{LAST_YEAR}.xml", _year_xml(LAST_YEAR, unbalanced=True), "application/xml"),
            )
        ],
    )
    assert unbal.status_code == 202
    unbal_job = _get(client, company["id"], unbal.json()["id"])
    assert unbal_job["status"] == "ready"
    assert unbal_job["review"]["postable"] is False
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].template == (
        "SAF-T review blocked by vendor format finding (codes=%s, count=%d)"
    )

    # 3. Single-file MAX_LINES refusal logs zero-PII ERROR.
    monkeypatch.setattr(saft_parser, "MAX_LINES", 1)
    RECORDER.take()
    too_many_lines = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", (f"{LAST_YEAR}.xml", _year_xml(LAST_YEAR), "application/xml"))],
    )
    assert too_many_lines.status_code == 202
    assert _get(client, company["id"], too_many_lines.json()["id"])["status"] == "failed"
    recorded = RECORDER.take()
    assert any(
        item.template == "SAF-T import rejected: single file exceeded MAX_LINES (limit=%d)"
        for item in recorded
    )
    monkeypatch.undo()

    # 4. Background _post_books stopping on a domain error reaches RECORDER.
    good = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", (f"{LAST_YEAR}.xml", _year_xml(LAST_YEAR), "application/xml"))],
    )
    assert good.status_code == 202
    good_job = _get(client, company["id"], good.json()["id"])
    assert good_job["status"] == "ready"

    async def fail_post(*_args: Any, **_kwargs: Any) -> Any:
        raise ClosedFinancialYearError(f"regnskapsåret {LAST_YEAR} er avsluttet")

    monkeypatch.setattr(move, "apply", fail_post)
    RECORDER.take()
    post_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing/{good_job['id']}/foring",
    )
    assert post_resp.status_code == 202
    after = _get(client, company["id"], good_job["id"])
    assert after["status"] == "ready"
    assert after["error_code"] == "closed_financial_year"
    recorded = RECORDER.take()
    assert any(
        item.template == "SAF-T background post stopped on domain error (code=%s, exc=%s)"
        for item in recorded
    )


def test_saft_progress_step_translations_en() -> None:
    """Every SAF-T import progress step string localizes cleanly into English."""
    assert localize_text("Venter på å lese filene", language="en") == "Waiting to read the files"
    assert (
        localize_text("Leser «2025.xml» (1 av 3)", language="en") == "Reading '2025.xml' (1 of 3)"
    )
    assert (
        localize_text("Går gjennom det som blir ført", language="en")
        == "Reviewing entries to be posted"
    )
    assert localize_text("Går gjennom 2025 (2 av 12)", language="en") == "Reviewing 2025 (2 of 12)"
    assert localize_text("Venter på å føre", language="en") == "Waiting to post"
    assert localize_text("Fører regnskapet", language="en") == "Posting the accounts"
    assert localize_text("Fører 2025 (2 av 12)", language="en") == "Posting 2025 (2 of 12)"
    assert (
        localize_text("Tar vare på dokumentene i «fiken.zip» (4 av 10)", language="en")
        == "Saving documents in 'fiken.zip' (4 of 10)"
    )


def test_utf16_saft_xml_imports_cleanly_without_non_saft_misroute(client: TestClient) -> None:
    """UTF-16 LE/BE SAF-T XMLs accepted by intake must stream as XML, not non-SAF-T."""
    company = _books(client)
    raw_xml = (
        _year_xml(LAST_YEAR)
        .decode("utf-8")
        .replace('encoding="UTF-8"', 'encoding="UTF-16"')
        .replace('encoding="utf-8"', 'encoding="UTF-16"')
    )
    for enc, fname in (("utf-16-le", "saft-utf16le.xml"), ("utf-16-be", "saft-utf16be.xml")):
        bom = b"\xff\xfe" if enc == "utf-16-le" else b"\xfe\xff"
        payload = bom + raw_xml.encode(enc)
        RECORDER.take()
        up = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/saft/innlesing",
            files=[("files", (fname, payload, "application/xml"))],
        )
        assert up.status_code == 202, up.text
        job = _get(client, company["id"], up.json()["id"])
        assert job["status"] == "ready", job
        assert job["review"]["years"][0]["year"] == LAST_YEAR
        assert RECORDER.take() == []


def test_non_saft_parse_failure_logs_zero_pii_diagnostics_and_localizes_in_english(
    client: TestClient,
) -> None:
    """A failing non-SAF-T parse logs static kind/reason only and renders cleanly in English."""
    company = _books(client)
    # Explicit format=journal_csv bypasses intake sniffing and fails in parse_tabular_journal
    # because the rows have no valid 4-digit NS 4102 account numbers.
    bad_csv = b"Dato;Konto;Belop\n2025-01-15;Driftskonto;500,00\n"
    secret_filename = "HemmeligFirma-hovedbok.csv"
    RECORDER.take()
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/saft/innlesing",
        files=[("files", (secret_filename, bad_csv, "text/csv"))],
        data={"format": "journal_csv"},
    )
    assert up.status_code == 202, up.text
    import_id = up.json()["id"]

    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].template == (
        "SAF-T non-SAF-T ledger parse failed (format_hint=%s, payload_kind=%s, reason=%s)"
    )
    assert secret_filename not in str(recorded[0])

    # Polling in English must localize the wrapped filename error with zero i18n audit errors.
    job_en = _get(client, company["id"], import_id, lang="en")
    assert job_en["status"] == "failed"
    assert job_en["error"] == (
        f"'{secret_filename}': No valid voucher lines were found in the file."
    )
    assert RECORDER.take() == []


def test_non_gl_csv_empty_xlsx_sheet_section_hovedbok_and_tripletex_subledger(
    client: TestClient,
) -> None:
    """Detection, intake, and tabular parsing stay aligned for edge-case non-SAF-T files."""
    from tests.test_xlsx_reader import make_xlsx

    company = _books(client)
    cid = company["id"]

    # 1. Non-GL CSV with Dato/Konto/Belop (non-4-digit Konto) is NOT routed to ledger_import.
    bank_like_csv = b"Dato;Konto;Belop\n2025-01-15;Driftskonto;1250,00\n"
    RECORDER.take()
    det = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[("files", ("bankoversikt.csv", bank_like_csv, "text/csv"))],
    )
    assert det.status_code == 200, det.text
    assert det.json()["files"][0]["target_route"] != "ledger_import"
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("bankoversikt.csv", bank_like_csv, "text/csv"))],
    )
    assert refused.status_code == 422
    assert RECORDER.take() == []

    # 2. Multi-sheet XLSX with an empty "Bilag" tab before a populated "Hovedbok" tab works.
    multi_xlsx = make_xlsx(
        [
            ("Bilag", [["Dato", "Konto", "Beløp"]]),
            (
                "Hovedbok",
                [
                    ["Bilag", "Dato", "Konto", "Tekst", "Debet", "Kredit"],
                    ["1", f"15.02.{LAST_YEAR} 00:00:00", "1920\u00a0Bank", "Salg", 1000, 0],
                    ["1", f"15.02.{LAST_YEAR} 00:00:00", "3000\u00a0Salg", "Salg", 0, 1000],
                ],
            ),
        ]
    )
    RECORDER.take()
    up_xlsx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[
            (
                "files",
                (
                    "regnskap.xlsx",
                    multi_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            )
        ],
    )
    assert up_xlsx.status_code == 202, up_xlsx.text
    job_xlsx = _get(client, cid, up_xlsx.json()["id"])
    assert job_xlsx["status"] == "ready", job_xlsx
    assert job_xlsx["review"]["vouchers"] == 1
    assert RECORDER.take() == []

    # 3. Section-grouped Hovedbok CSV (account on group header row, blank on detail rows) parses.
    grouped_csv = (
        "Konto;Dato;Bilagsnr;Tekst;Debet;Kredit\n"
        "1920 Bankinnskudd;;;;;\n"
        f";10.03.{LAST_YEAR} 09:30;1;Salg;500,00;\n"
        ";;;Sum 1920;500,00;0,00\n"
        "3000 Salgsinntekt;;;;;\n"
        f";10.03.{LAST_YEAR} 09:30;1;Salg;;500,00\n"
        ";;;Sum 3000;0,00;500,00\n"
    ).encode()
    RECORDER.take()
    up_grp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("hovedbok-gruppert.csv", grouped_csv, "text/csv"))],
    )
    assert up_grp.status_code == 202, up_grp.text
    job_grp = _get(client, cid, up_grp.json()["id"])
    assert job_grp["status"] == "ready", job_grp
    assert job_grp["review"]["vouchers"] == 1
    assert RECORDER.take() == []

    # 4. Standalone Tripletex subledger CSVs (and subledger-only ZIPs) are not misrouted.
    subledger_csv = (
        "Bilagsnummer;Bilagsår;Bilagsbeskrivelse;Dato;Kontonummer;Kontonavn;Beløp\n"
        f"10;{LAST_YEAR};Faktura;{LAST_YEAR}-02-10;1500;Kundefordringer;1000,00\n"
    ).encode("cp1252")
    subledger_zip = _zip(
        (f"Leverandørspesifikasjon (reskontro) - (Februar {LAST_YEAR}).csv", subledger_csv)
    )
    RECORDER.take()
    det_sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[
            (
                "files",
                (f"Kundespesifikasjon - (Februar {LAST_YEAR}).csv", subledger_csv, "text/csv"),
            ),
            ("files", ("subledger-only.zip", subledger_zip, "application/zip")),
        ],
    )
    assert det_sub.status_code == 200, det_sub.text
    assert all(item["target_route"] != "ledger_import" for item in det_sub.json()["files"])
    refused_sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("subledger-only.zip", subledger_zip, "application/zip"))],
    )
    assert refused_sub.status_code == 422
    assert RECORDER.take() == []


def _saft_with_tax_table(
    year: int,
    *,
    tax_table_entries: list[tuple[str, str, str]],
    line_tax_code: str,
    line_tax_pct: str,
    line_tax_amt: str,
) -> bytes:
    """Build a minimal balanced SAF-T XML with explicit TaxTable entries."""
    net = Decimal("500.00")
    vat = Decimal(line_tax_amt)
    gross = net + vat
    tax_details = "".join(
        f"<TaxCodeDetails><TaxCode>{code}</TaxCode>"
        f"<StandardTaxCode>{std}</StandardTaxCode>"
        f"<TaxPercentage>{pct}</TaxPercentage></TaxCodeDetails>"
        for code, std, pct in tax_table_entries
    )
    tax_table = (
        f"<TaxTable><TaxTableEntry><TaxType>MVA</TaxType><Description>MVA</Description>"
        f"{tax_details}</TaxTableEntry></TaxTable>"
    )
    tax_xml = (
        f"<TaxInformation><TaxType>MVA</TaxType><TaxCode>{line_tax_code}</TaxCode>"
        f"<TaxPercentage>{line_tax_pct}</TaxPercentage><TaxBase>{net:.2f}</TaxBase>"
        f"<CreditTaxAmount><Amount>{vat:.2f}</Amount></CreditTaxAmount>"
        f"</TaxInformation>"
    )
    vat_line = (
        f"<Line><RecordID>3</RecordID><AccountID>2700</AccountID>"
        f"<ValueDate>{year}-03-10</ValueDate><Description>Utgående mva</Description>"
        f"<CreditAmount><Amount>{vat:.2f}</Amount></CreditAmount></Line>"
        if vat != Decimal("0.00")
        else ""
    )
    entries = (
        f"<GeneralLedgerEntries><NumberOfEntries>1</NumberOfEntries>"
        f"<TotalDebit>{gross:.2f}</TotalDebit><TotalCredit>{gross:.2f}</TotalCredit>"
        f"<Journal><JournalID>GL</JournalID><Description>Hovedbok</Description><Type>GL</Type>"
        f"<Transaction><TransactionID>1</TransactionID><Period>3</Period>"
        f"<PeriodYear>{year}</PeriodYear><TransactionDate>{year}-03-10</TransactionDate>"
        f"<Description>Salg</Description><GLPostingDate>{year}-03-10</GLPostingDate>"
        f"<Line><RecordID>1</RecordID><AccountID>1920</AccountID>"
        f"<ValueDate>{year}-03-10</ValueDate><Description>Bank</Description>"
        f"<DebitAmount><Amount>{gross:.2f}</Amount></DebitAmount></Line>"
        f"<Line><RecordID>2</RecordID><AccountID>3000</AccountID>"
        f"<ValueDate>{year}-03-10</ValueDate><Description>Salg</Description>"
        f"<CreditAmount><Amount>{net:.2f}</Amount></CreditAmount>{tax_xml}</Line>"
        f"{vat_line}</Transaction></Journal></GeneralLedgerEntries>"
    )
    accounts: list[tuple[str, str, str | None, str | None, str, str]] = [
        ("1920", "Bankinnskudd", "balanseverdiForOmloepsmiddel", "1920", "0.00", f"{gross:.2f}"),
        ("3000", "Salgsinntekt", "salgsinntekt", "3000", "0.00", f"-{net:.2f}"),
    ]
    if vat != Decimal("0.00"):
        accounts.append(
            ("2700", "Utgående merverdiavgift", "kortsiktigGjeld", "2740", "0.00", f"-{vat:.2f}")
        )
    raw = saft_file(
        year=year,
        accounts=accounts,
        customers=[],
        suppliers=[],
        after_master=entries,
        orgnr=ORGNR,
    )
    return raw.replace(b"</MasterFiles>", f"{tax_table}</MasterFiles>".encode())


def test_saft_standard_tax_code_na_and_case_insensitive_tax_table(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Official XSD ``StandardTaxCode=NA`` does not shadow standard codes or block 0 % codes,
    while unknown non-zero VAT codes and ``-K`` compensation codes still block with diagnostics."""
    company = _books(client)
    cid = company["id"]

    # 1. StandardTaxCode=NA on TaxCode=0, TaxCode=3, and custom 0% TaxCode=99 all succeed.
    cases = [
        ("na-on-zero.xml", [("0", "NA", "0")], "0", "0", "0.00"),
        ("na-on-three.xml", [("3", "NA", "25")], "3", "25", "125.00"),
        ("na-on-custom-zero.xml", [("99", "NA", "0")], "99", "0", "0.00"),
        # Real StandardTaxCode=3 must not be overwritten by a later NA entry for the same code,
        # and TaxTable lookup matches case-insensitively (mva3 vs MVA3).
        ("real-before-na.xml", [("mva3", "3", "25"), ("mva3", "NA", "25")], "MVA3", "25", "125.00"),
    ]
    for fname, table, code, pct, vat_amt in cases:
        payload = _saft_with_tax_table(
            LAST_YEAR,
            tax_table_entries=table,
            line_tax_code=code,
            line_tax_pct=pct,
            line_tax_amt=vat_amt,
        )
        RECORDER.take()
        up = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/saft/innlesing",
            files=[("files", (fname, payload, "application/xml"))],
        )
        assert up.status_code == 202, up.text
        job = _get(client, cid, up.json()["id"], lang="en")
        assert job["status"] == "ready", (fname, job)
        assert job["review"]["postable"] is True, (fname, job["review"]["findings"])
        assert RECORDER.take() == [], f"unexpected ERROR/i18n leak on {fname}"

    # 2. Unknown code with NON-ZERO VAT (StandardTaxCode=NA + 25 %) MUST still block!
    bad_nonzero = _saft_with_tax_table(
        LAST_YEAR,
        tax_table_entries=[("99", "NA", "25")],
        line_tax_code="99",
        line_tax_pct="25",
        line_tax_amt="125.00",
    )
    RECORDER.take()
    with caplog.at_level("WARNING", logger="myntos.saft.jobs"):
        up_bad = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/saft/innlesing",
            files=[("files", ("bad-vat.xml", bad_nonzero, "application/xml"))],
        )
    assert up_bad.status_code == 202
    bad_job = _get(client, cid, up_bad.json()["id"], lang="en")
    assert bad_job["review"]["postable"] is False
    assert any(f["code"] == "mva_kode_ukjent" for f in bad_job["review"]["findings"])
    recorded = RECORDER.take()
    assert len(recorded) == 1
    assert recorded[0].template == (
        "SAF-T review blocked by vendor format finding (codes=%s, count=%d)"
    )
    assert any(
        "SAF-T vendor blocker diagnostics" in rec.getMessage()
        and "source_kind=saft_xml" in rec.getMessage()
        and "vat_shapes=numeric_1_2" in rec.getMessage()
        for rec in caplog.records
    )

    # 3. Compensation code (-K) MUST still block even when 0 % / 0.00 kr!
    comp_xml = _saft_with_tax_table(
        LAST_YEAR,
        tax_table_entries=[("1-K", "NA", "0")],
        line_tax_code="1-K",
        line_tax_pct="0",
        line_tax_amt="0.00",
    )
    caplog.clear()
    RECORDER.take()
    with caplog.at_level("WARNING", logger="myntos.saft.jobs"):
        up_comp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/saft/innlesing",
            files=[("files", ("comp-k.xml", comp_xml, "application/xml"))],
        )
    assert up_comp.status_code == 202
    comp_job = _get(client, cid, up_comp.json()["id"])
    assert comp_job["review"]["postable"] is False
    assert any(f["code"] == "mva_kode_ukjent" for f in comp_job["review"]["findings"])
    assert any("vat_shapes=comp_k" in rec.getMessage() for rec in caplog.records)
    RECORDER.take()


def test_tabular_vat_code_descriptions_percentages_and_mva_amount_column(
    client: TestClient,
) -> None:
    """Tabular CSV/Excel VAT labels, percentages, Fiken enums, and numeric MVA amount columns
    normalize cleanly without triggering false ``mva_kode_ukjent`` blockers."""
    from myntos.saft.formats.vat import normalize_vat_code, resolve_tabular_vat_code

    # Unit checks for edge cases: 15 % and 12 % must NEVER collide with codes 15 / 12.
    assert normalize_vat_code("3 - Utgående mva, høy sats (25%)") == "3"
    assert normalize_vat_code("01 (25%)") == "1"
    assert normalize_vat_code("0 - Ingen mva") == "0"
    assert normalize_vat_code("3.0") == "3"
    assert normalize_vat_code("Ingen mva") == "0"
    assert normalize_vat_code("-") == "0"
    assert normalize_vat_code("0%") == "0"
    assert normalize_vat_code("1-K - Kompensasjon") == "1-K"
    assert normalize_vat_code("UTTAK-3 - Uttak 25%") == "UTTAK-3"
    assert resolve_tabular_vat_code("15%", account_number="3000", amount=Decimal("-100")) == "31"
    assert resolve_tabular_vat_code("15 %", account_number="4000", amount=Decimal("100")) == "11"
    assert resolve_tabular_vat_code("12%", account_number="3000", amount=Decimal("-100")) == "33"
    assert resolve_tabular_vat_code("12%", account_number="6800", amount=Decimal("100")) == "13"
    assert resolve_tabular_vat_code("HIGH", account_number="3000", amount=Decimal("-100")) == "3"
    assert resolve_tabular_vat_code("HIGH", account_number="6800", amount=Decimal("100")) == "1"
    assert resolve_tabular_vat_code("EXEMPT", account_number="3000", amount=Decimal("-100")) == "5"
    assert resolve_tabular_vat_code("OUTSIDE", account_number="3000", amount=Decimal("-100")) == "6"
    assert (
        resolve_tabular_vat_code("Utgående mva 25%", account_number="3000", amount=Decimal("-100"))
        == "3"
    )
    assert (
        resolve_tabular_vat_code("Inngående mva 15%", account_number="4000", amount=Decimal("100"))
        == "11"
    )

    company = _books(client)
    cid = company["id"]

    # End-to-end 1: Hovedbok CSV with descriptive/percentage/dash MVA codes.
    desc_csv = (
        "Bilagsnr;Dato;Konto;Tekst;Debet;Kredit;MVA-kode\n"
        f"1;{LAST_YEAR}-02-10;1920;Salg;1250,00;;Ingen\n"
        f"1;{LAST_YEAR}-02-10;3000;Salg;;1000,00;3 - Utgående mva, høy sats (25%)\n"
        f"1;{LAST_YEAR}-02-10;2700;Mva;;250,00;-\n"
        f"2;{LAST_YEAR}-02-12;4000;Varekjøp;1000,00;;15%\n"
        f"2;{LAST_YEAR}-02-12;2710;Mva inn;150,00;;0%\n"
        f"2;{LAST_YEAR}-02-12;1920;Betalt;;1150,00;0 - Ingen mva\n"
    ).encode()
    RECORDER.take()
    up_desc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("hovedbok-mva-tekst.csv", desc_csv, "text/csv"))],
    )
    assert up_desc.status_code == 202, up_desc.text
    job_desc = _get(client, cid, up_desc.json()["id"], lang="en")
    assert job_desc["status"] == "ready", job_desc
    assert job_desc["review"]["postable"] is True, job_desc["review"]["findings"]
    assert RECORDER.take() == []

    # End-to-end 2: Hovedbok CSV whose column titled "MVA" holds monetary VAT amounts.
    amt_csv = (
        "Bilagsnr;Dato;Konto;Tekst;Debet;Kredit;MVA\n"
        f"1;{LAST_YEAR}-03-05;1920;Salg;1250,00;;0,00\n"
        f"1;{LAST_YEAR}-03-05;3000;Salg;;1000,00;-250,00\n"
        f"1;{LAST_YEAR}-03-05;2700;Mva;;250,00;0,00\n"
    ).encode()
    RECORDER.take()
    up_amt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/innlesing",
        files=[("files", ("hovedbok-mva-belop.csv", amt_csv, "text/csv"))],
    )
    assert up_amt.status_code == 202, up_amt.text
    job_amt = _get(client, cid, up_amt.json()["id"], lang="en")
    assert job_amt["status"] == "ready", job_amt
    assert job_amt["review"]["postable"] is True, job_amt["review"]["findings"]
    assert RECORDER.take() == []
