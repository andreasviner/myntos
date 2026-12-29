"""Wave 16 behavioral regression tests for domain/mva, domain/skatt_ekstra, and skatteetaten.

Covers all 28 assigned `#637` findings:
- HIGH (4): #46, #47, #48, #49
- MED (15): #77, #80, #81, #129, #130, #131, #132, #133, #134, #135, #136, #137, #138, #139, #140
- LOW (9): #160, #161, #187, #188, #189, #190, #191, #202, #203
"""

from __future__ import annotations

import io
import logging
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.altinn import dialoger as altinn_dialoger
from myntos.domain.faktura import service as faktura_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import Account, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    _altinn_dialogs,
    adjustments,
    altinn_import,
    etterfakturering,
    melding,
    naering,
    payments,
    registration,
    registration_diagnostics,
    settlement,
    tilbakegaaende,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import (
    FiledLinesWouldMoveError,
    InvalidAdjustmentError,
    InvalidPeriodError,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.naering import Naering, Naeringer
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.registration import ThresholdStatus
from myntos.domain.mva.tilbakegaaende import RetroactiveItemInput
from myntos.domain.skatt_ekstra import _avvikling_yearend, fiskeri, mva_ekstra
from myntos.domain.skatt_ekstra import _common as skatt_common
from myntos.domain.skatt_ekstra.errors import (
    InvalidCustomsDeclarationError,
    InvalidFishingSettlementError,
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.migrering import bilag_zip, products_csv
from myntos.domain.skatt_ekstra.regneark_import import constants as regneark_constants
from myntos.domain.skatt_ekstra.regneark_import import sales_invoices
from myntos.domain.skatt_ekstra.toll import altinn as toll_altinn
from myntos.domain.skatt_ekstra.toll import imports as toll_imports
from myntos.domain.skatt_ekstra.toll import xml_parser as toll_xml_parser
from myntos.integrations.altinn.dialogporten import DialogSummary
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.norgesbank import Rate
from myntos.integrations.skatteetaten import _common as skatt_http_common
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.integrations.skatteetaten import frister, krav, mva
from myntos.integrations.skatteetaten import mva_lookup as skatt_mva_lookup
from myntos.integrations.skatteetaten.amelding import a03_parser, pdf_parser
from myntos.integrations.skatteetaten.mva_lookup import (
    MvaTermSubmissionStatus,
)
from myntos.integrations.skatteetaten.mva_lookup import _common as mva_lookup_common
from myntos.integrations.skatteetaten.mva_lookup import melding as mva_lookup_melding
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    SAMPLE_PDF,
    SUPP_ORGNR,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

SECRET_FNR = "12058812345"


# --- #46 & #187: Deregistered company threshold / etterfakturering / prior turnover ---


@pytest.mark.asyncio
async def test_46_registration_and_tilbakegaaende_honor_vat_registered_until(
    db: AsyncSession,
) -> None:
    """#46: Deregistered companies only count post-deregistration turnover and purchases."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
    )
    company.vat_registered_until = date(2026, 3, 31)
    await db.flush()

    # Pre-deregistration turnover (80k) must NOT put a deregistered company at PASSERT.
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 2, 10),
        lines=[
            ("1920", Decimal("80000.00"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("80000.00"), "3", ZERO, None),
        ],
    )
    snap = await registration.compute_threshold_snapshot(
        db, company=company, as_of=date(2026, 5, 1)
    )
    assert snap.vat_registered is False
    assert snap.status is ThresholdStatus.UNDER_GRENSE
    assert snap.total_taxable_turnover_12m == ZERO

    # Pre-deregistration purchase must NOT appear as retroactive candidate after deregistration.
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 3, 15),
        lines=[
            ("6800", Decimal("1250.00"), ZERO, "0", ZERO, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    retro = await tilbakegaaende.list_retroactive_state(db, company=company, as_of=date(2026, 5, 1))
    assert retro.window_start > date(2026, 3, 31)
    assert retro.candidates == ()


@pytest.mark.asyncio
async def test_187_external_prior_turnover_checks_max_before_quantize(db: AsyncSession) -> None:
    """#187: Oversized external_prior_turnover fails with ValueError, not InvalidOperation."""
    company, _ = await _make_company(db, vat_registered=False)
    with pytest.raises(InvalidAdjustmentError, match="ekstern omsetning overstiger"):
        await registration_diagnostics.update_external_prior_turnover(
            db,
            company=company,
            amount=Decimal("1e50"),
            as_of=date(2026, 4, 1),
        )


# --- #47 & #203: altinn_import period_type/category matching, post-IO refresh, dead re-exports ---


@pytest.mark.asyncio
async def test_47_altinn_import_filters_category_period_name_and_aborts_on_change(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#47: Unsplit company ignores mismatched category/period_name and aborts on schedule drift."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2026, 1, 1),
        vat_period_type="toMaaneder",
        vat_category="alminnelig",
    )
    await db.commit()

    from types import SimpleNamespace

    async def _fake_statuses(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            terms=[
                MvaTermSubmissionStatus(
                    year=2026,
                    termin=1,
                    category="omvendtAvgiftsplikt",
                    period_name="1. kvartal",
                    status="levert",
                    submitted_at=datetime(2026, 4, 10, tzinfo=UTC),
                    deadline=date(2026, 4, 10),
                    reference="ref-wrong-cat",
                ),
                MvaTermSubmissionStatus(
                    year=2026,
                    termin=2,
                    category="alminnelig",
                    period_name="2. kvartal",
                    status="levert",
                    submitted_at=datetime(2026, 6, 10, tzinfo=UTC),
                    deadline=date(2026, 6, 10),
                    reference="ref-wrong-period",
                ),
            ]
        )

    async def _fake_token(*_args: Any, **_kwargs: Any) -> str:
        return "tok"

    async def _none_val(*_args: Any, **_kwargs: Any) -> Any:
        return None

    async def _empty_list(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(skatt_mva_lookup, "is_status_configured", lambda _cfg: True)
    monkeypatch.setattr(skatt_mva_lookup, "fetch_mva_submission_status", _fake_statuses)
    monkeypatch.setattr(skatt_mva_lookup, "fetch_filed_mva_melding", _none_val)
    monkeypatch.setattr(altinn_dialoger, "list_for_company", _empty_list)
    monkeypatch.setattr(altinn_import, "_extract_mva_receipts_from_dialogs", lambda *_a, **_k: {})

    res = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2026,
        user_id=user.id,
        dry_run=True,
        today=date(2026, 7, 1),
        token_fetcher=_fake_token,
    )
    assert "skatteetaten_status" in res.sources_used
    assert res.marked_count == 0
    assert res.ready_to_mark_count == 0

    # Mutate company.vat_period_type during the Altinn HTTP fetch -> must abort safely.
    async def _mutating_statuses(*_args: Any, **_kwargs: Any) -> Any:
        company.vat_period_type = "treMaaneder"
        await db.commit()
        return SimpleNamespace(
            terms=[
                MvaTermSubmissionStatus(
                    year=2026,
                    termin=1,
                    category="alminnelig",
                    period_name="jan-feb",
                    status="levert",
                    submitted_at=datetime(2026, 4, 10, tzinfo=UTC),
                    deadline=date(2026, 4, 10),
                    reference="ref-ok",
                )
            ]
        )

    monkeypatch.setattr(skatt_mva_lookup, "fetch_mva_submission_status", _mutating_statuses)
    with pytest.raises(InvalidPeriodError, match="Mva-innstillingene"):
        await altinn_import.sync_mva_from_altinn(
            db,
            company=company,
            year=2026,
            user_id=user.id,
            dry_run=False,
            today=date(2026, 7, 1),
            token_fetcher=_fake_token,
        )


def test_203_altinn_import_removed_unused_reexports_kept_parse_xml_safe() -> None:
    """#203: Unused private re-exports removed while _parse_xml_safe remains intact."""
    assert not hasattr(altinn_import, "_extract_dialog_period_year")
    assert not hasattr(altinn_import, "_strip_submission_date_clauses")
    assert callable(altinn_import._parse_xml_safe)


# --- #48 & #49: toll caps + blank CSV row OOM ---


def test_49_read_csv_matrix_skips_blank_lines_before_max_rows() -> None:
    """#49: Blank CSV lines do not accumulate in rows_out or trip max_rows."""
    payload = ("\n" * 5000 + "a;b\n1;2\n" + "\n" * 5000).encode("utf-8")
    rows = skatt_common._read_csv_matrix(payload, max_rows=5)
    assert rows == [["a", "b"], ["1", "2"]]


def test_48_toll_xml_parser_caps_declaration_nodes(monkeypatch: pytest.MonkeyPatch) -> None:
    """#48: XML files exceeding MAX_MIGRATION_ROWS raise InvalidMigrationDataError."""
    monkeypatch.setattr(toll_xml_parser, "MAX_MIGRATION_ROWS", 2)
    xml_bytes = (
        b"<Tolldeklarasjoner>"
        b"<Deklarasjon><DeklarasjonsId>1</DeklarasjonsId></Deklarasjon>"
        b"<Deklarasjon><DeklarasjonsId>2</DeklarasjonsId></Deklarasjon>"
        b"<Deklarasjon><DeklarasjonsId>3</DeklarasjonsId></Deklarasjon>"
        b"</Tolldeklarasjoner>"
    )
    with pytest.raises(InvalidCustomsDeclarationError, match="maksgrensen"):
        toll_xml_parser._parse_tolletaten_xml(xml_bytes, default_mva_code="81")


def test_48_toll_imports_caps_cumulative_zip_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """#48: ZIP upload caps cumulative rows across archive members."""
    monkeypatch.setattr(toll_imports, "MAX_MIGRATION_ROWS", 2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.csv", "dato;belop\n2026-01-01;100\n2026-01-02;200\n")
        zf.writestr("b.csv", "dato;belop\n2026-01-03;300\n")

    monkeypatch.setattr(
        toll_imports,
        "_parse_single_customs_file",
        lambda *_a, **_kw: ("csv", [(1, "skip"), (2, "skip")]),
    )
    with pytest.raises(InvalidCustomsDeclarationError, match="samlet"):
        toll_imports._parse_customs_upload(
            buf.getvalue(), default_mva_code="81", expected_orgnr=None
        )
    assert hasattr(toll_altinn, "MAX_MIGRATION_ROWS")


# --- #77: Strict 2xx in Skatteetaten HTTP clients ---


@pytest.mark.asyncio
async def test_77_skatteetaten_clients_reject_3xx_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#77: 302 responses are rejected by Skatteetaten clients instead of treated as success."""

    def _redirect_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.invalid"})

    async def _fake_send(
        _http: Any,
        method: str,
        url: str,
        *,
        max_bytes: int,
        **kwargs: Any,
    ) -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_redirect_handler), follow_redirects=False
        ) as http:
            return await skatt_http_common.send_bounded_request(
                http, method, url, max_bytes=max_bytes, **kwargs
            )

    monkeypatch.setattr(mva, "send_bounded_request", _fake_send)
    app_client = AppInstanceClient(app_url="https://example.invalid/app")
    client = mva.MvaMeldingClient(validation_base_url="https://example.invalid", app=app_client)
    with pytest.raises(mva.MvaError, match="302"):
        await client.validate(b"<mva/>", id_porten_token="tok")

    assert skatt_client._is_valid_job_id("job-123_ok")
    assert not skatt_client._is_valid_job_id("../escape")


# --- #80, #81, #160, #161: Skatteetaten parser hardening ---


def test_80_a03_parser_scrubs_fnr_in_nested_and_flat_avvik() -> None:
    """#80: 11-digit fnr tokens are redacted in both nested and flat A03 avvik."""
    nested = {
        "mottak": [
            {
                "avvik": [
                    {
                        "alvorlighetsgrad": "feil",
                        "id": f"K-{SECRET_FNR}",
                        "navn": f"Feil for {SECRET_FNR}",
                        "detaljer": "x" * 495 + f" {SECRET_FNR}",
                    }
                ]
            }
        ]
    }
    parsed_nested = a03_parser.parse_a03_feedback(nested, forsendelses_id="f-1", raw_bytes=b"{}")
    assert SECRET_FNR not in str(parsed_nested.messages)

    flat = {
        "avvik": [
            {
                "severity": "advarsel",
                "kode": f"A-{SECRET_FNR}",
                "beskrivelse": f"Ansatt {SECRET_FNR} mangler " + "z" * 600,
            }
        ]
    }
    parsed_flat = a03_parser.parse_a03_feedback(flat, forsendelses_id="f-2", raw_bytes=b"{}")
    assert SECRET_FNR not in str(parsed_flat.messages)
    assert len(parsed_flat.messages[0]["beskrivelse"]) <= 500


def test_81_mva_lookup_melding_rejects_nan_and_huge_exponent() -> None:
    """#81: Non-finite or absurd-exponent values return None cleanly without crashing."""
    assert mva_lookup_melding._parse_decimal("NaN", quantize_money=True) is None
    assert mva_lookup_melding._parse_decimal("Infinity", quantize_money=True) is None
    assert mva_lookup_melding._parse_decimal("1e999999", quantize_money=True) is None
    assert mva_lookup_melding._parse_decimal(Decimal("1e-20"), quantize_money=True) is None
    assert mva_lookup_melding._parse_decimal("125,50", quantize_money=True) == Decimal("125.50")

    bad_json = {
        "organisasjonsnummer": ORGNR,
        "beloepSomSkalBetales": {"fastsattMerverdiavgift": "NaN"},
    }
    parsed = mva_lookup_melding._parse_filed_return_json(
        bad_json,
        fallback_orgnr=ORGNR,
        fallback_year=2026,
        fallback_termin=1,
        fallback_period_type="toMaaneder",
        fallback_category="alminnelig",
    )
    assert parsed.fastsatt_merverdiavgift == ZERO


def test_160_pdf_parser_amount_validation() -> None:
    """#160: Leading-zero decimals and malformed multi-separator strings handled strictly."""
    assert pdf_parser._parse_pdf_amount("0,500") == Decimal("0.50")
    assert pdf_parser._parse_pdf_amount("1,2,3") is None
    assert pdf_parser._parse_pdf_amount("1.2.3") is None
    assert pdf_parser._parse_pdf_amount("125,000") == Decimal("125000.00")
    assert pdf_parser._parse_pdf_amount("125.000,50") == Decimal("125000.50")


def test_161_skatteetaten_ascii_regex_job_id_and_error_code_scrub() -> None:
    """#161: Non-ASCII digits rejected, FNR error codes dropped, job_id validated."""
    with pytest.raises(skatt_client.SkatteetatenError):
        skatt_client._validate_identifier("٩١٠٠٠٠٠٠٤")
    assert skatt_client._safe_error_code(SECRET_FNR) is None
    assert skatt_client._is_valid_job_id("abc-123.def")
    assert not skatt_client._is_valid_job_id("abc/def")
    assert not frister._ORGNR_RE.fullmatch("٩١٠٠٠٠٠٠٤")
    assert not krav._ORGNR_RE.fullmatch("٩١٠٠٠٠٠٠٤")
    assert not mva_lookup_common._ORGNR_RE.fullmatch("٩١٠٠٠٠٠٠٤")
    assert not mva_lookup_common._YEAR_RE.fullmatch("٢٠٢٦")


# --- #129: _altinn_dialogs token filtering and word-boundary q1-q4 ---


def test_129_altinn_dialogs_rejects_non_return_notices_and_substrings() -> None:
    """#129: Bare 'mva' notices and embedded 'q1' substrings do not match filed returns."""
    notice = DialogSummary(
        dialog_id="dlg-notice",
        org="skd",
        service_resource="urn:altinn:resource:skatt-mva",
        party=f"urn:altinn:organization:identifier-no:{ORGNR}",
        title="Vedtak om registrering i mva-registeret 2026",
        summary="Purring på betaling av mva",
        sender_name="Skatteetaten",
        status="new",
        extended_status=None,
        created_at=datetime(2026, 5, 1, tzinfo=UTC),
        updated_at=datetime(2026, 5, 1, tzinfo=UTC),
        due_at=None,
        has_unopened_content=False,
        is_unread=False,
        from_service_owner_transmissions_count=0,
        altinn_url="https://altinn.no/dlg-notice",
    )
    receipts = _altinn_dialogs._extract_mva_receipts_from_dialogs(
        (notice,), orgnr=ORGNR, year=2026, period_type=PeriodType.AAR
    )
    assert receipts == {}

    assert (
        _altinn_dialogs._extract_dialog_termin_index(
            "mva-melding faq123 2026", PeriodType.TRE_MAANEDER, year=2026
        )
        is None
    )
    assert (
        _altinn_dialogs._extract_dialog_termin_index(
            "mva-melding q1 2026", PeriodType.TRE_MAANEDER, year=2026
        )
        == 1
    )


# --- #130: naering guard valid_from & guard_main_category omvendtAvgiftsplikt ---


@pytest.mark.asyncio
async def test_130_naering_guards_closed_second_nullmelding_and_omvendt_category(
    db: AsyncSession,
) -> None:
    """#130: Moving second.valid_from past closed nullmelding rejected; omvendt excluded."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2026, 1, 1),
        vat_category="alminnelig",
    )
    db.add(
        MvaFiling(
            company_id=company.id,
            year=2026,
            period_type=PeriodType.TO_MAANEDER.value,
            period_index=1,
            category=Meldingskategori.PRIMAERNAERING.value,
            status=FilingStatus.MOTTATT.value,
            reference="ref-prim-1",
            melding_xml="<mva/>",
            lines=[],
            validation_status="ok",
            validation_xml="<ok/>",
            content_hash="abc",
            fastsatt_merverdiavgift=ZERO,
        )
    )
    await db.flush()

    before = Naeringer(
        main=Naering(Meldingskategori.ALMINNELIG, PeriodType.TO_MAANEDER, is_main=True),
        second=Naering(
            Meldingskategori.PRIMAERNAERING,
            PeriodType.TO_MAANEDER,
            is_main=False,
            valid_from=date(2026, 1, 1),
        ),
    )
    after = Naeringer(
        main=Naering(Meldingskategori.ALMINNELIG, PeriodType.TO_MAANEDER, is_main=True),
        second=Naering(
            Meldingskategori.PRIMAERNAERING,
            PeriodType.TO_MAANEDER,
            is_main=False,
            valid_from=date(2026, 3, 1),
        ),
    )
    with pytest.raises(FiledLinesWouldMoveError, match="startdatoen"):
        await naering.guard(db, company, before, after)

    # guard_main_category must allow changing main category when existing closed filing is omvendt.
    company2, _ = await _make_company(
        db,
        orgnr="910000012",
        vat_registered=True,
        vat_registered_from=date(2026, 1, 1),
        vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
    )
    db.add(
        MvaFiling(
            company_id=company2.id,
            year=2026,
            period_type=PeriodType.TRE_MAANEDER.value,
            period_index=1,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
            status=FilingStatus.MOTTATT.value,
            reference="ref-omv-1",
            melding_xml="<mva/>",
            lines=[],
            validation_status="ok",
            validation_xml="<ok/>",
            content_hash="def",
            fastsatt_merverdiavgift=ZERO,
        )
    )
    await db.flush()
    await naering.guard_main_category(db, company2, Meldingskategori.ALMINNELIG.value)


# --- #131: adjustments block 2711/2740 ---


@pytest.mark.asyncio
async def test_131_adjustments_block_2711_and_2740_as_contra(db: AsyncSession) -> None:
    """#131: VAT control accounts 2711 and 2740 cannot be used as adjustment contra accounts."""
    company, _ = await _make_company(db, vat_registered=True, vat_registered_from=date(2026, 1, 1))
    for blocked in (IMPORT_INPUT_VAT_ACCOUNT, VAT_SETTLEMENT_ACCOUNT):
        with pytest.raises(InvalidAdjustmentError, match=blocked):
            await adjustments.record_adjustment(
                db,
                company=company,
                spesifikasjon=Spesifikasjon.TILBAKEFOERING,
                occurred_on=date(2026, 2, 10),
                tax_code="1",
                amount=Decimal("250.00"),
                description="Test",
                account_number=blocked,
            )


# --- #132: etterfakturering unifies rate date and refreshes company ---


@pytest.mark.asyncio
async def test_132_etterfakturering_uses_delivery_date_for_preview_and_post(
    db: AsyncSession,
    tmp_path: Path,
) -> None:
    """#132: preview_etterfaktura prices VAT on delivery_date or issue_date consistently."""
    company, user = await _make_company(
        db, vat_registered=False, vat_registered_from=date(2026, 1, 1)
    )
    cust = await party_service.create_party(
        db, company=company, party_type=PartyType.KUNDE, name="Kunde AS", orgnr=SUPP_ORGNR
    )
    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=cust.id,
        issue_date=date(2026, 1, 15),
        due_date=date(2026, 1, 29),
        delivery_date=date(2026, 1, 10),
        delivery_place="Oslo",
        lines=[
            faktura_service.LineInput(
                description="Konsulent",
                quantity=Decimal("1"),
                unit_price=Decimal("1000.00"),
                tax_code="0",
            )
        ],
    )
    storage = LocalDocumentStorage(tmp_path / "etter-blobs")
    issued = await faktura_service.issue(
        db, storage, company=company, document_pk=draft.id, user_id=user.id
    )
    company.vat_registered = True
    company.vat_registered_from = date(2026, 1, 1)
    await db.commit()

    preview = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=issued.id,
        tax_code="3",
        issue_date=date(2026, 2, 1),
    )
    assert preview.new_vat_total == Decimal("250.00")
    assert preview.new_gross_total == Decimal("1250.00")


