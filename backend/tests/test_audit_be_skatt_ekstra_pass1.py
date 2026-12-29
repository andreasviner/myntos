"""Pass 1 audit regression tests for ``be-skatt-ekstra``."""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.ledger.chart import INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT, PAYABLES_ACCOUNT
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Journal, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.skatt_ekstra import avvikling, fiskeri, mva_ekstra, oss_voec
from myntos.domain.skatt_ekstra.errors import (
    InvalidCustomsDeclarationError,
    InvalidFishingSettlementError,
    InvalidLiquidationDataError,
    InvalidMigrationDataError,
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.migrering import bilag_zip, products_csv
from myntos.domain.skatt_ekstra.regneark_import import expenses, sales_invoices
from myntos.domain.skatt_ekstra.toll import altinn as toll_altinn
from myntos.domain.skatt_ekstra.toll import crud as toll_crud
from myntos.domain.skatt_ekstra.toll import csv_zip as toll_csv_zip
from myntos.domain.skatt_ekstra.toll import followup as toll_followup
from myntos.saft.models import ImportedDocument
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    CUST_ORGNR,
    ORGNR,
    SAMPLE_PDF,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db


@pytest.mark.asyncio
async def test_sales_invoices_extreme_amounts_and_tiny_denom_do_not_crash(
    db: AsyncSession,
) -> None:
    """Overflowing qty*price, tiny net/gross denominator, FX rate, or total return row errors."""
    company, _ = await _make_company(db, vat_registered=True)
    csv_data = (
        b"fakturanr;kunde;fakturadato;beskrivelse;antall;enhetspris;netto;belop;rabatt;valuta;"
        b"valutakurs;mva\n"
        # 1) qty * unit_price overflows _MAX_MONEY_AMOUNT & Decimal(28) quantize
        b"BIG-MUL;Kunde AS;2026-02-01;Mul;999999999999;999999999999;;;;NOK;;25%\n"
        # 2) tiny denom = 0.000001 * (1 - 0.999999) divides net_val -> overflows unit_price
        b"TINY-NET;Kunde AS;2026-02-01;Net;0.000001;;1000000;;99.9999%;NOK;;25%\n"
        # 3) tiny denom in gross derivation -> overflows unit_price
        b"TINY-GRS;Kunde AS;2026-02-01;Gross;0.000001;;;1000000;99.9999%;NOK;;25%\n"
        # 4) extreme exchange_rate above _MAX_EXCHANGE_RATE
        b"BIG-FX;Kunde AS;2026-02-01;FX;1;100;;;;EUR;99999999999999;52\n"
        # 5) multi-line invoice whose combined payable exceeds _MAX_MONEY_AMOUNT
        b"BIG-SUM;Kunde AS;2026-02-01;L1;1;900000000000;;;;NOK;;25%\n"
        b"BIG-SUM;Kunde AS;2026-02-01;L2;1;900000000000;;;;NOK;;25%\n"
        # 6) valid invoice in same file still succeeds
        b"OK-1;Kunde AS;2026-02-01;Gyldig;2;500;;;;NOK;;25%\n"
    )

    for is_dry in (True, False):
        res = await sales_invoices.import_sales_invoices_spreadsheet(
            db, None, company=company, raw_bytes=csv_data, mode="utkast", dry_run=is_dry
        )
        assert res.error_count == 5
        assert res.valid_count == 1
        by_ref = {inv.invoice_ref: inv for inv in res.invoices}
        assert "for stort" in by_ref["BIG-MUL"].message
        assert "for stort" in by_ref["TINY-NET"].message
        assert "for stort" in by_ref["TINY-GRS"].message
        assert "valutakurs" in by_ref["BIG-FX"].message
        assert "for stort" in by_ref["BIG-SUM"].message
        assert by_ref["OK-1"].status in {"preview", "draft_created"}


@pytest.mark.asyncio
async def test_expenses_overflow_vat_only_14_and_inactive_account(db: AsyncSession) -> None:
    """Expense import guards derived gross overflow, code 14 vat > gross, and inactive accounts."""
    company, user = await _make_company(db, vat_registered=True)
    acct_6810 = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "6810")
    )
    assert acct_6810 is not None
    acct_6810.is_active = False
    await db.flush()

    csv_data = (
        "dato;leverandor;kategori;beskrivelse;belop;netto;mva;mva_belop;status\n"
        # 1) net + 25% VAT exceeds _MAX_MONEY_AMOUNT -> clean row error (no PostingError 500)
        "2026-02-01;Stor AS;Kontorrekvisita;For stort;;999999999999.99;1;;betalt\n"
        # 2) VAT-only code 14 with vat_input > gross_amount -> rejected
        "2026-02-02;Toll AS;Annen kostnad;Mva over brutto;100.00;;14;200.00;betalt\n"
        # 3) VAT-only code 14 with vat_input == gross_amount -> accepted
        "2026-02-03;Toll AS;Annen kostnad;Ren innførselsmva;250.00;;14;250.00;betalt\n"
        # 4) Inactive account selected by 4-digit account number -> rejected in dry_run & live
        "2026-02-04;Sky AS;6810;Deaktivert konto;500.00;;1;;betalt\n"
        # 5) Inactive account selected via category keyword -> rejected in dry_run & live
        "2026-02-05;Sky AS;Programvare;Deaktivert kategori;500.00;;1;;betalt\n"
    ).encode()

    dry = await expenses.import_expenses_spreadsheet(
        db, company=company, raw_bytes=csv_data, dry_run=True, created_by_user_id=user.id
    )
    assert dry.error_count == 4
    assert dry.valid_count == 1
    assert "for stort" in dry.rows[0].message
    assert "lavere enn totalbeløpet" in dry.rows[1].message
    assert dry.rows[2].status == "preview"
    assert "deaktivert" in dry.rows[3].message
    assert "deaktivert" in dry.rows[4].message

    live = await expenses.import_expenses_spreadsheet(
        db, company=company, raw_bytes=csv_data, dry_run=False, created_by_user_id=user.id
    )
    assert live.error_count == 4
    assert live.booked_paid_count == 1
    assert "deaktivert" in live.rows[3].message


