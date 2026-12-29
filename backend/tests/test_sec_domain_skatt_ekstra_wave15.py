"""Wave 15 behavioral regression tests for ``domain/skatt_ekstra``.

Covers all 14 assigned `#523` findings:
#18, #19, #20, #21, #23, #46, #49, #63, #64, #65, #90, #96, #97, #98.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from lxml import etree
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import has_active_tx_locks
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import FixedAsset, FixedAssetOpening
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import InvalidLanguageError
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.chart import INPUT_VAT_ACCOUNT
from myntos.domain.ledger.errors import DuplicateAccountError, InactiveAccountError
from myntos.domain.ledger.models import Account, Journal, Party, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.mva.models import FilingStatus
from myntos.domain.skatt_ekstra import _common as skatt_common
from myntos.domain.skatt_ekstra import avvikling, fiskeri, mva_ekstra
from myntos.domain.skatt_ekstra.errors import (
    InvalidFishingSettlementError,
    InvalidMigrationDataError,
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.migrering import (
    _normalize_sales_tax_code,
    bilag_zip,
    parties_csv,
    products_csv,
)
from myntos.domain.skatt_ekstra.models import FixedAssetScopeTag, LiquidationCase
from myntos.domain.skatt_ekstra.regneark_import import expenses, sales_invoices
from myntos.domain.skatt_ekstra.toll import booking as toll_booking
from myntos.domain.skatt_ekstra.toll import crud as toll_crud
from myntos.domain.skatt_ekstra.toll import csv_zip as toll_csv_zip
from myntos.domain.skatt_ekstra.toll import followup as toll_followup
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    CUST_ORGNR,
    MVA_XSD,
    SUPP_ORGNR,
    _add_filing,
    _count_files,
    _make_company,
    _post_manual_tx,
    _sql_capture,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

KODELISTE_DIR = Path(__file__).parent / "fixtures" / "mva" / "kodelister"


# --- #18: MVA-kompensasjon kodelister & vat_specification filter ----------------


@pytest.mark.asyncio
async def test_18_mva_kompensasjon_kodeliste_compliance_and_specification_filter(
    db: AsyncSession,
) -> None:
    """#18: Omit <spesifikasjon>, align codes with mvaKodeSAFT.xml, require NULL spec."""
    # Verify COMPENSATION_ELIGIBLE_CODES matches vendored mvaKodeSAFT.xml verbatim.
    saft_codes_doc = etree.parse(str(KODELISTE_DIR / "mvaKodeSAFT.xml")).getroot()
    ns_kl = {"kl": "urn:no:skatteetaten:kodelistebibliotek:domain:v1"}
    expected_codes = {
        kode.findtext("kl:tekniskNavn", namespaces=ns_kl)
        for kode in saft_codes_doc.findall("kl:kode", namespaces=ns_kl)
        if kode.findtext("kl:kodetillegg/kl:kompensasjon", namespaces=ns_kl) == "SANN"
    }
    assert expected_codes == {"1", "11", "13", "14", "15", "81", "83", "86", "88", "91"}
    assert frozenset(expected_codes) == mva_ekstra.COMPENSATION_ELIGIBLE_CODES
    assert "12" not in mva_ekstra.COMPENSATION_ELIGIBLE_CODES

    company, _ = await _make_company(db, vat_registered=True)
    # Code 1 (eligible): 10 000 kr VAT
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 1, 15),
        lines=[
            ("6800", Decimal("40000.00"), ZERO, "1", Decimal("10000.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("10000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("50000.00"), None, None, None),
        ],
    )
    # Code 12 (raw fish 11.11%, NOT kompensasjon=SANN): must be excluded!
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 1, 16),
        lines=[
            ("4000", Decimal("9000.00"), ZERO, "12", Decimal("1000.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("10000.00"), None, None, None),
        ],
    )
    # Codes 86, 88, 91 (kompensasjon=SANN): must be included!
    for code, base, vat in (
        ("86", Decimal("8000.00"), Decimal("2000.00")),
        ("88", Decimal("5000.00"), Decimal("600.00")),
        ("91", Decimal("4000.00"), Decimal("1000.00")),
    ):
        await _post_manual_tx(
            db,
            company,
            journal_id="B",
            tx_date=date(2026, 1, 18),
            lines=[
                ("6800", base, ZERO, code, vat, ZERO),
                ("1920", ZERO, base, None, None, None),
            ],
        )
    # Ordinary alminnelig adjustments (justering & tilbakeføring & tapPåKrav) on code 1: excluded!
    for spec_val in (
        Spesifikasjon.JUSTERING.value,
        Spesifikasjon.TILBAKEFOERING.value,
        Spesifikasjon.TAP_PAA_KRAV.value,
    ):
        adj_tx = await _post_manual_tx(
            db,
            company,
            journal_id="MVAJ",
            tx_date=date(2026, 1, 20),
            lines=[
                ("6800", Decimal("4000.00"), ZERO, "1", Decimal("1000.00"), ZERO),
                (INPUT_VAT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
                ("1920", ZERO, Decimal("5000.00"), None, None, None),
            ],
        )
        adj_tx.lines[0].vat_specification = spec_val
    await db.flush()

    summary = await mva_ekstra.compute_mva_kompensasjon(db, company=company, year=2026, period=1)
    by_code = {ln.mva_kode: ln.rounded_vat_kr for ln in summary.lines}
    assert by_code == {
        "1": Decimal("10000"),
        "86": Decimal("2000"),
        "88": Decimal("600"),
        "91": Decimal("1000"),
    }
    assert summary.kompensasjonsbelop_kr == Decimal("13600")

    # Validate XML against XSD and verify ZERO <spesifikasjon> elements on ordinary lines.
    schema = etree.XMLSchema(etree.parse(str(MVA_XSD)))
    doc = etree.fromstring(summary.xml.encode("utf-8"))
    schema.assertValid(doc)
    assert doc.xpath("//*[local-name()='spesifikasjon']") == []
    assert "<meldingskategori>kompensasjon</meldingskategori>" in summary.xml


# --- #19: summarize_assets_by_scope j:<building_id> & opening-only --------------


@pytest.mark.asyncio
async def test_19_summarize_assets_by_scope_building_j_and_opening_only_no_double_count(
    db: AsyncSession,
) -> None:
    """#19: Key closing saldi by row.key so j doesn't clobber h, and don't double-count openings."""
    company, _ = await _make_company(db, first_year=2026, vat_registered=True)

    building = FixedAsset(
        company_id=company.id,
        description="Kontorbygg",
        saldogruppe="h",
        account_number="1100",
        acquired_on=date(2026, 1, 10),
        cost=Decimal("1000000.00"),
    )
    db.add(building)
    await db.flush()

    inst_a = FixedAsset(
        company_id=company.id,
        description="Ventilasjon fløy A",
        saldogruppe="j",
        account_number="1160",
        building_id=building.id,
        acquired_on=date(2026, 2, 1),
        cost=Decimal("60000.00"),
    )
    inst_b = FixedAsset(
        company_id=company.id,
        description="Ventilasjon fløy B",
        saldogruppe="j",
        account_number="1160",
        building_id=building.id,
        acquired_on=date(2026, 2, 15),
        cost=Decimal("40000.00"),
    )
    # Zero-basis active group d asset with ONLY naering_name (ncode=None, knum=None) +
    # opening-only group d saldo: previously double-counted!
    zero_d = FixedAsset(
        company_id=company.id,
        description="Fullstendig tilskuddsfinansiert maskin",
        saldogruppe="d",
        account_number="1200",
        acquired_on=date(2026, 3, 1),
        cost=Decimal("10000.00"),
        grant=Decimal("10000.00"),
        grant_reduces_cost=True,
    )
    opening_d = FixedAssetOpening(
        company_id=company.id,
        year=2026,
        saldogruppe="d",
        account_number="1200",
        amount=Decimal("50000.00"),
    )
    db.add_all([inst_a, inst_b, zero_d, opening_d])
    await db.flush()

    await mva_ekstra.upsert_asset_scope_tag(
        db, company=company, asset_id=inst_a.id, kommune_number="0301", kommune_name="Oslo"
    )
    await mva_ekstra.upsert_asset_scope_tag(
        db, company=company, asset_id=inst_b.id, kommune_number="4601", kommune_name="Bergen"
    )
    await mva_ekstra.upsert_asset_scope_tag(
        db, company=company, asset_id=zero_d.id, naering_name="Jordbruk"
    )

    spec = await anlegg_saldo.specification(db, company=company, year=2026)
    expected_by_key = {r.key: r.closing for r in spec.saldi}
    summary = await mva_ekstra.summarize_assets_by_scope(db, company=company, year=2026)

    h_buckets = [b for b in summary.buckets if b.saldogruppe == "h"]
    j_buckets = [b for b in summary.buckets if b.saldogruppe == "j"]
    d_buckets = [b for b in summary.buckets if b.saldogruppe == "d"]

    assert len(h_buckets) == 1
    # Building h closing (960 000) is NOT overwritten by j:building.id (90 000)!
    assert h_buckets[0].estimated_tax_closing == expected_by_key[f"h:{building.id}"]
    assert h_buckets[0].estimated_tax_closing == Decimal("960000.00")

    j_by_kommune = {b.kommune_number: b.estimated_tax_closing for b in j_buckets}
    assert j_by_kommune == {"0301": Decimal("54000.00"), "4601": Decimal("36000.00")}
    assert sum(j_by_kommune.values(), ZERO) == expected_by_key[f"j:{building.id}"]

    # Opening-only group d saldo (40 000 after 20% dep) counted ONCE, not twice!
    assert sum((b.estimated_tax_closing for b in d_buckets), ZERO) == expected_by_key["d"]
    named_d = next(b for b in d_buckets if b.naering_name == "Jordbruk")
    untagged_d = next(b for b in d_buckets if b.naering_name is None)
    assert named_d.estimated_tax_closing == ZERO
    assert untagged_d.estimated_tax_closing == expected_by_key["d"]


# --- #20: Sales "0"/"0%" -> "6" when registered + unregistered reverse charge ---


@pytest.mark.asyncio
async def test_20_zero_sales_vat_code_and_unregistered_reverse_charge_refusal(
    db: AsyncSession,
) -> None:
    """#20: '0'/'0%' maps to '6' for VAT-registered sales; unregistered reverse-charge refused."""
    assert _normalize_sales_tax_code("0", vat_registered=True) == "6"
    assert _normalize_sales_tax_code("0%", vat_registered=True) == "6"
    assert _normalize_sales_tax_code("0", vat_registered=False) == "0"
    assert _normalize_sales_tax_code("0%", vat_registered=False) == "0"

    reg_company, _ = await _make_company(db, vat_registered=True)
    prod_res = await products_csv.import_products_csv(
        db,
        company=reg_company,
        raw_bytes=b"produktnummer;navn;pris;mva\nP-ZERO;Undervisning;1000;0%\n",
    )
    assert prod_res.created_count == 1
    sales_res = await sales_invoices.import_sales_invoices_spreadsheet(
        db,
        None,
        company=reg_company,
        raw_bytes=(
            b"fakturanr;kunde;fakturadato;beskrivelse;enhetspris;mva\n"
            b"F-0;Kunde AS;2026-02-01;Undervisning;1000;0%\n"
        ),
        mode="utkast",
        dry_run=False,
    )
    assert sales_res.created_count == 1
    doc = await db.get(SalesDocument, sales_res.invoices[0].document_id)
    assert doc is not None
    assert doc.lines[0].tax_code == "6"

    # Unregistered business importing deductible reverse-charge codes (81/83/86/88/91):
    # MUST be rejected naming the non-deductible equivalent (82/84/87/89/92), never coerced to 0!
    unreg_company, _ = await _make_company(db, vat_registered=False)
    rows = ["dato;leverandor;beskrivelse;netto;mva;status"]
    expected_pairs = [("81", "82"), ("83", "84"), ("86", "87"), ("88", "89"), ("91", "92")]
    for idx, (ded_code, _) in enumerate(expected_pairs, start=1):
        rows.append(f"2026-02-0{idx};Foreign SaaS;Service {ded_code};1000;{ded_code};betalt")
    # Valid non-deductible 87 and domestic 25% (1 -> 0) must still succeed.
    rows.append("2026-02-08;Foreign SaaS;Service 87;1000;87;betalt")
    rows.append("2026-02-09;Norsk AS;Kontor;1000;1;betalt")

    exp_res = await expenses.import_expenses_spreadsheet(
        db, company=unreg_company, raw_bytes="\n".join(rows).encode(), dry_run=True
    )
    assert exp_res.error_count == len(expected_pairs)
    assert exp_res.valid_count == 2
    for row_out, (ded_code, nonded_code) in zip(exp_res.rows[:5], expected_pairs, strict=True):
        assert row_out.status == "error"
        assert ded_code in row_out.message
        assert nonded_code in row_out.message
    assert exp_res.rows[5].tax_code == "87"
    assert exp_res.rows[6].tax_code == "0"


# --- #21: bilag_zip total_unpacked counts >25 MB & failing members --------------


def test_21_bilag_zip_total_unpacked_counts_oversized_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#21: Oversized members count toward MAX_ZIP_TOTAL_BYTES inside the chunk read loop."""
    monkeypatch.setattr(bilag_zip, "MAX_ATTACHMENT_BYTES", 150_000)
    monkeypatch.setattr(bilag_zip, "MAX_ZIP_TOTAL_BYTES", 350_000)

    # 4 members each expanding to 200 KB (> 150 KB cap) with spoofed header
    # file_size=140 KB (and data-descriptor flag 0x8, as in real streaming ZIPs)
    # so streaming hits MAX_ATTACHMENT_BYTES -> too_large_member=True on member 1
    # and exceeds MAX_ZIP_TOTAL_BYTES on member 2 (before our fix, total_unpacked
    # stayed 0 across all members!).
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(4):
            zf.writestr(f"bomb_{i}.pdf", b"%PDF-1.4\n" + (b"A" * 200_000))
    raw_bomb = buf.getvalue()
    orig_infolist = zipfile.ZipFile.infolist

    def _spoof_infolist(self: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
        infos = orig_infolist(self)
        for info in infos:
            info.file_size = 140_000
            info.flag_bits |= 0x8
        return infos

    monkeypatch.setattr(zipfile.ZipFile, "infolist", _spoof_infolist)
    with pytest.raises(InvalidMigrationDataError, match="100 MB"):
        bilag_zip._unpack_bilag_zip(raw_bomb)

    # Sanity check: valid ZIP within budget is NOT double-counted!
    monkeypatch.setattr(zipfile.ZipFile, "infolist", orig_infolist)
    ok_buf = io.BytesIO()
    with zipfile.ZipFile(ok_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ok1.pdf", b"%PDF-1.4\n" + (b"B" * 120_000))
        zf.writestr("ok2.pdf", b"%PDF-1.4\n" + (b"C" * 120_000))
    batch = bilag_zip._unpack_bilag_zip(ok_buf.getvalue())
    assert batch.processed_files == 2
    assert len(batch.members) == 2
    assert all(m.early_outcome is None for m in batch.members)


# --- #23: avvikling omvendtAvgiftsplikt quarterly filings -----------------------


@pytest.mark.asyncio
async def test_23_avvikling_omvendt_avgiftsplikt_requires_quarterly_filings(
    db: AsyncSession,
) -> None:
    """#23: Unregistered omvendtAvgiftsplikt company requires quarterly filings through end_day."""
    company, _ = await _make_company(db, vat_registered=False)
    company.vat_category = Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
    company.vat_period_type = "treMaaneder"
    company.wound_up_on = date(2026, 5, 15)
    await db.flush()

    st_none = await avvikling.get_liquidation_status(db, company=company, today=date(2026, 6, 1))
    assert st_none.auto_final_mva_done is False

    # Close Q1 only -> Q2 (Apr-Jun, starts 2026-04-01 <= 2026-05-15) still open -> False!
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        status=FilingStatus.SENDT,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
    )
    st_q1 = await avvikling.get_liquidation_status(db, company=company, today=date(2026, 6, 1))
    assert st_q1.auto_final_mva_done is False

    # Close Q2 as well -> all quarterly filings through wound_up_on closed -> True!
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=2,
        status=FilingStatus.SENDT,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
    )
    st_q12 = await avvikling.get_liquidation_status(db, company=company, today=date(2026, 6, 1))
    assert st_q12.auto_final_mva_done is True

    # Ordinary unregistered company (alminnelig) still auto-marks final_mva_done=True.
    plain_unreg, _ = await _make_company(db, vat_registered=False)
    st_plain = await avvikling.get_liquidation_status(
        db, company=plain_unreg, today=date(2026, 6, 1)
    )
    assert st_plain.auto_final_mva_done is True


# --- #46: sales_invoices per-invoice commit & cancel safety ---------------------


@pytest.mark.asyncio
async def test_46_sales_invoices_utstedt_commits_per_invoice_and_protects_committed_blobs(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#46: mode='utstedt' commits per invoice (releasing locks) and keeps committed PDFs."""
    storage = LocalDocumentStorage(tmp_path / "sales-w15")
    company, user = await _make_company(db, vat_registered=True)
    cid = company.id
    uid = user.id
    await db.commit()

    locks_at_issue_start: list[bool] = []
    orig_issue = faktura_service.issue

    async def _spy_issue(session: AsyncSession, *args: Any, **kwargs: Any) -> SalesDocument:
        locks_at_issue_start.append(has_active_tx_locks(session))
        return await orig_issue(session, *args, **kwargs)

    monkeypatch.setattr(faktura_service, "issue", _spy_issue)
    csv_two = (
        "fakturanr;kunde;orgnr;adresse;postnr;poststed;fakturadato;beskrivelse;enhetspris;mva\n"
        f"S-1;Kunde A AS;{CUST_ORGNR};Gate 1;0155;Oslo;2026-02-01;Tjeneste;1000;25%\n"
        f"S-2;Kunde B AS;{SUPP_ORGNR};Gate 2;0155;Oslo;2026-02-02;Tjeneste;2000;25%\n"
    ).encode()
    res = await sales_invoices.import_sales_invoices_spreadsheet(
        db,
        storage,
        company=company,
        raw_bytes=csv_two,
        mode="utstedt",
        created_by_user_id=user.id,
        today=date(2026, 2, 10),
    )
    assert res.issued_count == 2
    # Both invoice #1 and invoice #2 started with ZERO carried-over locks from earlier invoices!
    assert locks_at_issue_start == [False, False]
    assert len(_count_files(tmp_path / "sales-w15")) == 2

    # CancelledError during register_payment on invoice #2 (after PDF uploaded in savepoint)
    # MUST keep invoice #1's committed PDF and delete invoice #2's uncommitted PDF!
    monkeypatch.setattr(faktura_service, "issue", orig_issue)
    orig_reg_pay = faktura_payments.register_payment
    pay_calls = 0

    async def _cancel_second_pay(*args: Any, **kwargs: Any) -> Any:
        nonlocal pay_calls
        pay_calls += 1
        if pay_calls == 2:
            raise asyncio.CancelledError("cancel before commit of invoice #2")
        return await orig_reg_pay(*args, **kwargs)

    monkeypatch.setattr(faktura_payments, "register_payment", _cancel_second_pay)
    csv_cancel = (
        "fakturanr;kunde;orgnr;adresse;postnr;poststed;fakturadato;betalt_dato;beskrivelse;"
        "enhetspris;mva\n"
        f"S-3;Kunde A AS;{CUST_ORGNR};Gate 1;0155;Oslo;2026-02-03;2026-02-04;Tjeneste;1000;25%\n"
        f"S-4;Kunde B AS;{SUPP_ORGNR};Gate 2;0155;Oslo;2026-02-03;2026-02-04;Tjeneste;2000;25%\n"
    ).encode()
    with pytest.raises(asyncio.CancelledError):
        await sales_invoices.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company,
            raw_bytes=csv_cancel,
            mode="utstedt",
            register_payments=True,
            created_by_user_id=user.id,
            today=date(2026, 2, 10),
        )
    # 2 earlier + 1 committed (S-3) = 3 blobs; S-4's uncommitted PDF was cleaned up!
    blobs = _count_files(tmp_path / "sales-w15")
    att_rows = list(await db.scalars(select(Attachment).where(Attachment.company_id == cid)))
    assert len(blobs) == 3
    assert len(att_rows) == 3

    # CancelledError arriving DURING db.commit() finishes commit via run_uninterruptible
    # and MUST NOT delete the just-committed PDF blob!
    await db.refresh(company)
    monkeypatch.setattr(faktura_payments, "register_payment", orig_reg_pay)
    orig_commit = db.commit
    commit_started = asyncio.Event()
    allow_commit = asyncio.Event()

    async def _slow_commit() -> None:
        # Only intercept the post-issue commit (after S-5's PDF is uploaded),
        # not the earlier read-only release_db_before_io commit during prefetch.
        if len(_count_files(tmp_path / "sales-w15")) == 4:
            commit_started.set()
            await allow_commit.wait()
        await orig_commit()

    monkeypatch.setattr(db, "commit", _slow_commit)
    csv_commit_cancel = (
        "fakturanr;kunde;orgnr;adresse;postnr;poststed;fakturadato;beskrivelse;enhetspris;mva\n"
        f"S-5;Kunde A AS;{CUST_ORGNR};Gate 1;0155;Oslo;2026-02-05;Tjeneste;1500;25%\n"
    ).encode()
    task = asyncio.create_task(
        sales_invoices.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company,
            raw_bytes=csv_commit_cancel,
            mode="utstedt",
            created_by_user_id=uid,
            today=date(2026, 2, 10),
        )
    )
    await commit_started.wait()
    task.cancel()
    await asyncio.sleep(0)
    allow_commit.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(db, "commit", orig_commit)
    # S-5 committed before CancelledError propagated -> 4 blobs and 4 Attachment rows!
    assert len(_count_files(tmp_path / "sales-w15")) == 4
    att_rows_after = list(await db.scalars(select(Attachment).where(Attachment.company_id == cid)))
    assert len(att_rows_after) == 4


# --- #49: Race-safe journal/2711 creation & inactive 2711 guard -----------------


@pytest.mark.asyncio
async def test_49_race_safe_bilag_journal_and_2711_creation_plus_inactive_guard(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#49: Race-safe BILAG/2711 creation on IntegrityError/DuplicateAccountError; inactive 2711."""
    company, user = await _make_company(db, vat_registered=True)

    # 1) Simulate concurrent BILAG journal creation race.
    existing_j = Journal(
        company_id=company.id,
        journal_id=skatt_common.BILAG_JOURNAL_ID,
        description=skatt_common.BILAG_JOURNAL_DESCRIPTION,
        journal_type=skatt_common.BILAG_JOURNAL_TYPE,
    )
    db.add(existing_j)
    await db.flush()
    orig_scalar = db.scalar
    first_miss = True

    async def _miss_once(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal first_miss
        if first_miss and "journal" in str(stmt).lower():
            first_miss = False
            return None
        return await orig_scalar(stmt, *args, **kwargs)

    monkeypatch.setattr(db, "scalar", _miss_once)
    j = await skatt_common.ensure_bilag_journal(db, company)
    assert j.id == existing_j.id
    monkeypatch.setattr(db, "scalar", orig_scalar)

    # 2) Simulate concurrent 2711 DuplicateAccountError race.
    acct_2711 = await skatt_common.ensure_import_vat_account(db, company)
    first_2711_miss = True

    async def _miss_2711_once(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal first_2711_miss
        if first_2711_miss and "account" in str(stmt).lower():
            first_2711_miss = False
            return None
        return await orig_scalar(stmt, *args, **kwargs)

    async def _dup_create(*args: Any, **kwargs: Any) -> Account:
        raise DuplicateAccountError("konto 2711 finnes allerede")

    monkeypatch.setattr(db, "scalar", _miss_2711_once)
    monkeypatch.setattr(kontoplan, "create_account", _dup_create)
    recovered = await skatt_common.ensure_import_vat_account(db, company)
    assert recovered.id == acct_2711.id
    monkeypatch.setattr(db, "scalar", orig_scalar)

    # 3) Deactivated 2711 is refused by both ensure_import_vat_account and toll_booking.
    acct_2711.is_active = False
    await db.flush()
    with pytest.raises(InactiveAccountError, match="2711"):
        await skatt_common.ensure_import_vat_account(db, company)

    decl = await toll_crud.create_declaration(
        db,
        company=company,
        declaration_number="TOL-W15-2711",
        declaration_date=date(2026, 2, 5),
        supplier_name="Global Co",
        customs_value_nok=Decimal("10000.00"),
        mva_code="81",
        created_by_user_id=user.id,
    )
    with pytest.raises(InactiveAccountError, match="2711"):
        await toll_booking.book_declaration(db, company=company, declaration_id=decl.id)


# --- #63: fiskeri blocks 1500/2400 on deductions --------------------------------


@pytest.mark.asyncio
async def test_63_fiskeri_blocks_1500_2400_on_deductions(db: AsyncSession) -> None:
    """#63: Fishing settlement deductions refuse 1500/2400 while bank payout still allows them."""
    company, user = await _make_company(db, vat_registered=True)
    party = await party_service.create_party(
        db, company=company, party_type=PartyType.KUNDE, name="Norges Råfisklag", orgnr=CUST_ORGNR
    )
    for blocked_acct in ("1500", "2400"):
        ded = [
            fiskeri.FishingDeductionInput(
                kind="annet",
                label="Ulovlig reskontrotrekk",
                amount=Decimal("500.00"),
                account_number=blocked_acct,
            )
        ]
        with pytest.raises(InvalidFishingSettlementError, match="kan ikke velges her"):
            await fiskeri.preview_fishing_settlement(
                db,
                company=company,
                settlement_date=date(2026, 2, 10),
                sales_org_name="Norges Råfisklag",
                gross_catch_ex_vat=Decimal("10000.00"),
                deductions=ded,
            )
        with pytest.raises(InvalidFishingSettlementError, match="kan ikke velges her"):
            await fiskeri.book_fishing_settlement(
                db,
                company=company,
                settlement_date=date(2026, 2, 10),
                sales_org_name="Norges Råfisklag",
                gross_catch_ex_vat=Decimal("10000.00"),
                deductions=ded,
                party_pk=party.id,
                created_by_user_id=user.id,
            )

    # Bank payout to 1500 with party_pk still succeeds.
    _, tx, _ = await fiskeri.book_fishing_settlement(
        db,
        company=company,
        settlement_date=date(2026, 2, 10),
        sales_org_name="Norges Råfisklag",
        gross_catch_ex_vat=Decimal("10000.00"),
        bank_account_number="1500",
        party_pk=party.id,
        created_by_user_id=user.id,
    )
    assert tx.id > 0


# --- #64: Exact VARCHAR limits & invoice_language in sales_invoices & parties ---


@pytest.mark.asyncio
async def test_64_varchar_limits_and_invoice_language_validation(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#64: Enforce 16/128/255/64 limits & invoice_language in dry-run/live; catch FakturaError."""
    company, _ = await _make_company(db, vat_registered=True)

    # 1) sales_invoices: postal_code > 16, city > 128, delivery_place > 255 in dry-run & live.
    sales_csv = (
        "fakturanr;kunde;postnr;poststed;leveringssted;fakturadato;beskrivelse;enhetspris;mva\n"
        f"L-1;Kunde 1;{'1' * 17};Oslo;Oslo;2026-02-01;Tjeneste;1000;25%\n"
        f"L-2;Kunde 2;0155;{'B' * 129};Oslo;2026-02-01;Tjeneste;1000;25%\n"
        f"L-3;Kunde 3;0155;Oslo;{'D' * 256};2026-02-01;Tjeneste;1000;25%\n"
        "L-4;Gyldig Kunde;0155;Oslo;Oslo;2026-02-01;Tjeneste;1000;25%\n"
    ).encode()
    for is_dry in (True, False):
        res = await sales_invoices.import_sales_invoices_spreadsheet(
            db, None, company=company, raw_bytes=sales_csv, mode="utkast", dry_run=is_dry
        )
        assert res.error_count == 3
        assert res.valid_count == 1
        assert "16 tegn" in res.invoices[0].message
        assert "128 tegn" in res.invoices[1].message
        assert "255 tegn" in res.invoices[2].message

    # 2) parties_csv: party_id>64, name>255, address>255, postal_code>16, city>128, bad language.
    parties_data = (
        "kundenr;navn;adresse;postnr;poststed;sprak\n"
        f"{'P' * 65};Kunde 1;Gate 1;0155;Oslo;nb\n"
        f"K2;{'N' * 256};Gate 1;0155;Oslo;nb\n"
        f"K3;Kunde 3;{'A' * 256};0155;Oslo;nb\n"
        f"K4;Kunde 4;Gate 1;{'1' * 17};Oslo;nb\n"
        f"K5;Kunde 5;Gate 1;0155;{'C' * 129};nb\n"
        "K6;Kunde 6;Gate 1;0155;Oslo;de\n"
        "K7;Gyldig Kunde;Gate 1;0155;Oslo;EN\n"
    ).encode()
    dry_p = await parties_csv.import_parties_csv(
        db, company=company, raw_bytes=parties_data, dry_run=True
    )
    live_p = await parties_csv.import_parties_csv(
        db, company=company, raw_bytes=parties_data, dry_run=False
    )
    assert dry_p.error_count == 6
    assert live_p.error_count == 6
    assert dry_p.valid_rows == 1
    assert live_p.created_count == 1
    assert [r.message for r in dry_p.rows[:6]] == [r.message for r in live_p.rows[:6]]
    assert "fakturaspråk" in live_p.rows[5].message

    # Verify live catch of FakturaError (InvalidLanguageError) preserves the real error message.
    async def _raise_lang(*args: Any, **kwargs: Any) -> Party:
        raise InvalidLanguageError("støttede fakturaspråk er 'nb' (norsk) og 'en' (engelsk)")

    monkeypatch.setattr(party_service, "create_party", _raise_lang)
    err_p = await parties_csv.import_parties_csv(
        db, company=company, raw_bytes=b"navn\nFakturaErr AS\n", dry_run=False
    )
    assert err_p.error_count == 1
    assert "fakturaspråk" in err_p.rows[0].message


# --- #65: Bounded CSV parsing & InvalidSaftFileError propagation ----------------


@pytest.mark.asyncio
async def test_65_bounded_csv_rows_and_xlsx_error_propagation(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#65: Enforce max_rows inside CSV parsing and re-raise InvalidSaftFileError from xlsx."""
    company, _ = await _make_company(db, vat_registered=True)

    monkeypatch.setattr(toll_csv_zip, "MAX_MIGRATION_ROWS", 3)
    toll_bomb = (
        "deklarasjonsnummer;dato;leverandor;tollverdi;mva_kode\n"
        + "\n".join(f"D-{i};2026-02-01;Lev;1000;81" for i in range(10))
    ).encode()
    with pytest.raises(InvalidMigrationDataError, match="flere enn 3 rader"):
        toll_csv_zip._parse_tolletaten_csv(toll_bomb, default_mva_code="81")

    monkeypatch.setattr(expenses, "MAX_SPREADSHEET_ROWS", 3)
    exp_bomb = (
        "dato;leverandor;beskrivelse;belop\n" + "\n".join("2026-02-01;A;B;100" for _ in range(30))
    ).encode()
    with pytest.raises(InvalidMigrationDataError, match="flere enn 3 rader"):
        await expenses.import_expenses_spreadsheet(
            db, company=company, raw_bytes=exp_bomb, dry_run=True
        )

    monkeypatch.setattr(sales_invoices, "MAX_SPREADSHEET_ROWS", 3)
    sales_bomb = (
        "fakturanr;kunde;fakturadato;enhetspris\n"
        + "\n".join(f"I-{i};Kunde;2026-02-01;100" for i in range(30))
    ).encode()
    with pytest.raises(InvalidMigrationDataError, match="flere enn 3 rader"):
        await sales_invoices.import_sales_invoices_spreadsheet(
            db, None, company=company, raw_bytes=sales_bomb, dry_run=True
        )

    # DTD-bearing .xlsx must raise InvalidMigrationDataError with real cause,
    # NOT return ([], []).
    dtd_xlsx_buf = io.BytesIO()
    with zipfile.ZipFile(dtd_xlsx_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<!DOCTYPE foo><workbook/>")
    with pytest.raises(InvalidMigrationDataError) as exc_info:
        skatt_common.parse_tabular_rows(dtd_xlsx_buf.getvalue())
    assert str(exc_info.value)


# --- #90: Concurrent upsert races in avvikling & mva_ekstra ---------------------


@pytest.mark.asyncio
async def test_90_concurrent_upsert_liquidation_case_and_asset_scope_tag(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#90: Parent FOR UPDATE + savepoint IntegrityError recovery on concurrent upserts."""
    company, _ = await _make_company(db, vat_registered=True)
    asset = FixedAsset(
        company_id=company.id,
        description="Server",
        saldogruppe="a",
        account_number="1280",
        acquired_on=date(2026, 1, 10),
        cost=Decimal("25000.00"),
    )
    db.add(asset)
    await db.flush()

    # Pre-seed LiquidationCase and simulate stale initial SELECT -> IntegrityError -> retry.
    db.add(LiquidationCase(company_id=company.id, dissolution_decision_date=date(2026, 4, 1)))
    await db.flush()
    orig_scalar = db.scalar
    miss_case = True

    async def _miss_case_once(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal miss_case
        if miss_case and "liquidation_case" in str(stmt).lower():
            miss_case = False
            return None
        return await orig_scalar(stmt, *args, **kwargs)

    sqls = _sql_capture(db)
    monkeypatch.setattr(db, "scalar", _miss_case_once)
    view = await avvikling.upsert_liquidation_case(
        db,
        company=company,
        dissolution_decision_date=date(2026, 4, 10),
        board_resolution_done=True,
        notes="Updated after race",
    )
    monkeypatch.setattr(db, "scalar", orig_scalar)
    assert view.dissolution_decision_date == date(2026, 4, 10)
    assert view.board_resolution_done is True
    assert view.notes == "Updated after race"
    assert any("FROM company" in s for s in sqls)

    # Pre-seed FixedAssetScopeTag and simulate race -> IntegrityError -> savepoint retry updates!
    db.add(FixedAssetScopeTag(company_id=company.id, asset_id=asset.id, kommune_number="0301"))
    await db.flush()
    miss_tag = True

    async def _miss_tag_once(stmt: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal miss_tag
        if miss_tag and "fixed_asset_scope_tag" in str(stmt).lower():
            miss_tag = False
            return None
        return await orig_scalar(stmt, *args, **kwargs)

    orig_flush = db.flush
    fail_once = True

    async def _raise_once_in_sp(*args: Any, **kwargs: Any) -> None:
        nonlocal fail_once
        if fail_once and db.in_nested_transaction():
            fail_once = False
            raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
        await orig_flush(*args, **kwargs)

    monkeypatch.setattr(db, "scalar", _miss_tag_once)
    monkeypatch.setattr(db, "flush", _raise_once_in_sp)
    tag_view = await mva_ekstra.upsert_asset_scope_tag(
        db, company=company, asset_id=asset.id, kommune_number="4601", kommune_name="Bergen"
    )
    monkeypatch.setattr(db, "scalar", orig_scalar)
    monkeypatch.setattr(db, "flush", orig_flush)
    assert tag_view.kommune_number == "4601"
    assert tag_view.kommune_name == "Bergen"


# --- #96: Proportional VAT sub-øre bypass & 1500/2400 require party -------------


@pytest.mark.asyncio
async def test_96_proportional_vat_sub_ore_bypass_and_party_required_on_1500_2400(
    db: AsyncSession,
) -> None:
    """#96: 0.01 kr deductible_net still requires VAT registration; 1500/2400 require party_pk."""
    unreg, _ = await _make_company(db, vat_registered=False)
    with pytest.raises(NotVatRegisteredError):
        await mva_ekstra.book_proportional_vat(
            db,
            company=unreg,
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("0.01"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("100"),
            cost_account_number="6300",
        )

    reg, _ = await _make_company(db, vat_registered=True)
    for subledger_acct in ("2400", "1500"):
        with pytest.raises(InvalidProportionalVatError, match="krever at motpart oppgis"):
            await mva_ekstra.book_proportional_vat(
                db,
                company=reg,
                occurred_on=date(2026, 2, 1),
                gross_amount=Decimal("1250.00"),
                vat_rate_percent=Decimal("25"),
                deductible_percent=Decimal("50"),
                cost_account_number="6300",
                contra_account_number=subledger_acct,
                party_pk=None,
            )

    party = await party_service.create_party(
        db, company=reg, party_type=PartyType.KUNDE, name="Motpart AS", orgnr=CUST_ORGNR
    )
    _, tx = await mva_ekstra.book_proportional_vat(
        db,
        company=reg,
        occurred_on=date(2026, 2, 1),
        gross_amount=Decimal("1250.00"),
        vat_rate_percent=Decimal("25"),
        deductible_percent=Decimal("50"),
        cost_account_number="6300",
        contra_account_number="1500",
        party_pk=party.id,
    )
    acct_1500_id = await db.scalar(
        select(Account.id).where(Account.company_id == reg.id, Account.account_number == "1500")
    )
    contra_line = next(ln for ln in tx.lines if ln.account_id == acct_1500_id)
    assert contra_line.party_id == party.id


# --- #97: Multi-row invoice conflicts & non-AS RF-1086 not_applicable -----------


@pytest.mark.asyncio
async def test_97_sales_multi_row_conflicts_and_yearend_non_as_rf1086(
    db: AsyncSession,
) -> None:
    """#97: Reject conflicting currency/date/orgnr/rate in multi-row groups; RF-1086 AS/ASA only."""
    company, _ = await _make_company(db, vat_registered=True)

    conflict_csv = (
        "fakturanr;kunde;orgnr;fakturadato;forfallsdato;valuta;valutakurs;betalt_dato;"
        "beskrivelse;enhetspris;mva\n"
        # 1) Mixed currency EUR vs NOK
        f"C-CCY;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;EUR;11.50;;Linje 1;100;52\n"
        f"C-CCY;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;NOK;;;Linje 2;1000;25%\n"
        # 2) Mixed invoice_date
        f"C-DATE;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;NOK;;;Linje 1;100;25%\n"
        f"C-DATE;Kunde A;{CUST_ORGNR};2026-02-05;2026-02-15;NOK;;;Linje 2;100;25%\n"
        # 3) Mixed orgnr
        f"C-ORG;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;NOK;;;Linje 1;100;25%\n"
        f"C-ORG;Kunde A;{SUPP_ORGNR};2026-02-01;2026-02-15;NOK;;;Linje 2;100;25%\n"
        # 4) Mixed exchange_rate
        f"C-FX;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;EUR;11.50;;Linje 1;100;52\n"
        f"C-FX;Kunde A;{CUST_ORGNR};2026-02-01;2026-02-15;EUR;12.00;;Linje 2;200;52\n"
        # 5) Equivalent formatting across rows -> MUST succeed!
        f"OK-MULTI;Kunde A;NO {CUST_ORGNR} MVA;2026-02-01;2026-02-15;EUR;11,50;;Linje 1;100;52\n"
        f"OK-MULTI;Kunde A;{CUST_ORGNR};01.02.2026;;eur;11.50;;Linje 2;200;52\n"
    ).encode()
    res = await sales_invoices.import_sales_invoices_spreadsheet(
        db, None, company=company, raw_bytes=conflict_csv, mode="utkast", dry_run=True
    )
    assert res.error_count == 4
    assert res.valid_count == 1
    by_ref = {inv.invoice_ref: inv for inv in res.invoices}
    assert "ulike valutaer" in by_ref["C-CCY"].message
    assert "ulike fakturadatoer" in by_ref["C-DATE"].message
    assert "ulike organisasjonsnumre" in by_ref["C-ORG"].message
    assert "ulike valutakurser" in by_ref["C-FX"].message
    assert by_ref["OK-MULTI"].status == "preview"

    # _avvikling_yearend: non-AS/non-ASA forms mark rf1086 not_applicable.
    for non_as_form in ("ANS", "DA", "FLI", "STI", "SA", "NUF", "ENK"):
        company.organisation_form = non_as_form
        await db.flush()
        ye = await avvikling.standalone_yearend_status(db, company=company, year=2026)
        rf_step = next(s for s in ye.steps if s.key == "rf1086")
        assert rf_step.status == "not_applicable", (
            f"{non_as_form} should mark rf1086 not_applicable"
        )

    for as_form in ("AS", "ASA"):
        company.organisation_form = as_form
        await db.flush()
        ye = await avvikling.standalone_yearend_status(db, company=company, year=2026)
        rf_step = next(s for s in ye.steps if s.key == "rf1086")
        assert rf_step.status == "pending"


# --- #98: toll/followup excludes omvendtAvgiftsplikt in non-split check ---------


@pytest.mark.asyncio
async def test_98_toll_followup_excludes_omvendt_avgiftsplikt_in_non_split(
    db: AsyncSession,
) -> None:
    """#98: Closed Q1 omvendtAvgiftsplikt filing must not mark Q1 customs declaration filed."""
    company, user = await _make_company(db, vat_registered=True)
    decl = await toll_crud.create_declaration(
        db,
        company=company,
        declaration_number="TOL-W15-OMVENDT",
        declaration_date=date(2026, 2, 15),
        supplier_name="Foreign Supplier",
        customs_value_nok=Decimal("10000.00"),
        mva_code="81",
        created_by_user_id=user.id,
    )
    # Close Q1 omvendtAvgiftsplikt (historical filing before mid-year VAT registration).
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        status=FilingStatus.SENDT,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
    )
    fu_before = await toll_followup.follow_ups(db, company=company, rows=[decl])
    assert fu_before[decl.id].vat_return_filed is False

    # Close T1 alminnelig -> now the ordinary VAT return covering 2026-02-15 IS filed!
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        status=FilingStatus.SENDT,
        category=Meldingskategori.ALMINNELIG.value,
    )
    fu_after = await toll_followup.follow_ups(db, company=company, rows=[decl])
    assert fu_after[decl.id].vat_return_filed is True