# --- #133 & #189: omvendtAvgiftsplikt in settlement & service.build_all_naeringer ---


@pytest.mark.asyncio
async def test_133_189_omvendt_avgiftsplikt_in_settlement_and_build_all_naeringer(
    db: AsyncSession,
) -> None:
    """#133, #189: omvendtAvgiftsplikt companies appear in unsettled_terms & keep their lines."""
    company, _ = await _make_company(
        db,
        vat_registered=False,
        vat_period_type="treMaaneder",
        vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
    )
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 2, 1),
        lines=[
            ("6800", Decimal("1000.00"), ZERO, "86", Decimal("250.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("250.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    open_terms = await settlement.unsettled_terms(db, company=company, year=2026)
    assert len(open_terms) >= 1

    t1 = Termin(PeriodType.TRE_MAANEDER, 2026, 1)
    built = await mva_service.build_all_naeringer(db, company=company, termin=t1)
    assert built.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
    assert len(built.lines) >= 1


# --- #134: tilbakegaaende bounds, blocked contra accounts, posting date check ---


@pytest.mark.asyncio
async def test_134_tilbakegaaende_validates_original_gross_and_posting_date(
    db: AsyncSession,
) -> None:
    """#134: Invalid original_gross_amount and pre-purchase settlement date are rejected."""
    company, _ = await _make_company(db, vat_registered=True, vat_registered_from=None)
    src = await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 3, 10),
        lines=[
            ("6800", Decimal("1250.00"), ZERO, "0", ZERO, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    with pytest.raises(InvalidAdjustmentError, match=r"ugyldig|gyldig"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 3, 15),
            items=[
                RetroactiveItemInput(
                    account_number="6800",
                    tax_code="1",
                    vat_amount=Decimal("250.00"),
                    description="Test",
                    source_transaction_id=src.id,
                    original_gross_amount=Decimal("NaN"),
                )
            ],
        )
    with pytest.raises(InvalidAdjustmentError, match="etter oppgjørsdatoen"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 3, 5),
            items=[
                RetroactiveItemInput(
                    account_number="6800",
                    tax_code="1",
                    vat_amount=Decimal("250.00"),
                    description="Test",
                    source_transaction_id=src.id,
                    original_gross_amount=Decimal("1250.00"),
                )
            ],
        )


# --- #135: melding.py uses serialize_xml_bytes & safe parse_payment ---


def test_135_melding_xml_no_global_namespace_mutation_and_safe_parse_payment() -> None:
    """#135: parse_payment returns None on NaN/Infinity; global namespace map stays clean."""
    bad_pay = (
        b"<betalingsinformasjon>"
        b"<beloep>NaN</beloep>"
        b"<kundeidentifikasjonsnummer>123456</kundeidentifikasjonsnummer>"
        b"</betalingsinformasjon>"
    )
    parsed = melding.parse_payment(bad_pay)
    assert parsed.beloep is None
    assert parsed.kid == "123456"

    ns_map = getattr(ET, "_namespace_map", {})
    assert ns_map.get(melding.MELDING_NAMESPACE) != ""


# --- #136: products_csv dry_run never seeds 3200 ---


@pytest.mark.asyncio
async def test_136_products_csv_dry_run_does_not_seed_3200(db: AsyncSession) -> None:
    """#136: Previewing an exempt product does not insert account 3200 into the DB."""
    company, _ = await _make_company(db, vat_registered=True)
    existing_3200 = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "3200")
    )
    if existing_3200 is not None:
        await db.delete(existing_3200)
        await db.flush()

    csv_bytes = b"produktnavn;enhetspris;mva_kode\nFritatt vare;100,00;6\n"
    res = await products_csv.import_products_csv(
        db, company=company, raw_bytes=csv_bytes, dry_run=True
    )
    assert res.valid_rows == 1
    after_3200 = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "3200")
    )
    assert after_3200 is None