@pytest.mark.asyncio
async def test_products_csv_dry_run_enforces_max_money_amount(db: AsyncSession) -> None:
    """Product CSV dry-run and live import both reject prices above _MAX_MONEY_AMOUNT."""
    company, _ = await _make_company(db, vat_registered=True)
    raw = (
        b"produktnummer;navn;pris;kostpris;mva\n"
        b"P-BIG;For dyr;99999999999999.00;10;25%\n"
        b"P-COST;For dyr kost;100;99999999999999.00;25%\n"
        b"P-OK;Normal;250.00;100.00;25%\n"
    )
    dry = await products_csv.import_products_csv(db, company=company, raw_bytes=raw, dry_run=True)
    live = await products_csv.import_products_csv(db, company=company, raw_bytes=raw, dry_run=False)
    assert dry.error_count == 2
    assert dry.valid_rows == 1
    assert live.error_count == 2
    assert live.created_count == 1


@pytest.mark.asyncio
async def test_bilag_zip_entry_flood_size_cap_and_no_double_delete_on_rollback(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bilag_zip stops central-directory entry floods, raw size caps, and double deletes."""
    # 1) Central-directory flood of junk directory entries rejected in O(1)
    monkeypatch.setattr(bilag_zip, "MAX_ZIP_RAW_ENTRIES", 5)
    flood_buf = io.BytesIO()
    with zipfile.ZipFile(flood_buf, "w") as zf:
        for i in range(10):
            zf.writestr(f"__MACOSX/dir_{i}/", b"")
    with pytest.raises(InvalidMigrationDataError, match="for mange filer"):
        bilag_zip._unpack_bilag_zip(flood_buf.getvalue())

    # 2) Direct domain call enforces MAX_ZIP_TOTAL_BYTES on raw archive length
    monkeypatch.setattr(bilag_zip, "MAX_ZIP_RAW_ENTRIES", 10_000)
    monkeypatch.setattr(bilag_zip, "MAX_ZIP_TOTAL_BYTES", 50)
    with pytest.raises(InvalidMigrationDataError, match="100 MB"):
        bilag_zip._unpack_bilag_zip(b"PK\x03\x04" + b"0" * 60)
    monkeypatch.setattr(bilag_zip, "MAX_ZIP_TOTAL_BYTES", 100 * 1024 * 1024)

    # 3) Phase 3 failure with released_before_io=False must NOT double-delete duplicate_keys
    storage = LocalDocumentStorage(tmp_path / "zip-nodup")
    company, user = await _make_company(db, vat_registered=True)
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("kvittering_a.pdf", SAMPLE_PDF)
        zf.writestr("kvittering_b.pdf", SAMPLE_PDF + b" ")
    raw_zip = zip_buf.getvalue()

    deleted_keys: list[str] = []
    orig_delete = storage.delete

    async def _track_delete(key: str) -> None:
        deleted_keys.append(key)
        await orig_delete(key)

    monkeypatch.setattr(storage, "delete", _track_delete)

    # Force a concurrent duplicate on kvittering_a.pdf between Phase 1 and Phase 3,
    # then fail on Phase 3 db.flush so uploaded_keys are rolled back & cleaned up.
    import hashlib

    from myntos.core.clock import utc_now

    orig_save = storage.save
    injected = False

    async def _save_and_inject_dup(*args: Any, **kwargs: Any) -> str:
        nonlocal injected
        key = await orig_save(*args, **kwargs)
        if not injected:
            injected = True
            db.add(
                ImportedDocument(
                    company_id=company.id,
                    import_id=None,
                    software=None,
                    export_name="concurrent.zip",
                    path="kvittering_a.pdf",
                    filename="kvittering_a.pdf",
                    content_type="application/pdf",
                    byte_size=len(SAMPLE_PDF),
                    sha256=hashlib.sha256(SAMPLE_PDF).hexdigest(),
                    storage_key="existing-concurrent-key",
                    kept_at=utc_now(),
                    kept_by_user_id=user.id,
                )
            )
            await db.flush()
        return key

    monkeypatch.setattr(storage, "save", _save_and_inject_dup)

    orig_flush = db.flush
    fail_phase3 = False

    async def _fail_flush(*args: Any, **kwargs: Any) -> None:
        if fail_phase3:
            raise RuntimeError("simulated Phase 3 DB error")
        await orig_flush(*args, **kwargs)

    # Trigger failure only on Phase 3's flush (after both blobs are saved)
    save_calls = 0

    async def _save_wrapper(*args: Any, **kwargs: Any) -> str:
        nonlocal save_calls, fail_phase3
        key = await _save_and_inject_dup(*args, **kwargs)
        save_calls += 1
        if save_calls == 2:
            fail_phase3 = True
        return key

    monkeypatch.setattr(storage, "save", _save_wrapper)
    monkeypatch.setattr(db, "flush", _fail_flush)
    # Enclosing uncommitted write keeps released_before_io=False.
    with pytest.raises(RuntimeError, match="simulated Phase 3 DB error"):
        await bilag_zip.import_bilag_zip(
            db, storage, company=company, raw_zip=raw_zip, uploaded_by_user_id=user.id
        )
    monkeypatch.setattr(db, "flush", orig_flush)
    # Each of the 2 uploaded blobs must be deleted exactly once (no double-delete).
    assert len(deleted_keys) == 2
    assert len(set(deleted_keys)) == 2


@pytest.mark.asyncio
async def test_toll_zip_flood_overview_kundenummer_altinn_year_and_draft_reversal(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Customs ZIP flood cap, CSV overview kundenummer parity, Altinn year check, followup."""
    # 1) Customs ZIP central-directory flood rejected
    monkeypatch.setattr(toll_csv_zip, "MAX_CUSTOMS_ZIP_RAW_ENTRIES", 4)
    flood_buf = io.BytesIO()
    with zipfile.ZipFile(flood_buf, "w") as zf:
        for i in range(8):
            zf.writestr(f"__MACOSX/folder_{i}/", b"")
    with pytest.raises(InvalidCustomsDeclarationError, match="for mange filer"):
        toll_csv_zip.extract_customs_files_from_zip(flood_buf.getvalue())

    # 2) CSV overview row with forwarder's kundenummer only (no organisasjonsnr) is NOT rejected
    forwarder_orgnr = CUST_ORGNR
    csv_only_kundenr = (
        "EkspTypeNr;EkspDato;EkspNr;Lopenr;StatistiskVerdi;Avgift;Kundenummer;AvsenderMottaker\n"
        f"4;2026-02-10;100;1;10000,00;500,00;{forwarder_orgnr};Foreign Co\n"
    ).encode()
    parsed = toll_csv_zip._parse_tolletaten_csv(
        csv_only_kundenr, default_mva_code="81", expected_orgnr=ORGNR
    )
    assert len(parsed) == 1
    assert not isinstance(parsed[0][1], str)

    # Foreign organisasjonsnr IS still rejected when kundenummer does not match expected_orgnr
    csv_foreign_orgnr = (
        "EkspTypeNr;EkspDato;EkspNr;Lopenr;StatistiskVerdi;Avgift;Organisasjonsnr;Kundenummer\n"
        f"4;2026-02-10;100;2;10000,00;500,00;{forwarder_orgnr};{forwarder_orgnr}\n"
    ).encode()
    parsed_foreign = toll_csv_zip._parse_tolletaten_csv(
        csv_foreign_orgnr, default_mva_code="81", expected_orgnr=ORGNR
    )
    assert parsed_foreign[0][1] == "deklarasjonen gjelder et annet organisasjonsnummer"

    # 3) Altinn _resolve_pull_date_range validates out-of-range year alongside from_date/to_date
    with pytest.raises(InvalidCustomsDeclarationError, match="ugyldig år"):
        toll_altinn._resolve_pull_date_range(year=0, from_date=date(2026, 1, 1), to_date=None)
    with pytest.raises(InvalidCustomsDeclarationError, match="ugyldig år"):
        toll_altinn._resolve_pull_date_range(year=9999, from_date=None, to_date=date(2026, 12, 31))

    # 4) toll/followup ignores unposted draft reversals when checking 2400 settlement payments
    company, user = await _make_company(db, vat_registered=True)
    decl = await toll_crud.create_declaration(
        db,
        company=company,
        declaration_number="TOL-DRAFT-REV",
        declaration_date=date(2026, 2, 1),
        supplier_name="Global Co",
        customs_value_nok=Decimal("10000.00"),
        import_charges_nok=Decimal("500.00"),
        mva_code="81",
        created_by_user_id=user.id,
    )
    legacy_tx = await _post_manual_tx(
        db,
        company,
        journal_id="BILAG",
        tx_date=date(2026, 2, 1),
        lines=[
            ("4000", Decimal("500.00"), ZERO, None, None, None),
            (PAYABLES_ACCOUNT, ZERO, Decimal("500.00"), None, None, None),
        ],
    )
    decl.status = "bokfort"
    decl.transaction_pk = legacy_tx.id
    await db.flush()

    # Post a 2400 debit without supplier AFTER declaration_date (settles the legacy debt)
    pay_tx = await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 2, 10),
        lines=[
            (PAYABLES_ACCOUNT, Decimal("500.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("500.00"), None, None, None),
        ],
    )
    # Create an UNPOSTED draft reversal referencing pay_tx -> must NOT hide pay_tx!
    journal_b = await db.scalar(
        select(Journal).where(Journal.company_id == company.id, Journal.journal_id == "B")
    )
    assert journal_b is not None
    draft_rev = Transaction(
        journal_id=journal_b.id,
        transaction_id="DRAFT-REV-1",
        financial_year=2026,
        period=2,
        transaction_date=date(2026, 2, 11),
        gl_posting_date=date(2026, 2, 11),
        description="Upublisert utkast",
        reverses_transaction_pk=pay_tx.id,
        posted_at=None,
    )
    db.add(draft_rev)
    await db.flush()

    fu = await toll_followup.follow_ups(db, company=company, rows=[decl])
    assert fu[decl.id].without_supplier is None


@pytest.mark.asyncio
async def test_proportional_vat_inactive_2710_snan_and_year_bounds(db: AsyncSession) -> None:
    """Proportional VAT refuses deactivated 2710 and sNaN; kompensasjon/OSS validate year."""
    company, _ = await _make_company(db, vat_registered=True)

    with pytest.raises(InvalidProportionalVatError):
        mva_ekstra.compute_proportional_split(
            gross_amount=Decimal("1000.00"),
            vat_rate_percent=Decimal("sNaN"),
            deductible_percent=Decimal("50"),
        )
    with pytest.raises(InvalidProportionalVatError):
        await mva_ekstra.compute_mva_kompensasjon(db, company=company, year=1999)
    with pytest.raises(InvalidProportionalVatError):
        await oss_voec.compute_oss_voec_summary(db, company=company, year=2101)

    acct_2710 = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == INPUT_VAT_ACCOUNT
        )
    )
    assert acct_2710 is not None
    acct_2710.is_active = False
    await db.flush()

    with pytest.raises(InactiveAccountError, match="2710"):
        await mva_ekstra.book_proportional_vat(
            db,
            company=company,
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("1250.00"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("50"),
            cost_account_number="6300",
        )
    # 0% deductible posts no line to 2710, so it still succeeds when 2710 is inactive
    _, tx_zero = await mva_ekstra.book_proportional_vat(
        db,
        company=company,
        occurred_on=date(2026, 2, 1),
        gross_amount=Decimal("1250.00"),
        vat_rate_percent=Decimal("25"),
        deductible_percent=Decimal("0"),
        cost_account_number="6300",
    )
    assert tx_zero.id > 0


@pytest.mark.asyncio
async def test_oss_voec_whitespace_country_defaults_to_no(db: AsyncSession) -> None:
    """Whitespace-only buyer_country defaults to NO (VOEC), never empty EXPORT_OTHER."""
    company, _ = await _make_company(db, vat_registered=True)
    doc = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="WS-1",
        buyer_name="Ola Privat",
        buyer_country="   ",
        buyer_is_business=False,
        seller_name=company.name,
        issue_date=date(2026, 2, 1),
        due_date=date(2026, 2, 15),
        issued_at=datetime(2026, 2, 1, 12, 0),
    )
    doc.lines = [
        SalesDocumentLine(
            line_no=1,
            description="Tjeneste",
            quantity=Decimal("1"),
            unit_code="EA",
            unit_price=Decimal("1000.00"),
            discount_rate=ZERO,
            tax_code="3",
            tax_rate=Decimal("0.25"),
            income_account_number="3000",
            net_amount=Decimal("1000.00"),
            vat_amount=Decimal("250.00"),
        )
    ]
    db.add(doc)
    await db.flush()

    summary = await oss_voec.compute_oss_voec_summary(db, company=company, year=2026, quarter=1)
    assert len(summary.rows) == 1
    assert summary.rows[0].country_code == "NO"
    assert summary.rows[0].scheme == "VOEC"
    assert summary.total_voec_net_nok == Decimal("1000.00")


