"""Wave 14 behavioral tests for domain/skatt_ekstra.

Covers `#431` findings:
- #16, #17, #56, #70 (sales_invoices), #81, #110, #111, #112, #113, #114, #115, #116, #153
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from lxml import etree
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.config import Settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DocumentNumberFormat,
    DocumentSeries,
    DocumentType,
    DocumentYearSeries,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import INPUT_VAT_ACCOUNT
from myntos.domain.ledger.models import Account, Party, PartyType, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.codes import Spesifikasjon
from myntos.domain.mva.models import FilingStatus
from myntos.domain.skatt_ekstra import avvikling, fiskeri, mva_ekstra
from myntos.domain.skatt_ekstra.errors import (
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
    InvalidFishingSettlementError,
    InvalidLineQuantityError,
    InvalidLiquidationDataError,
    InvalidMigrationDataError,
)
from myntos.domain.skatt_ekstra.migrering import (
    _normalize_sales_tax_code,
    bilag_zip,
    invoice_series,
    parties_csv,
    products_csv,
)
from myntos.domain.skatt_ekstra.regneark_import import (
    _expense_prefetch,
    expenses,
    sales_invoices,
)
from myntos.domain.skatt_ekstra.toll import altinn as toll_altinn
from myntos.domain.skatt_ekstra.toll import booking as toll_booking
from myntos.domain.skatt_ekstra.toll import crud as toll_crud
from myntos.domain.skatt_ekstra.toll import imports as toll_imports
from myntos.domain.skatt_ekstra.toll.types import AltinnCustomsStatus
from myntos.integrations.altinn import correspondence as altinn_correspondence
from myntos.integrations.altinn import tokens as altinn_tokens
from myntos.integrations.altinn.correspondence import (
    CorrespondenceAttachment,
    CorrespondenceOverview,
)
from myntos.saft.models import ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    CUST_ORGNR,
    MVA_XSD,
    ORGNR,
    SAMPLE_PDF,
    SUPP_ORGNR,
    _add_filing,
    _count_files,
    _make_company,
    _post_manual_tx,
    _sql_capture,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db


async def _async_val(val: Any) -> Any:
    return val


@pytest.mark.asyncio
async def test_16_56_expense_import_explicit_vat_tight_bands_and_journal_prelock(
    db: AsyncSession,
) -> None:
    """#16 + #56: Explicit vat_amount honored, tight statutory ratio bands, B/KJOP pre-locked."""
    company, user = await _make_company(db, vat_registered=True)
    # 1) Mixed receipt: gross 1000, explicit mva=1 (25%), explicit mva_belop=100 -> posts 100 VAT!
    # 2) Unpaid mixed supplier bill: splits into taxable + code-0 line cleanly!
    # 3) Ambiguous 18% VAT ratio without explicit code -> refused (Rule 12), NOT forced to 25%!
    # 4) vat_input >= gross_amount -> refused!
    csv_data = (
        "dato;leverandor;beskrivelse;belop;mva;mva_belop;status\n"
        "2026-02-01;Hotell AS;Hotell og frokost;1000.00;1;100.00;betalt\n"
        "2026-02-02;Bygg AS;Delt faktura;1000.00;1;100.00;ubetalt\n"
        "2026-02-03;Ukjent AS;Rar sats;1180.00;;180.00;betalt\n"
        "2026-02-04;Feil AS;For høy mva;400.00;1;500.00;betalt\n"
    ).encode()
    res = await expenses.import_expenses_spreadsheet(
        db, company=company, raw_bytes=csv_data, created_by_user_id=user.id
    )
    assert res.booked_paid_count == 1
    assert res.registered_unpaid_count == 1
    assert res.error_count == 2
    assert res.rows[0].vat_amount == Decimal("100.00")
    assert res.rows[1].vat_amount == Decimal("100.00")
    assert "gyldig norsk mva-sats" in res.rows[2].message
    assert "lavere enn totalbeløpet" in res.rows[3].message

    # Verify booked paid voucher actually put 100.00 (not 200.00) on 2710.
    paid_tx_lines = list(
        await db.scalars(
            select(TransactionLine).where(TransactionLine.transaction_pk == res.rows[0].voucher_id)
        )
    )
    acct_2710 = await db.scalar(
        select(Account.id).where(
            Account.company_id == company.id, Account.account_number == INPUT_VAT_ACCOUNT
        )
    )
    vat_posted = sum((ln.debit for ln in paid_tx_lines if ln.account_id == acct_2710), start=ZERO)
    assert vat_posted == Decimal("100.00")

    # #56: Pre-lock helper locks existing B & KJOP journals in ascending id order.
    sqls = _sql_capture(db)
    await _expense_prefetch.prefetch_fx_and_prelock_expense_targets(
        db,
        company=company,
        rows=[{"dato": "2026-02-05", "status": "betalt", "valuta": "NOK"}],
        default_status="betalt",
        existing_suppliers=[],
        supp_by_orgnr={},
        supp_by_name={},
    )
    assert any("FROM journal" in s and "ORDER BY journal.id ASC" in s for s in sqls)


