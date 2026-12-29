"""Pass 8 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- ``_altinn_xml.parse_mva_melding_xml``: oversized digit strings (> 4,300 chars)
  in ``<aar>`` or period elements raise 422 ``InvalidPeriodError`` instead of
  crashing with Python's int-str-digits ``ValueError`` (500)
- ``etterfakturering``:
  - rejects unknown line numbers in ``line_tax_codes`` (e.g. 0-indexed keys)
    with ``InvalidAdjustmentError`` instead of silently taxing those lines
  - keeps non-turnover / exempt ``3300``-``3999`` lines (such as ``3600`` rent)
    at code ``6`` on their original account on mixed invoices (matching
    ``registration._is_etterfaktura_vatable_line``) unless explicitly overridden
- ``altinn_import.sync_mva_from_altinn``: records the linked imported SAF-T
  settlement voucher's amount on ``MvaFilingElsewhere`` when Altinn status or
  Dialogporten returns no amount, keeping 2740 payment recognition and
  pre-filing reconciliation accurate (and reverting to ``None`` if voucher
  linking falls back)
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.config import Settings
from myntos.domain.faktura import service as faktura_service
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import AccountType, Journal, Transaction, TransactionLine
from myntos.domain.mva import (
    _altinn_xml,
    altinn_import,
    etterfakturering,
    reconciliation,
    registration,
    service,
)
from myntos.domain.mva.errors import InvalidAdjustmentError, InvalidPeriodError
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.integrations.skatteetaten import mva_lookup
from myntos.integrations.skatteetaten.mva_lookup import (
    MvaSubmissionStatusOverview,
    MvaTermSubmissionStatus,
)
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import ORGNR, _make_company
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. _altinn_xml: huge digit strings in <aar> / period element -> 422 --------


def test_parse_mva_melding_xml_rejects_huge_digit_year_and_termin_without_500() -> None:
    """Oversized numeric strings (> 4,300 digits) must raise InvalidPeriodError, not ValueError."""
    huge_year = "9" * 5000
    xml_huge_year = f"""<?xml version="1.0" encoding="UTF-8"?>
    <mvaMeldingDto>
      <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
      <skattegrunnlagOgBeregnetSkatt>
        <skattleggingsperiode>
          <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
          <aar>{huge_year}</aar>
        </skattleggingsperiode>
        <fastsattMerverdiavgift>0</fastsattMerverdiavgift>
      </skattegrunnlagOgBeregnetSkatt>
      <meldingskategori>alminnelig</meldingskategori>
    </mvaMeldingDto>""".encode()

    with pytest.raises(InvalidPeriodError):
        _altinn_xml.parse_mva_melding_xml(xml_huge_year, expected_orgnr=ORGNR)

    huge_termin = "1" * 5000
    xml_huge_termin = f"""<?xml version="1.0" encoding="UTF-8"?>
    <mvaMeldingDto>
      <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
      <skattegrunnlagOgBeregnetSkatt>
        <skattleggingsperiode>
          <periode><skattleggingsperiodeToMaaneder>{huge_termin}</skattleggingsperiodeToMaaneder></periode>
          <aar>2026</aar>
        </skattleggingsperiode>
        <fastsattMerverdiavgift>0</fastsattMerverdiavgift>
      </skattegrunnlagOgBeregnetSkatt>
      <meldingskategori>alminnelig</meldingskategori>
    </mvaMeldingDto>""".encode()

    with pytest.raises(InvalidPeriodError):
        _altinn_xml.parse_mva_melding_xml(xml_huge_termin, expected_orgnr=ORGNR)


# --- 2. etterfakturering: unknown line_tax_codes keys & 3300-3999 accounts ------


@pytest.mark.asyncio
async def test_etterfakturering_rejects_unknown_line_tax_codes_and_preserves_3600_exempt(
    db: AsyncSession,
    tmp_path: Path,
) -> None:
    """Unknown line_tax_codes keys fail closed, and 3600 exempt rent stays code 6 on 3600."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        first_year=2026,
        orgnr=ORGNR,
    )
    company.address_line = "Storgata 1"
    company.postal_code = "0150"
    company.city = "Oslo"
    await kontoplan.create_account(
        db,
        company=company,
        number="3600",
        description="Leieinntekt fast eiendom",
        account_type=AccountType.INNTEKT,
    )
    await db.flush()

    storage = LocalDocumentStorage(tmp_path)
    draft = await faktura_service.create_draft(
        db,
        company=company,
        buyer_name="Blandet Kunde AS",
        buyer_orgnr="910000012",
        buyer_address_line="Kundeveien 2",
        buyer_postal_code="0151",
        buyer_city="Oslo",
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        lines=[
            faktura_service.LineInput(
                description="Konsulenttjenester",
                quantity=Decimal("1"),
                unit_price=Decimal("60000.00"),
                tax_code="0",
            ),
            faktura_service.LineInput(
                description="Utleie kontorlokale",
                quantity=Decimal("1"),
                unit_price=Decimal("10000.00"),
                tax_code="0",
                income_account_number="3600",
            ),
        ],
        today=date(2026, 2, 10),
    )
    original = await faktura_service.issue(
        db,
        storage,
        company=company,
        document_pk=draft.id,
        user_id=user.id,
        today=date(2026, 2, 10),
    )

    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 2, 10),
    )

    # Registration overview estimates 25% VAT only on the 60 000 kr domestic line (15 000 kr).
    overview = await registration.get_registration_overview(
        db, company=company, as_of=date(2026, 2, 20)
    )
    cand = next(c for c in overview.etterfakturering_candidates if c.document_id == original.id)
    assert cand.estimated_vat_25 == Decimal("15000.00")

    # 0-indexed / out-of-range line_tax_codes keys must be rejected instead of silently ignored.
    with pytest.raises(InvalidAdjustmentError, match="ukjent linjenummer"):
        await etterfakturering.preview_etterfaktura(
            db,
            company=company,
            document_pk=original.id,
            tax_code="3",
            line_tax_codes={0: "6", 1: "3"},
            issue_date=date(2026, 2, 20),
            today=date(2026, 2, 20),
        )

    with pytest.raises(InvalidAdjustmentError, match="ukjent linjenummer"):
        await etterfakturering.execute_etterfaktura(
            db,
            storage,
            company=company,
            document_pk=original.id,
            tax_code="3",
            line_tax_codes={99: "6"},
            issue_date=date(2026, 2, 20),
            user_id=user.id,
            today=date(2026, 2, 20),
        )

    # Default preview agrees with registration overview: line 1 taxed (25%), line 2 stays code 6.
    preview = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        today=date(2026, 2, 20),
    )
    assert preview.can_proceed is True
    assert preview.new_vat_total == Decimal("15000.00")
    assert preview.lines[0].tax_code == "3"
    assert preview.lines[1].tax_code == "6"
    assert preview.lines[1].vat_amount == Decimal("0.00")

    # Explicit override on line 2 still opts into 25% VAT when the user chooses it.
    preview_override = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=original.id,
        tax_code="3",
        line_tax_codes={2: "3"},
        issue_date=date(2026, 2, 20),
        today=date(2026, 2, 20),
    )
    assert preview_override.can_proceed is True
    assert preview_override.new_vat_total == Decimal("17500.00")
    assert preview_override.lines[1].tax_code == "3"

    # Executing preserves income account 3600 on line 2 and charges 15 000 kr VAT only on line 1.
    result = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        user_id=user.id,
        today=date(2026, 2, 20),
    )
    repl_lines = sorted(result.replacement.lines, key=lambda ln: ln.line_no)
    assert repl_lines[0].tax_code == "3"
    assert repl_lines[0].income_account_number == "3000"
    assert repl_lines[1].tax_code == "6"
    assert repl_lines[1].income_account_number == "3600"
    assert repl_lines[1].vat_amount == Decimal("0.00")