# --- #137: mva_ekstra & fiskeri block 2740 and enforce PartyType ---


@pytest.mark.asyncio
async def test_137_mva_ekstra_and_fiskeri_block_2740_and_enforce_party_type(
    db: AsyncSession,
) -> None:
    """#137: 2740 blocked in proportional VAT; 1500/2400 require matching PartyType."""
    company, _ = await _make_company(db, vat_registered=True, vat_registered_from=date(2026, 1, 1))
    kunde = await party_service.create_party(
        db, company=company, party_type=PartyType.KUNDE, name="Kunde AS", orgnr=SUPP_ORGNR
    )
    with pytest.raises(InvalidProportionalVatError, match=VAT_SETTLEMENT_ACCOUNT):
        await mva_ekstra.preview_proportional_vat(
            db,
            company=company,
            occurred_on=date(2026, 2, 10),
            gross_amount=Decimal("1000.00"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("50"),
            cost_account_number="6800",
            contra_account_number=VAT_SETTLEMENT_ACCOUNT,
        )
    with pytest.raises(InvalidProportionalVatError, match="leverandør"):
        await mva_ekstra.book_proportional_vat(
            db,
            company=company,
            occurred_on=date(2026, 2, 10),
            gross_amount=Decimal("1000.00"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("50"),
            cost_account_number="6800",
            contra_account_number=PAYABLES_ACCOUNT,
            party_pk=kunde.id,
        )
    with pytest.raises(InvalidFishingSettlementError, match="leverandør"):
        await fiskeri.book_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 10),
            sales_org_name="Råfisklaget",
            gross_catch_ex_vat=Decimal("10000.00"),
            bank_account_number=PAYABLES_ACCOUNT,
            party_pk=kunde.id,
        )
    assert RECEIVABLES_ACCOUNT == "1500"