@pytest.mark.asyncio
async def test_17_mva_kompensasjon_xsd_valid_and_annual_threshold(db: AsyncSession) -> None:
    """#17: Compensation XML validates against Skatteetaten v1.0 XSD; 20k annual threshold."""
    company, _ = await _make_company(db, vat_registered=True)
    # Term 1: 12 000 kr eligible input VAT (code 1).
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 2, 10),
        lines=[
            ("6800", Decimal("48000.00"), ZERO, "1", Decimal("12000.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("12000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("60000.00"), None, None, None),
        ],
    )
    # Term 2: 10 000 kr eligible input VAT -> full calendar year = 22 000 >= 20 000!
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 4, 10),
        lines=[
            ("6800", Decimal("40000.00"), ZERO, "1", Decimal("10000.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("10000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("50000.00"), None, None, None),
        ],
    )
    # Term 1 tapPåKrav adjustment must be excluded from compensation.
    bad_debt_tx = await _post_manual_tx(
        db,
        company,
        journal_id="MVAJ",
        tx_date=date(2026, 2, 20),
        lines=[
            ("6800", Decimal("4000.00"), ZERO, "1", Decimal("1000.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("5000.00"), None, None, None),
        ],
    )
    bad_debt_tx.lines[0].vat_specification = Spesifikasjon.TAP_PAA_KRAV.value
    await db.flush()

    summary_t1 = await mva_ekstra.compute_mva_kompensasjon(db, company=company, year=2026, period=1)
    assert summary_t1.kompensasjonsbelop_kr == Decimal("12000.00")  # tapPåKrav excluded
    assert summary_t1.over_minimum_threshold is True  # annual 22 000 >= 20 000!

    summary_year = await mva_ekstra.compute_mva_kompensasjon(
        db, company=company, year=2026, period=None
    )
    assert summary_year.kompensasjonsbelop_kr == Decimal("22000.00")

    # Validate BOTH XML outputs against the vendored Skatteetaten v1.0 XSD schema!
    schema = etree.XMLSchema(etree.parse(str(MVA_XSD)))
    for xml_str in (summary_t1.xml, summary_year.xml):
        doc = etree.fromstring(xml_str.encode("utf-8"))
        schema.assertValid(doc)
        tags = [etree.QName(child).localname for child in doc]
        assert tags == [
            "innsending",
            "skattegrunnlagOgBeregnetSkatt",
            "betalingsinformasjon",
            "skattepliktig",
            "meldingskategori",
        ]


@pytest.mark.asyncio
async def test_70_sales_invoices_orphan_pdf_cleanup_on_savepoint_and_cancel(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#70 (sales_invoices): Per-invoice rollback & CancelledError leave zero orphan PDF blobs."""
    storage = LocalDocumentStorage(tmp_path / "sales-blobs")
    company, user = await _make_company(db, vat_registered=True)
    await db.commit()

    # Row 1 issues cleanly; Row 2 issues PDF then fails register_payment (future paid_date) ->
    # Row 2's PDF blob must be cleaned up while Row 1 succeeds!
    csv_sp = (
        "fakturanr;kunde;orgnr;adresse;postnr;poststed;fakturadato;betalt_dato;beskrivelse;"
        "enhetspris;mva\n"
        f"INV-1;Kunde A AS;{CUST_ORGNR};Gate 1;0155;Oslo;2026-02-01;2026-02-02;Tjeneste;1000;25%\n"
        f"INV-2;Kunde B AS;{SUPP_ORGNR};Gate 2;0155;Oslo;2026-02-01;2099-01-01;Tjeneste;2000;25%\n"
    ).encode()
    res = await sales_invoices.import_sales_invoices_spreadsheet(
        db,
        storage,
        company=company,
        raw_bytes=csv_sp,
        mode="utstedt",
        register_payments=True,
        created_by_user_id=user.id,
        today=date(2026, 2, 10),
    )
    assert res.issued_count == 1
    assert res.error_count == 1
    assert len(_count_files(tmp_path / "sales-blobs")) == 1
    await db.commit()

    # Simulate CancelledError on invoice #2 inside a caller-owned nested tx
    # where invoice #1 cannot commit early: all uncommitted PDF blobs must be deleted.
    files_before = set(_count_files(tmp_path / "sales-blobs"))
    orig_issue = faktura_service.issue
    calls = 0

    async def _cancel_second(*args: Any, **kwargs: Any) -> SalesDocument:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise asyncio.CancelledError("simulated cancel mid-batch")
        return await orig_issue(*args, **kwargs)

    monkeypatch.setattr(faktura_service, "issue", _cancel_second)
    csv_cancel = (
        "fakturanr;kunde;orgnr;adresse;postnr;poststed;fakturadato;beskrivelse;enhetspris;mva\n"
        f"INV-3;Kunde A AS;{CUST_ORGNR};Gate 1;0155;Oslo;2026-02-03;Tjeneste;1000;25%\n"
        f"INV-4;Kunde B AS;{SUPP_ORGNR};Gate 2;0155;Oslo;2026-02-03;Tjeneste;2000;25%\n"
    ).encode()
    with pytest.raises(asyncio.CancelledError):
        async with db.begin_nested():
            await sales_invoices.import_sales_invoices_spreadsheet(
                db,
                storage,
                company=company,
                raw_bytes=csv_cancel,
                mode="utstedt",
                created_by_user_id=user.id,
                today=date(2026, 2, 10),
            )
    assert set(_count_files(tmp_path / "sales-blobs")) == files_before


@pytest.mark.asyncio
async def test_81_bilag_zip_release_db_before_io_and_cancelled_orphan_cleanup(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#81: bilag_zip releases DB before storage.save and deletes blobs on CancelledError."""
    storage = LocalDocumentStorage(tmp_path / "zip-blobs")
    company, user = await _make_company(db, vat_registered=True)
    await db.commit()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("kvittering1.pdf", SAMPLE_PDF)
        zf.writestr("kvittering2.pdf", SAMPLE_PDF)
    raw_zip = buf.getvalue()

    events_seen: list[str] = []
    orig_release = release_db_before_io
    orig_save = storage.save

    async def _spy_release(session: AsyncSession) -> bool:
        events_seen.append("release_db")
        return await orig_release(session)

    save_calls = 0

    async def _spy_save(*args: Any, **kwargs: Any) -> str:
        nonlocal save_calls
        events_seen.append("storage_save")
        save_calls += 1
        if save_calls == 2:
            raise asyncio.CancelledError("simulated cancel on 2nd blob")
        return await orig_save(*args, **kwargs)

    monkeypatch.setattr(bilag_zip, "release_db_before_io", _spy_release)
    monkeypatch.setattr(storage, "save", _spy_save)

    with pytest.raises(asyncio.CancelledError):
        await bilag_zip.import_bilag_zip(
            db,
            storage,
            company=company,
            raw_zip=raw_zip,
            uploaded_by_user_id=user.id,
        )
    assert events_seen[:3] == ["release_db", "release_db", "storage_save"]
    assert _count_files(tmp_path / "zip-blobs") == []


@pytest.mark.asyncio
async def test_110_111_112_migrering_csv_country_vat_bounds_and_unit(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#110, #111, #112: ISO country mapping, exact VAT, unregistered reject, bounds & unit."""
    # #111 pure VAT mapping checks (no substring corruption; exempt/ingen mva -> code 6).
    assert _normalize_sales_tax_code("exempt", vat_registered=True) == "6"
    assert _normalize_sales_tax_code("ingen mva", vat_registered=True) == "6"
    assert _normalize_sales_tax_code("fritatt", vat_registered=True) == "5"
    assert _normalize_sales_tax_code("25% (MVA)", vat_registered=True) == "3"
    # "125" is NOT substring-matched to "3" (left unmapped so callers reject it as invalid).
    assert _normalize_sales_tax_code("125", vat_registered=True) == "125"

    # #110: Country mapping without [:2] corruption.
    company_unreg, _ = await _make_company(db, vat_registered=False)
    parties_data = (
        b"navn;land;type\n"
        b"Norsk Kunde;Norway;kunde\n"
        b"Svensk Kunde;Sweden;kunde\n"
        b"Ugyldig Land AS;Atlantis;kunde\n"
    )
    p_res = await parties_csv.import_parties_csv(db, company=company_unreg, raw_bytes=parties_data)
    assert p_res.created_count == 2
    assert p_res.error_count == 1
    created_parties = {
        p.name: p.country
        for p in await db.scalars(select(Party).where(Party.company_id == company_unreg.id))
    }
    assert created_parties == {"Norsk Kunde": "NO", "Svensk Kunde": "SE"}

    # #111 + #112: Unregistered company rejects 25% product VAT; unit > 16 chars rejected.
    prod_data = (
        b"produktnummer;navn;pris;enhet;mva\n"
        b"P1;Ulovlig MVA;100;stk;25%\n"
        b"P2;Lang enhet;100;veldiglangenhetskode123;0\n"
        b"P3;Gyldig;100;stk;0\n"
    )
    pr_res = await products_csv.import_products_csv(db, company=company_unreg, raw_bytes=prod_data)
    assert pr_res.created_count == 1
    assert pr_res.error_count == 2
    assert "ikke mva-registrert" in pr_res.rows[0].message
    assert "maks 16 tegn" in pr_res.rows[1].message

    # #112: File size > 5 MiB and row-bomb limits enforced cleanly.
    with pytest.raises(InvalidMigrationDataError, match="større enn 5 MB"):
        await parties_csv.import_parties_csv(
            db, company=company_unreg, raw_bytes=b"a" * (5 * 1024 * 1024 + 1)
        )
    monkeypatch.setattr(parties_csv, "MAX_MIGRATION_ROWS", 3)
    too_many = b"navn;land\nA;NO\nB;NO\nC;NO\nD;NO\n"
    with pytest.raises(InvalidMigrationDataError, match="flere enn 3 rader"):
        await parties_csv.import_parties_csv(db, company=company_unreg, raw_bytes=too_many)


@pytest.mark.asyncio
async def test_113_114_toll_duplicate_savepoint_altinn_catch_and_account_guards(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#113 + #114: Per-row duplicate savepoint, Altinn error catch, and account guards."""
    company, user = await _make_company(db, vat_registered=True)
    decl = await toll_crud.create_declaration(
        db,
        company=company,
        declaration_number="TOL-2026-001",
        declaration_date=date(2026, 2, 1),
        supplier_name="Global Freight",
        customs_value_nok=Decimal("10000.00"),
        import_charges_nok=Decimal("500.00"),
        mva_code="81",
        created_by_user_id=user.id,
    )

    # #114: Reject VAT accounts (2700/2710/2711/2740) on cost & contra, and 1500/2400 on cost.
    for bad_cost in ("2700", "2710", "2711", "2740", "1500", "2400"):
        with pytest.raises(InvalidCustomsDeclarationError):
            await toll_booking.book_declaration(
                db, company=company, declaration_id=decl.id, cost_account_number=bad_cost
            )
    for bad_contra in ("2700", "2710", "2711", "2740"):
        with pytest.raises(InvalidCustomsDeclarationError, match="mva-konto"):
            await toll_booking.book_declaration(
                db,
                company=company,
                declaration_id=decl.id,
                cost_account_number="4000",
                contra_account_number=bad_contra,
            )

    # #113a: Simulated concurrent duplicate race during CSV import skips cleanly without aborting.
    orig_create = toll_crud.create_declaration

    async def _race_dup(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("declaration_number") == "TOL-RACE":
            raise DuplicateCustomsDeclarationError("race dup")
        return await orig_create(*args, **kwargs)

    monkeypatch.setattr(toll_imports, "create_declaration", _race_dup)
    toll_csv = (
        b"deklarasjonsnummer;dato;leverandor;tollverdi;mva_kode\n"
        b"TOL-RACE;2026-02-02;Race Co;5000;81\n"
        b"TOL-2026-002;2026-02-03;Valid Co;6000;81\n"
    )
    imp_res = await toll_imports.import_declarations(
        db, company=company, raw_bytes=toll_csv, created_by_user_id=user.id
    )
    assert imp_res.imported_count == 1
    assert imp_res.skipped_count == 1

    # #113b: Altinn pull catches InvalidMigrationDataError cleanly as a failed row.
    fake_overview = CorrespondenceOverview(
        correspondence_id="corr-1",
        resource_id=altinn_correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
        recipient=f"0192:{ORGNR}",
        message_sender="Tolletaten",
        senders_reference="ref-1",
        created=datetime(2026, 2, 10, 12, 0),
        published=datetime(2026, 2, 10, 12, 0),
        status="Published",
        message_title="Tolldeklarasjon",
        message_summary="Test",
        attachments=(
            CorrespondenceAttachment(
                id="att-1",
                file_name="bad.xml",
                display_name="bad.xml",
                data_type="application/xml",
                status="Published",
                is_encrypted=False,
                checksum="",
                senders_reference="",
            ),
        ),
    )

    class _FakeTokenClient:
        async def get_token(self, *_a: Any, **_kw: Any) -> str:
            return "tok"

    async def _fake_list(*_a: Any, **_kw: Any) -> list[str]:
        return ["corr-1"]

    async def _fake_overview(*_a: Any, **_kw: Any) -> CorrespondenceOverview:
        return fake_overview

    async def _fake_download(*_a: Any, **_kw: Any) -> bytes:
        return b"<not-customs/>"

    def _raise_migration(*_a: Any, **_kw: Any) -> Any:
        raise InvalidMigrationDataError("ugyldig filformat")

    monkeypatch.setattr(
        toll_altinn,
        "get_altinn_toll_status",
        lambda *_a, **_kw: _async_val(
            AltinnCustomsStatus(
                available=True,
                status="klar",
                status_message="klar",
                resource_id="tolletaten-tolldeklarasjon",
                altinn_inbox_url="https://altinn.no",
            )
        ),
    )

    class _FakeSysUser:
        external_ref = "sys-user-1"

    monkeypatch.setattr(
        systemuser_service,
        "approved_for_resource",
        lambda *_a, **_kw: _async_val(_FakeSysUser()),
    )
    monkeypatch.setattr(altinn_tokens, "machine_tokens", _FakeTokenClient)
    monkeypatch.setattr(altinn_correspondence, "list_correspondences", _fake_list)
    monkeypatch.setattr(altinn_correspondence, "get_correspondence_overview", _fake_overview)
    monkeypatch.setattr(altinn_correspondence, "download_attachment", _fake_download)
    monkeypatch.setattr(toll_altinn, "_parse_single_customs_file", _raise_migration)

    pull_res = await toll_altinn.pull_declarations_from_altinn(
        db,
        company=company,
        year=2026,
        settings=Settings(
            maskinporten_client_id="cid",
            maskinporten_jwk_json="{}",
            altinn_env="test",
        ),
    )
    assert pull_res.error_count == 1
    assert "ugyldig filformat" in pull_res.rows[0].message


@pytest.mark.asyncio
async def test_115_avvikling_final_mva_all_terms_and_creditor_deadline(db: AsyncSession) -> None:
    """#115: final_mva_done checks ALL terms; deletion requires notice; day 42 is NOT expired."""
    company, _ = await _make_company(db, vat_registered=True)
    company.wound_up_on = date(2026, 4, 15)
    await db.flush()
    # Close ONLY term 2 (term 1 still open!) -> final_mva_done MUST remain False!
    await _add_filing(
        db, company, year=2026, period_type="toMaaneder", period_index=2, status=FilingStatus.SENDT
    )
    await avvikling.upsert_liquidation_case(
        db,
        company=company,
        dissolution_decision_date=date(2026, 4, 15),
        brreg_notice_filed_date=date(2026, 5, 1),
        today=date(2026, 6, 12),  # Exact day 42 (May 1 + 42 days = June 12)
    )
    status_day42 = await avvikling.get_liquidation_status(
        db, company=company, today=date(2026, 6, 12)
    )
    mva_step = next(s for s in status_day42.steps if s.key == "final_mva")
    assert mva_step.done is False
    # Exact day 42 (days_left == 0): creditor notice expires AFTER day 42, not ON day 42!
    assert status_day42.days_until_creditor_deadline == 0
    assert status_day42.creditor_notice_expired is False

    # Close term 1 as well -> all required terms through dissolution date closed -> True!
    await _add_filing(
        db, company, year=2026, period_type="toMaaneder", period_index=1, status=FilingStatus.SENDT
    )
    status_day43 = await avvikling.get_liquidation_status(
        db, company=company, today=date(2026, 6, 13)
    )
    assert next(s for s in status_day43.steps if s.key == "final_mva").done is True
    assert status_day43.creditor_notice_expired is True

    # Deletion date without brreg_notice_filed_date is refused; deletion on/before deadline refused.
    with pytest.raises(InvalidLiquidationDataError, match="må registreres før slettemelding"):
        await avvikling.upsert_liquidation_case(
            db,
            company=company,
            dissolution_decision_date=date(2026, 4, 15),
            brreg_notice_filed_date=None,
            brreg_deletion_filed_date=date(2026, 7, 1),
        )
    with pytest.raises(InvalidLiquidationDataError, match="etter kreditorfristen"):
        await avvikling.upsert_liquidation_case(
            db,
            company=company,
            dissolution_decision_date=date(2026, 4, 15),
            brreg_notice_filed_date=date(2026, 5, 1),
            brreg_deletion_filed_date=date(2026, 6, 12),
        )


@pytest.mark.asyncio
async def test_116_fiskeri_exclusions_overflow_party_1500_and_vat_accounts(
    db: AsyncSession,
) -> None:
    """#116: fiskeri rejects 2711/2740, overflow, drafts, missing party 1500; skips reversals."""
    company, user = await _make_company(db, vat_registered=True)
    party = await party_service.create_party(
        db, company=company, party_type=PartyType.KUNDE, name="Norges Råfisklag", orgnr=CUST_ORGNR
    )

    for bad_acct in ("2711", "2740"):
        with pytest.raises(InvalidFishingSettlementError):
            await fiskeri.book_fishing_settlement(
                db,
                company=company,
                settlement_date=date(2026, 2, 10),
                sales_org_name="Norges Råfisklag",
                gross_catch_ex_vat=Decimal("10000.00"),
                bank_account_number=bad_acct,
                created_by_user_id=user.id,
            )

    with pytest.raises(InvalidFishingSettlementError, match="maksgrensen"):
        await fiskeri.book_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("10000.00"),
            catch_kg=Decimal("100000000000.000"),
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidFishingSettlementError, match="krever at motpart oppgis"):
        await fiskeri.book_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("10000.00"),
            bank_account_number="1500",
            party_pk=None,
            created_by_user_id=user.id,
        )
    _, tx_fish, _ = await fiskeri.book_fishing_settlement(
        db,
        company=company,
        settlement_date=date(2026, 2, 10),
        sales_org_name="Norges Råfisklag",
        gross_catch_ex_vat=Decimal("10000.00"),
        bank_account_number="1500",
        party_pk=party.id,
        catch_kg=Decimal("500.000"),
        species_label="Torsk",
        created_by_user_id=user.id,
    )
    acct_1500 = await db.scalar(
        select(Account.id).where(Account.company_id == company.id, Account.account_number == "1500")
    )
    line_1500 = next(ln for ln in tx_fish.lines if ln.account_id == acct_1500)
    assert line_1500.party_id == party.id

    draft_tx = await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 2, 11),
        lines=[
            ("6800", Decimal("100.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("100.00"), None, None, None),
        ],
        post=False,
    )
    with pytest.raises(InvalidLineQuantityError, match="bokført bilag"):
        await fiskeri.record_line_quantity(
            db,
            company=company,
            transaction_pk=draft_tx.id,
            quantity=Decimal("10"),
            unit="kg",
            item_label="Torsk",
        )
    with pytest.raises(InvalidLineQuantityError, match="maksgrensen"):
        await fiskeri.record_line_quantity(
            db,
            company=company,
            transaction_pk=tx_fish.id,
            quantity=Decimal("100000000000.000"),
            unit="kg",
            item_label="Torsk",
        )

    assert len(await fiskeri.summarize_line_quantities(db, company=company, year=2026)) == 1
    rev_tx = posting.build_reversal(
        tx_fish,
        transaction_id="REV-FISH-1",
        gl_posting_date=date(2026, 2, 12),
        period=2,
        financial_year=2026,
        description="Reversering fiskeoppgjør",
    )
    rev_tx.reverses_transaction_pk = tx_fish.id
    posting.post(rev_tx)
    db.add(rev_tx)
    await db.flush()
    assert await fiskeri.summarize_line_quantities(db, company=company, year=2026) == []


@pytest.mark.asyncio
async def test_153_skatt_ekstra_four_low_fixes(db: AsyncSession) -> None:
    """#153: Prior disposal & opening saldi, YEAR_SEQUENCE start no, year SAF-T, mixed FX."""
    company, _user = await _make_company(db, first_year=2025, vat_registered=True)
    await ledger_service.ensure_financial_year(db, company, 2026)

    disposed_2025 = FixedAsset(
        company_id=company.id,
        description="Solgt maskin",
        saldogruppe="d",
        account_number="1200",
        acquired_on=date(2024, 1, 10),
        cost=Decimal("100000.00"),
        disposed_on=date(2025, 6, 1),
        disposal_proceeds=Decimal("50000.00"),
    )
    active_2026 = FixedAsset(
        company_id=company.id,
        description="Aktiv maskin",
        saldogruppe="d",
        account_number="1200",
        acquired_on=date(2026, 1, 15),
        cost=Decimal("80000.00"),
    )
    db.add_all([disposed_2025, active_2026])
    await db.flush()
    asset_summary = await mva_ekstra.summarize_assets_by_scope(db, company=company, year=2026)
    assert asset_summary.total_assets == 1
    assert sum((b.total_cost for b in asset_summary.buckets), start=ZERO) == Decimal("80000.00")

    series = DocumentSeries(
        company_id=company.id,
        number_format=DocumentNumberFormat.YEAR_SEQUENCE,
        prefix="",
        next_number=2,
    )
    db.add(series)
    db.add(DocumentYearSeries(company_id=company.id, year=2026, next_number=2))
    db.add(
        SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="20260001",
            buyer_name="Kunde AS",
            seller_name=company.name,
            issue_date=date(2026, 1, 10),
            due_date=date(2026, 1, 24),
            issued_at=datetime(2026, 1, 10, 12, 0),
        )
    )
    await db.flush()
    series_res = await invoice_series.set_invoice_start_number(
        db, company=company, start_number=5000
    )
    assert series_res.next_number == 5000

    saft_imp = SaftImport(
        company_id=company.id,
        purpose=ImportPurpose.IMPORT.value,
        status=ImportStatus.POSTED.value,
    )
    db.add(saft_imp)
    await db.flush()
    db.add(
        SaftImportFile(
            import_id=saft_imp.id,
            position=1,
            filename="saft-2025.xml",
            size=100,
            year=2025,
        )
    )
    await db.flush()
    st_2025 = await avvikling.standalone_yearend_status(db, company=company, year=2025)
    st_2026 = await avvikling.standalone_yearend_status(db, company=company, year=2026)
    assert next(s for s in st_2025.steps if s.key == "saft_import").status == "done"
    assert next(s for s in st_2026.steps if s.key == "saft_import").status == "pending"

    mixed_exp = (
        b"dato;leverandor;beskrivelse;belop;valuta;status\n"
        b"2026-02-01;Norsk AS;Kontor;1000;NOK;ubetalt\n"
        b"2026-02-02;Euro GmbH;Hosting;100;EUR;ubetalt\n"
    )
    exp_res = await expenses.import_expenses_spreadsheet(
        db, company=company, raw_bytes=mixed_exp, dry_run=True
    )
    assert exp_res.valid_count == 2
    assert exp_res.total_gross == ZERO

    mixed_sales = (
        b"fakturanr;kunde;fakturadato;beskrivelse;enhetspris;valuta;mva\n"
        b"M-1;Norsk Kunde;2026-02-01;Tjeneste;1000;NOK;25%\n"
        b"M-2;Euro Kunde;2026-02-02;Tjeneste;100;EUR;52\n"
    )
    sales_res = await sales_invoices.import_sales_invoices_spreadsheet(
        db, None, company=company, raw_bytes=mixed_sales, mode="utkast", dry_run=True
    )
    assert sales_res.valid_count == 2
    assert sales_res.total_gross == ZERO

    mixed_sales_fx = (
        b"fakturanr;kunde;fakturadato;beskrivelse;enhetspris;valuta;valutakurs;mva\n"
        b"M-3;Norsk Kunde;2026-02-01;Tjeneste;1000;NOK;;25%\n"
        b"M-4;Euro Kunde;2026-02-02;Tjeneste;100;EUR;11.50;52\n"
    )
    sales_fx_res = await sales_invoices.import_sales_invoices_spreadsheet(
        db, None, company=company, raw_bytes=mixed_sales_fx, mode="utkast", dry_run=True
    )
    assert sales_fx_res.valid_count == 2
    assert sales_fx_res.total_gross == Decimal("2400.00")
