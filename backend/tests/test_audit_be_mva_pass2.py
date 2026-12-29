"""Pass 2 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- ``registration._list_etterfakturering_state`` filtering credited supplemental VAT
  invoices after redating (handoff from ``be-faktura-core``)
- ``payments.payments`` excluding ``IB`` / ``AVS`` opening/closing vouchers on 2740
- ``frister.forskuddsskatt`` excluding ``IB`` / ``AVS`` opening/closing vouchers on 2540/2070
- Out-of-range date handling (422 instead of 500) in ``record_term_transfer``,
  ``GET /mva/registrering?dato=...``, ``rolling_12m_window``, ``years_before``,
  and ``naering.books_behind``
- ``_altinn_dialogs._extract_dialog_termin_index`` rejecting contradictory period lengths
- ``_altinn_xml.parse_mva_melding_xml`` rejecting ``Numeric(18, 2)`` money overflows
- ``adjustments.record_adjustment`` blocking ``omvendtAvgiftsplikt``, ``2400`` control
  account, and supplier parties on ``tapPåKrav``
- ``etterfakturering.execute_etterfaktura`` preserving empty buyer references
  (``inherit_party_reference=False``) and dropping non-invoice-eligible legacy bank accounts
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura import service as faktura_service
from myntos.domain.frister import service as frister_service
from myntos.domain.ledger import parties as ledger_parties
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    OPENING_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import CompanyBankAccount, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    _altinn_dialogs,
    adjustments,
    altinn_import,
    etterfakturering,
    naering,
    payments,
    registration,
    tilbakegaaende,
)
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import InvalidAdjustmentError, MeldingNotBuildableError
from myntos.domain.mva.melding import MELDING_NAMESPACE
from myntos.domain.mva.models import FilingStatus
from myntos.domain.mva.periods import PeriodType
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _add_filing,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Redated supplemental VAT invoice excluded from completed_etterfakturaer ---


@pytest.mark.asyncio
async def test_redated_supplemental_vat_invoice_lists_only_active_replacement(
    db: AsyncSession, tmp_path: Path
) -> None:
    """Redating a supplemental VAT invoice must not duplicate it in completed_etterfakturaer."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        first_year=2026,
    )
    customer = await ledger_parties.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Kunde AS",
        orgnr="987654325",
        address_line="Kundeveien 2",
        postal_code="0151",
        city="Oslo",
        country="NO",
    )
    await db.flush()

    storage = LocalDocumentStorage(tmp_path / "etter-redate")
    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer.id,
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        lines=[
            faktura_service.LineInput(
                description="Konsulenttimer",
                quantity=Decimal("1"),
                unit_price=Decimal("60000.00"),
                tax_code="0",
            )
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
    etter = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        due_date=date(2026, 3, 6),
        user_id=user.id,
        today=date(2026, 2, 20),
    )
    assert etter.replacement.supplements_document_pk == original.id

    # Redate the supplemental VAT invoice: credits etter.replacement and creates a new
    # replacement preserving supplements_document_pk == original.id.
    redated = await faktura_service.change_issue_date(
        db,
        storage,
        company=company,
        document_pk=etter.replacement.id,
        new_issue_date=date(2026, 2, 22),
        user_id=user.id,
        today=date(2026, 2, 22),
    )
    assert redated.replacement.supplements_document_pk == original.id

    overview = await registration.get_registration_overview(
        db, company=company, as_of=date(2026, 2, 25)
    )
    assert len(overview.completed_etterfakturaer) == 1
    assert overview.completed_etterfakturaer[0].replacement_document_id == redated.replacement.id
    assert overview.completed_etterfakturaer[0].original_document_id == original.id
    assert overview.etterfakturering_candidates == ()


# --- 2. Opening balance (IB) must never falsely match 2740 payments ---------------