# --- 3. altinn_import: imported SAF-T settlement voucher amount preserved -------


@pytest.mark.asyncio
async def test_sync_mva_from_altinn_records_linked_imported_settlement_amount(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Altinn status has no amount but links a SAF-T settlement voucher, record its amount."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        first_year=2026,
        orgnr=ORGNR,
    )
    company.vat_registered_from = date(2026, 1, 1)
    await db.flush()

    # Post a 2026 1. termin sale (10 000 kr + 2 500 kr VAT = 12 500 kr).
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=date(2026, 1, 20),
        gross_amount=Decimal("12500.00"),
        description="Salg januar",
        created_by_user_id=user.id,
    )

    # Post an imported SAF-T settlement voucher moving 2 500 kr from 2700 to 2740.
    accounts = await ledger_service._accounts_by_number(db, company)
    import_journal = Journal(
        company_id=company.id,
        journal_id=IMPORT_JOURNAL_ID,
        description="Importert",
        journal_type="import",
    )
    db.add(import_journal)
    await db.flush()

    saft_settlement = Transaction(
        journal_id=import_journal.id,
        transaction_id="IMP-1",
        financial_year=2026,
        period=2,
        transaction_date=date(2026, 2, 28),
        gl_posting_date=date(2026, 2, 28),
        description="Mva-oppgjør 1. termin 2026",
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        created_by_user_id=user.id,
    )
    saft_settlement.lines = [
        TransactionLine(
            record_id="1",
            account=accounts[OUTPUT_VAT_ACCOUNT],
            description="Mva-oppgjør",
            debit=Decimal("2500.00"),
            credit=Decimal("0.00"),
        ),
        TransactionLine(
            record_id="2",
            account=accounts[VAT_SETTLEMENT_ACCOUNT],
            description="Mva-oppgjør",
            debit=Decimal("0.00"),
            credit=Decimal("2500.00"),
        ),
    ]
    posting.post(saft_settlement)
    db.add(saft_settlement)
    await db.flush()

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _cfg: True)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _cfg: False)

    async def _fake_status(
        _token: str, *, orgnr: str, year: int, settings: Settings | None = None
    ) -> MvaSubmissionStatusOverview:
        return MvaSubmissionStatusOverview(
            orgnr=orgnr,
            year=year,
            terms=(
                MvaTermSubmissionStatus(
                    year=2026,
                    termin=1,
                    period_name="januar-februar",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(2026, 3, 5, 10, 0, tzinfo=UTC),
                    deadline=date(2026, 4, 10),
                    reference="altinn-ref-1",
                ),
            ),
            fetched_at=datetime(2026, 3, 15, 12, 0, tzinfo=UTC),
        )

    monkeypatch.setattr(mva_lookup, "fetch_mva_submission_status", _fake_status)

    async def _fake_token(_db: AsyncSession, _comp: object, _scope: str) -> str:
        return "tok"

    sync_res = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2026,
        dry_run=False,
        user_id=user.id,
        today=date(2026, 3, 15),
        settings=Settings(),
        token_fetcher=_fake_token,
    )
    assert sync_res.marked_count == 1
    term1 = next(t for t in sync_res.terms if t.termin == 1)
    assert term1.marked is True
    assert term1.altinn_amount is None  # Altinn status API did not provide an amount.

    filing = await db.scalar(
        select(MvaFiling).where(MvaFiling.id == term1.filing_id, MvaFiling.company_id == company.id)
    )
    assert filing is not None
    assert filing.status == FilingStatus.ANNET_PROGRAM.value
    assert filing.elsewhere is not None
    assert filing.elsewhere.voucher_pk == saft_settlement.id
    assert filing.elsewhere.amount == Decimal("2500.00")

    # 2740 balance is 2 500 kr before the 10 April deadline -> must NOT warn aapen_oppgjorskonto.
    rec = await reconciliation.reconcile_term(
        db, company, year=2026, termin_index=2, today=date(2026, 3, 15)
    )
    assert all(f.kode != "aapen_oppgjorskonto" for f in rec.funn)

    # Once the 2 500 kr payment is booked on 2740, service.payments recognizes it automatically.
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="mva_oppgjor",
        occurred_on=date(2026, 4, 8),
        gross_amount=Decimal("2500.00"),
        description="Betalt mva 1. termin",
        created_by_user_id=user.id,
    )
    paid_map = await service.payments(db, company, [filing])
    assert filing.id in paid_map
    assert paid_map[filing.id].unpaid == Decimal("0.00")
    assert paid_map[filing.id].paid_by is not None

    # Fallback path: if an already-linked voucher_pk is passed to _record_term_idempotently
    # with amount=None, the retry without a voucher must NOT copy voucher_amount onto the term.
    from myntos.domain.mva import naering as naering_module
    from myntos.domain.mva.periods import PeriodType, Termin

    setup = await naering_module.load(db, company)
    termin2 = Termin(PeriodType.TO_MAANEDER, 2026, 2)
    marked2, _, filing2_id = await altinn_import._record_term_idempotently(
        db,
        company=company,
        chosen=setup.main,
        setup=setup,
        termin=termin2,
        filed_on=date(2026, 5, 5),
        amount=None,
        voucher_pk=saft_settlement.id,
        voucher_amount=Decimal("2500.00"),
        user_id=user.id,
        key_id=None,
        book_settlement=False,
    )
    assert marked2 is True
    filing2 = await db.scalar(
        select(MvaFiling).where(MvaFiling.id == filing2_id, MvaFiling.company_id == company.id)
    )
    assert filing2 is not None and filing2.elsewhere is not None
    assert filing2.elsewhere.voucher_pk is None
    assert filing2.elsewhere.amount is None