@pytest.mark.asyncio
async def test_fiskeri_overflow_inactive_vat_and_ref_truncation(db: AsyncSession) -> None:
    """Fishing settlement guards gross overflow, inactive 2700/2710, and >128-char ref."""
    company, user = await _make_company(db, vat_registered=True)

    # 1) gross_catch_ex_vat + 11.11% VAT exceeding MAX_DECIMAL_EXPONENT -> 422, not PostingError 500
    with pytest.raises(InvalidFishingSettlementError):
        await fiskeri.preview_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("9999999999999999.00"),
        )

    # 2) Long settlement_ref (>128 chars) truncated to column limit
    _, tx_ok, _ = await fiskeri.book_fishing_settlement(
        db,
        company=company,
        settlement_date=date(2026, 2, 10),
        sales_org_name="Norges Råfisklag",
        gross_catch_ex_vat=Decimal("1000.00"),
        settlement_ref="R" * 200,
        created_by_user_id=user.id,
    )
    assert tx_ok.source_document_id == "R" * 128

    # 3) Deactivated 2700 refused when vat_code == 32
    acct_2700 = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == OUTPUT_VAT_ACCOUNT
        )
    )
    assert acct_2700 is not None
    acct_2700.is_active = False
    await db.flush()
    with pytest.raises(InactiveAccountError, match="2700"):
        await fiskeri.book_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("1000.00"),
            vat_code="32",
            created_by_user_id=user.id,
        )
    acct_2700.is_active = True

    # 4) Deactivated 2710 refused when deduction carries input VAT
    acct_2710 = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == INPUT_VAT_ACCOUNT
        )
    )
    assert acct_2710 is not None
    acct_2710.is_active = False
    await db.flush()
    with pytest.raises(InactiveAccountError, match="2710"):
        await fiskeri.book_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("1000.00"),
            vat_code="0",
            deductions=[
                fiskeri.FishingDeductionInput(
                    kind="lagavgift",
                    label="Avgift m/mva",
                    amount=Decimal("125.00"),
                    tax_code="1",
                )
            ],
            created_by_user_id=user.id,
        )


@pytest.mark.asyncio
async def test_avvikling_extreme_dates_rejected_cleanly(db: AsyncSession) -> None:
    """Extreme liquidation dates return 422 InvalidLiquidationDataError, never OverflowError."""
    company, _ = await _make_company(db, vat_registered=True)
    with pytest.raises(InvalidLiquidationDataError, match="ugyldig"):
        await avvikling.upsert_liquidation_case(
            db,
            company=company,
            dissolution_decision_date=date(9999, 12, 1),
            brreg_notice_filed_date=date(9999, 12, 1),
        )
    with pytest.raises(InvalidLiquidationDataError, match="ugyldig"):
        await avvikling.upsert_liquidation_case(
            db,
            company=company,
            dissolution_decision_date=date(1800, 1, 1),
        )