@pytest.mark.asyncio
async def test_payments_ignores_opening_balance_on_2740(db: AsyncSession) -> None:
    """An IB carry-forward on 2740 dated Jan 1 must not mark prior-year 6. termin as paid."""
    company, _user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    # 6. termin 2025 (nov-des 2025, ends 2025-12-31) owed 5 000 kr.
    filing_owed = await _add_filing(
        db,
        company,
        year=2025,
        period_type="toMaaneder",
        period_index=6,
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("5000.00"),
    )
    # Opening balance (IB) on 2026-01-01 carrying a debit 5 000 on 2740.
    await _post_manual_tx(
        db,
        company,
        journal_id=OPENING_JOURNAL_ID,
        tx_date=date(2026, 1, 1),
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("5000.00"), ZERO, None, None, None),
            ("2050", ZERO, Decimal("5000.00"), None, None, None),
        ],
    )
    res_before = await payments.payments(db, company, [filing_owed])
    assert res_before[filing_owed.id].unpaid == Decimal("5000.00")
    assert res_before[filing_owed.id].paid_by is None

    # A real bank payment in journal G dated 2026-02-05 DOES clear it.
    pay_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 2, 5),
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("5000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("5000.00"), None, None, None),
        ],
    )
    res_after = await payments.payments(db, company, [filing_owed])
    assert res_after[filing_owed.id].unpaid == ZERO
    paid_by = res_after[filing_owed.id].paid_by
    assert paid_by is not None
    assert paid_by.voucher_pk == pay_tx.id


# --- 3. Opening balance (IB) must never falsely mark forskuddsskatt as paid -------


@pytest.mark.asyncio
async def test_forskuddsskatt_ignores_opening_balance_on_2540(db: AsyncSession) -> None:
    """An IB debit on 2540 dated Jan 1 must not mark 1. termin forskuddsskatt as paid."""
    company, _user = await _make_company(
        db,
        vat_registered=False,
        first_year=2025,
    )
    company.organisation_form = "AS"
    await db.flush()

    await _post_manual_tx(
        db,
        company,
        journal_id=OPENING_JOURNAL_ID,
        tx_date=date(2026, 1, 1),
        lines=[
            (ADVANCE_TAX_ACCOUNT, Decimal("20000.00"), ZERO, None, None, None),
            ("2050", ZERO, Decimal("20000.00"), None, None, None),
        ],
    )
    res_ib = await frister_service.for_company(db, company, date(2026, 2, 1))
    t1_ib = next(
        f
        for f in res_ib.frister
        if f.kind.value == "forskuddsskatt" and f.year == 2025 and "1. termin" in f.label
    )
    assert t1_ib.done is None

    # A genuine payment in journal G marks 1. termin done=True.
    await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 2, 10),
        lines=[
            (ADVANCE_TAX_ACCOUNT, Decimal("20000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("20000.00"), None, None, None),
        ],
    )
    res_paid = await frister_service.for_company(db, company, date(2026, 2, 1))
    t1_paid = next(
        f
        for f in res_paid.frister
        if f.kind.value == "forskuddsskatt" and f.year == 2025 and "1. termin" in f.label
    )
    assert t1_paid.done is True
    assert t1_paid.done_by == "myntos"


# --- 4. Out-of-range dates return 422 instead of 500 ------------------------------


def test_out_of_range_dates_return_422_and_helpers_never_crash(client: TestClient) -> None:
    """Extreme dates in terminflytting and /mva/registrering return 422, not 500."""
    session = register(client, "audit-mva-p2-dates@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000020",
            "name": "Dato Audit AS",
            "first_financial_year": 2026,
            "vat_registered": True,
            "vat_registered_from": "2026-01-01",
            "organisation_form": "AS",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Out-of-range terminflytting dates -> 422 invalid_adjustment (never 500 UnknownPeriodError).
    bad_tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": "1999-12-31",
            "to_date": "2026-03-10",
            "tax_code": "3",
            "basis": "1000.00",
        },
    )
    assert bad_tr.status_code == 422, bad_tr.text
    assert bad_tr.json()["code"] == "invalid_adjustment"

    bad_tr_high = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": "2026-02-10",
            "to_date": "2200-01-01",
            "tax_code": "3",
            "basis": "1000.00",
        },
    )
    assert bad_tr_high.status_code == 422, bad_tr_high.text
    assert bad_tr_high.json()["code"] == "invalid_adjustment"

    # Out-of-range dato on GET /mva/registrering -> 422 invalid_period (never 500 ValueError).
    for bad_date in ("0001-01-01", "0003-01-01", "1999-12-31", "2101-01-01"):
        resp = client.get(f"/api/v1/companies/{cid}/mva/registrering", params={"dato": bad_date})
        assert resp.status_code == 422, f"{bad_date}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "invalid_period"

    # Direct domain helpers also clamp safely instead of raising ValueError.
    assert registration.rolling_12m_window(date(1, 1, 1)) == (date.min, date(1, 1, 1))
    assert tilbakegaaende.years_before(date(2, 6, 1), 3) == date.min