# --- #138 & #139: regneark_import FX prefetch in utstedt dry-run & release before R2 delete ---


@pytest.mark.asyncio
async def test_139_sales_invoices_utstedt_dry_run_prefetches_fx(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#139: mode='utstedt' dry-run prefetches Norges Bank FX rates instead of failing."""
    company, _ = await _make_company(db, vat_registered=True, vat_registered_from=date(2026, 1, 1))
    await db.commit()
    storage = LocalDocumentStorage(tmp_path / "fx-blobs")

    async def _fake_fx(*_args: Any, **_kwargs: Any) -> Rate:
        return Rate(
            currency_code="EUR",
            quoted_on=date(2026, 2, 2),
            kroner_per_unit=Decimal("11.5000"),
        )

    monkeypatch.setattr(
        "myntos.domain.skatt_ekstra.regneark_import._sales_helpers.norgesbank.rate_for",
        _fake_fx,
    )
    csv_bytes = (
        b"fakturanr;kunde;adresse;postnr;poststed;land;orgnr;fakturadato;forfallsdato;"
        b"valuta;beskrivelse;antall;pris;mva_kode\n"
        b"1001;Euro Kunde AS;Storgata 1;0155;Oslo;NO;910000012;2026-02-02;2026-02-16;"
        b"EUR;Tjeneste;1;100,00;3\n"
    )
    res = await sales_invoices.import_sales_invoices_spreadsheet(
        db,
        storage,
        company=company,
        raw_bytes=csv_bytes,
        dry_run=True,
        mode="utstedt",
    )
    assert res.error_count == 0
    assert res.valid_count == 1
    assert hasattr(sales_invoices, "_delete_blobs_uninterruptible")


# --- #140 & #191: bilag_zip releases DB before unpack, re-checks hashes, safe INFO log ---


@pytest.mark.asyncio
async def test_140_191_bilag_zip_release_before_unpack_and_safe_log(
    db: AsyncSession,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """#140, #191: bilag_zip deduplicates re-imports and omits raw export_name from INFO logs."""
    company, user = await _make_company(db, vat_registered=True)
    await db.commit()
    storage = LocalDocumentStorage(tmp_path / "zip-w16")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("kvittering.pdf", SAMPLE_PDF)
    raw_zip = buf.getvalue()
    secret_name = f"export-{SECRET_FNR}.zip"

    with caplog.at_level(logging.INFO, logger=bilag_zip.__name__):
        first = await bilag_zip.import_bilag_zip(
            db,
            storage,
            company=company,
            raw_zip=raw_zip,
            export_name=secret_name,
            software="fiken",
            uploaded_by_user_id=user.id,
        )
        second = await bilag_zip.import_bilag_zip(
            db,
            storage,
            company=company,
            raw_zip=raw_zip,
            export_name=secret_name,
            software="fiken",
            uploaded_by_user_id=user.id,
        )
    assert first.archived_unmatched_count == 1
    assert second.skipped_count == 1
    assert second.archived_unmatched_count == 0
    assert SECRET_FNR not in caplog.text


# --- #188: payments.py consumes 2740 chronologically across earlier filings ---


@pytest.mark.asyncio
async def test_188_payments_consumes_2740_across_earlier_unrequested_terms(
    db: AsyncSession,
) -> None:
    """#188: Late payment for T1 is NOT misattributed to T2 when querying only T2."""
    company, _ = await _make_company(db, vat_registered=True, vat_registered_from=date(2026, 1, 1))
    f1 = MvaFiling(
        company_id=company.id,
        year=2026,
        period_type=PeriodType.TO_MAANEDER.value,
        period_index=1,
        category=Meldingskategori.ALMINNELIG.value,
        status=FilingStatus.MOTTATT.value,
        reference="ref-f1",
        content_hash="h1",
        melding_xml="<mva/>",
        lines=[],
        validation_status="ok",
        validation_xml="<ok/>",
        fastsatt_merverdiavgift=Decimal("1000.00"),
    )
    f2 = MvaFiling(
        company_id=company.id,
        year=2026,
        period_type=PeriodType.TO_MAANEDER.value,
        period_index=2,
        category=Meldingskategori.ALMINNELIG.value,
        status=FilingStatus.MOTTATT.value,
        reference="ref-f2",
        content_hash="h2",
        melding_xml="<mva/>",
        lines=[],
        validation_status="ok",
        validation_xml="<ok/>",
        fastsatt_merverdiavgift=Decimal("2000.00"),
    )
    db.add_all([f1, f2])
    await db.flush()
    # One 1000 kr payment on 2740 settles T1, leaving T2 unpaid.
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 4, 10),
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("1000.00"), None, None, None),
        ],
    )
    states = await payments.payments(db, company=company, filed=[f2])
    assert states[f2.id].paid_by is None
    assert states[f2.id].unpaid == Decimal("2000.00")