@pytest.mark.asyncio
async def test_naering_books_behind_handles_pre_2000_date(db: AsyncSession) -> None:
    """books_behind falls back safely instead of raising UnknownPeriodError for pre-2000 dates."""
    company, _user = await _make_company(db, vat_registered=True)
    assert naering.books_behind(company, date(1999, 12, 31), date(2026, 5, 1)) is True
    assert naering.books_behind(company, date(2105, 1, 1), date(2026, 5, 1)) is False


# --- 5. Dialogporten period-length contradiction rejection ------------------------


def test_dialog_termin_extraction_rejects_contradictory_period_lengths() -> None:
    """Dialogporten receipt extraction must not match a receipt from another termin length."""
    extract = _altinn_dialogs._extract_dialog_termin_index

    # Monthly schedule rejects bimonthly, quarterly, and annual receipts.
    assert (
        extract("Kvittering for mva-melding januar-februar 2026", PeriodType.MAANED, year=2026)
        is None
    )
    assert (
        extract("Kvittering for mva-melding januar-mars 2026", PeriodType.MAANED, year=2026) is None
    )
    assert extract("MVA-melding årlig 2026", PeriodType.MAANED, year=2026) is None
    assert extract("Kvittering for mva-melding februar 2026", PeriodType.MAANED, year=2026) == 2

    # Two-monthly schedule rejects quarterly and annual receipts (even with "1. termin").
    assert (
        extract("MVA-melding 1. termin (januar-mars) 2026", PeriodType.TO_MAANEDER, year=2026)
        is None
    )
    assert extract("MVA-melding 1. termin årlig 2026", PeriodType.TO_MAANEDER, year=2026) is None
    assert (
        extract("MVA-melding 1. termin (januar-februar) 2026", PeriodType.TO_MAANEDER, year=2026)
        == 1
    )
    assert extract("MVA-melding 1. termin 2026", PeriodType.TO_MAANEDER, year=2026) == 1

    # Quarterly schedule rejects two-monthly and annual receipts (even with "1. termin").
    assert (
        extract("MVA-melding 1. termin (januar-februar) 2026", PeriodType.TRE_MAANEDER, year=2026)
        is None
    )
    assert extract("MVA-melding årlig 2026", PeriodType.TRE_MAANEDER, year=2026) is None
    assert extract("MVA-melding 1. kvartal 2026", PeriodType.TRE_MAANEDER, year=2026) == 1


# --- 6. Uploaded XML money overflow guard (Numeric(18, 2)) ------------------------


def test_altinn_xml_rejects_numeric_18_2_overflow_amounts() -> None:
    """Uploaded XML amounts exceeding Numeric(18, 2) safe bounds fail cleanly with 422."""
    # Single line with 16 digits before decimal (9999999999999999.999 -> 10^16 on rounding).
    overflow_single = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>2026</aar>
    </skattleggingsperiode>
    <fastsattMerverdiavgift>9999999999999999.999</fastsattMerverdiavgift>
    <mvaSpesifikasjonslinje>
      <mvaKode>1</mvaKode>
      <merverdiavgift>-100</merverdiavgift>
    </mvaSpesifikasjonslinje>
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()
    with pytest.raises(MeldingNotBuildableError, match="fastsattMerverdiavgift"):
        altinn_import.parse_mva_melding_xml(overflow_single, expected_orgnr=ORGNR)

    # Omitted fastsattMerverdiavgift whose line sum exceeds 999_999_999_999_999.99.
    big_lines = "".join(
        "<mvaSpesifikasjonslinje><mvaKode>3</mvaKode><grunnlag>1</grunnlag>"
        "<merverdiavgift>500000000000000</merverdiavgift></mvaSpesifikasjonslinje>"
        for _ in range(3)
    )
    overflow_sum = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>2026</aar>
    </skattleggingsperiode>
    {big_lines}
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()
    with pytest.raises(MeldingNotBuildableError, match="sum av merverdiavgift"):
        altinn_import.parse_mva_melding_xml(overflow_sum, expected_orgnr=ORGNR)


# --- 7. Adjustments: omvendtAvgiftsplikt, 2400 control account, supplier party ----


@pytest.mark.asyncio
async def test_record_adjustment_blocks_omvendt_payables_and_supplier_on_tap_paa_krav(
    db: AsyncSession,
) -> None:
    """record_adjustment refuses omvendtAvgiftsplikt, account 2400, and suppliers on tapPåKrav."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1)
    )
    supplier = await ledger_parties.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name="Leverandør AS",
    )
    await db.flush()

    # Account 2400 cannot be used as contra account.
    with pytest.raises(InvalidAdjustmentError, match="kan ikke være motkonto"):
        await adjustments.record_adjustment(
            db,
            company=company,
            spesifikasjon=Spesifikasjon.JUSTERING,
            occurred_on=date(2026, 2, 10),
            tax_code="1",
            amount=Decimal("250.00"),
            description="Motkonto 2400",
            account_number=PAYABLES_ACCOUNT,
            created_by_user_id=user.id,
        )

    # Supplier party cannot be attached to 1500 in tapPåKrav.
    with pytest.raises(InvalidAdjustmentError, match="kunde"):
        await adjustments.record_adjustment(
            db,
            company=company,
            spesifikasjon=Spesifikasjon.TAP_PAA_KRAV,
            occurred_on=date(2026, 2, 10),
            tax_code="1",
            amount=Decimal("1250.00"),
            description="Tap med leverandør",
            party_pk=supplier.id,
            created_by_user_id=user.id,
        )

    # omvendtAvgiftsplikt company cannot post ordinary MVA spesifikasjon adjustments.
    company.vat_category = Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
    company.vat_period_type = PeriodType.TRE_MAANEDER.value
    await db.flush()
    with pytest.raises(InvalidAdjustmentError, match="omvendt avgiftsplikt"):
        await adjustments.record_adjustment(
            db,
            company=company,
            spesifikasjon=Spesifikasjon.UTTAK,
            occurred_on=date(2026, 2, 10),
            tax_code="3",
            amount=Decimal("1000.00"),
            description="Uttak under omvendt",
            created_by_user_id=user.id,
        )


# --- 8. Etterfakturering: no silent buyer reference injection & bank eligibility --


@pytest.mark.asyncio
async def test_etterfakturering_does_not_inject_new_party_reference_or_use_ineligible_bank(
    db: AsyncSession, tmp_path: Path
) -> None:
    """execute_etterfaktura matches preview (no silent default ref) and drops ineligible bank."""
    company, user = await _make_company(db, vat_registered=False, first_year=2026)
    # _make_company seeds primary bank account "12345678903"; add a second account
    # that we will later reclassify as non-invoice-eligible ("aksjemegler").
    old_bank = CompanyBankAccount(
        company_id=company.id,
        account="98765432103",
        label="Gammel driftskonto",
        is_primary=False,
        account_kind="norsk_bank",
    )
    db.add(old_bank)
    customer = await ledger_parties.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Referanse Kunde AS",
        orgnr="987654325",
        address_line="Kundeveien 2",
        postal_code="0151",
        city="Oslo",
        country="NO",
    )
    await db.flush()

    storage = LocalDocumentStorage(tmp_path / "etter-ref-bank")
    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer.id,
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        bank_account_pk=old_bank.id,
        lines=[
            faktura_service.LineInput(
                description="Tjeneste",
                quantity=Decimal("1"),
                unit_price=Decimal("60000.00"),
                tax_code="0",
            )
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
    assert original.buyer_reference is None

    # After original was issued, customer gains a default_buyer_reference and old_bank
    # is reclassified to non-invoice-eligible ("aksjemegler").
    customer.default_buyer_reference = "NY-REF-2026"
    old_bank.account_kind = "aksjemegler"
    await db.flush()

    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 2, 10),
    )
    result = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        due_date=date(2026, 3, 6),
        user_id=user.id,
        today=date(2026, 2, 20),
    )
    assert result.replacement.buyer_reference is None
    assert result.replacement.seller_bank_account == "12345678903"