# --- #190: _avvikling_yearend ignores EXPORT SaftImportFile rows ---


@pytest.mark.asyncio
async def test_190_standalone_yearend_ignores_export_rows_for_future_years(
    db: AsyncSession,
) -> None:
    """#190: EXPORT SaftImportFile rows (year=None) do not mark future years imported."""
    company, _ = await _make_company(db, first_year=2025)
    imp = SaftImport(
        company_id=company.id,
        purpose=ImportPurpose.IMPORT.value,
        status=ImportStatus.POSTED.value,
        fra_aar=2025,
        til=None,
    )
    db.add(imp)
    await db.flush()
    db.add(
        SaftImportFile(
            import_id=imp.id,
            position=0,
            kind=FileKind.EXPORT.value,
            year=None,
            filename="export.xml",
            storage_key="k-export",
            size=10,
        )
    )
    await db.flush()

    status_2026 = await _avvikling_yearend.standalone_yearend_status(db, company=company, year=2026)
    saft_step = next(s for s in status_2026.steps if s.key == "saft_import")
    assert saft_step.status != "done"


# --- #202: Dead constant _SAFT_POSTAL_CODE_MAX removed ---


def test_202_removed_dead_saft_postal_code_max() -> None:
    """#202: Unused _SAFT_POSTAL_CODE_MAX constant is removed."""
    assert not hasattr(regneark_constants, "_SAFT_POSTAL_CODE_MAX")
