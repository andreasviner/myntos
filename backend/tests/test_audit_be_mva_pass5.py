"""Pass 5 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- ``_unlinked_settlement._resolve_unlinked_settlement_owner``: filters out
  post-winding-up terms (``t.start > company.wound_up_on``) so a wound-up
  company's final-term unlinked settlement voucher resolves cleanly to that
  final term instead of colliding across all remaining terms of the year and
  misattributing onto the preceding term
- ``etterfakturering.preview_etterfaktura``: refreshes live ``Party`` buyer
  details (matching ``execute_etterfaktura`` / ``create_draft`` / ``issue``)
  and drops deleted/non-invoice-eligible ``original.bank_account_id`` so
  preview and execution always agree on compliance and buyer details
- ``etterfakturering.execute_etterfaktura``: verifies/auto-seeds replacement
  sales accounts strictly BEFORE acquiring ``FinancialYear`` / ``DocumentSeries``
  locks or issuing the credit note (preventing AB-BA lock inversion and failing
  fast on inactive accounts with zero credit note / PDF churn)
- ``adjustments`` & ``tilbakegaaende``: ensure seeded accounts (``7830``,
  ``3100``, ``2990``, ``2710``) strictly BEFORE locking ``FinancialYear`` rows
- ``tilbakegaaende.record_retroactive_claim``: rejects
  ``original_gross_amount == 0.00`` instead of bypassing ``vat_amt >= orig_gross``
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger import parties as ledger_parties
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OTHER_SHORT_TERM_DEBT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, CompanyBankAccount, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    adjustments,
    etterfakturering,
    registration,
    settlement,
    tilbakegaaende,
)
from myntos.domain.mva.codes import Spesifikasjon
from myntos.domain.mva.errors import InvalidAdjustmentError
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.tilbakegaaende import RetroactiveItemInput
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Unlinked settlement attribution for wound-up companies -------------------


@pytest.mark.asyncio
async def test_unlinked_settlement_on_wound_up_date_matches_final_term_only(
    db: AsyncSession,
) -> None:
    """An unlinked settlement dated on wound_up_on must resolve to the final term, not prior."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    # 6. termin 2025 sale + its own unlinked settlement dated 2025-12-31.
    await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2025, 11, 20),
        lines=[
            ("1920", Decimal("12500.00"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("10000.00"), "3", ZERO, Decimal("2500.00")),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("2500.00"), None, None, None),
        ],
    )
    tx_2025_settle = await _post_manual_tx(
        db,
        company,
        journal_id="IMPORT",
        tx_date=date(2025, 12, 31),
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("2500.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("2500.00"), None, None, None),
        ],
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        description="Mva-oppgjør",
    )
    assert tx_2025_settle.source_document_id is None

    # 1. termin 2026 sale + unlinked settlement on the winding-up date 2026-02-15.
    await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 2, 10),
        lines=[
            ("1920", Decimal("5000.00"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("4000.00"), "3", ZERO, Decimal("1000.00")),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("1000.00"), None, None, None),
        ],
    )
    tx_2026_settle = await _post_manual_tx(
        db,
        company,
        journal_id="IMPORT",
        tx_date=date(2026, 2, 15),
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("1000.00"), None, None, None),
        ],
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        description="Mva-oppgjør",
    )
    assert tx_2026_settle.source_document_id is None

    company.wound_up_on = date(2026, 2, 15)
    await db.flush()

    rem_2026_t1 = await settlement.to_settle(db, company, Termin(PeriodType.TO_MAANEDER, 2026, 1))
    rem_2025_t6 = await settlement.to_settle(db, company, Termin(PeriodType.TO_MAANEDER, 2025, 6))
    assert rem_2026_t1.output == ZERO
    assert rem_2026_t1.input == ZERO
    assert rem_2025_t6.output == ZERO
    assert rem_2025_t6.input == ZERO
    assert await settlement.unsettled_terms(db, company, 2026) == []
    assert await settlement.unsettled_terms(db, company, 2025) == []


# --- 2. Etterfakturering preview/execute parity & fail-fast account checks ------


@pytest.mark.asyncio
async def test_etterfakturering_preview_refreshes_live_party_and_drops_ineligible_bank(
    db: AsyncSession, tmp_path: Path
) -> None:
    """Preview must reflect updated Party details and ignore non-invoice-eligible bank accounts."""
    company, user = await _make_company(db, vat_registered=False, first_year=2026)
    storage = LocalDocumentStorage(tmp_path / "etter-p5-party")

    customer = await ledger_parties.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Gammelt Kundenavn AS",
        orgnr="987654325",
        address_line="Storgata 1",
        postal_code="0150",
        city="Oslo",
        country="NO",
    )
    old_bank = CompanyBankAccount(
        company_id=company.id,
        account="98765432103",
        label="Midlertidig konto",
        is_primary=False,
        ocr_enabled=True,
        account_kind="norsk_bank",
    )
    db.add(old_bank)
    await db.flush()
    await db.refresh(company, attribute_names=["bank_accounts"])

    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer.id,
        bank_account_pk=old_bank.id,
        payment_reference_auto=True,
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        lines=[
            faktura_service.LineInput(
                description="Rådgivning",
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
        db, company=company, vat_registered_from=date(2026, 2, 10)
    )

    # Simulate an older invoice whose buyer snapshot lacked address & orgnr
    # before the customer record was updated, AND rename the customer on Party.
    original.buyer_address_line = None
    original.buyer_postal_code = None
    original.buyer_city = None
    original.buyer_orgnr = None
    customer.name = "Oppdatert Kundenavn AS"
    customer.address_line = "Nyveien 9"
    customer.postal_code = "0250"
    customer.city = "Oslo"

    # Reclassify original's bank account as non-invoice-eligible (brokerage);
    # the primary bank account has ocr_enabled=False so auto-KID should emit an
    # OCR warning in preview (just like execute_etterfaktura / issue).
    old_bank.account_kind = "aksjemegler"
    await db.flush()
    await db.refresh(company, attribute_names=["bank_accounts"])

    preview_ocr = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        today=date(2026, 2, 20),
    )
    # Live party name is reflected (not stale original.buyer_name), and missing
    # buyer address/orgnr on original did not falsely block because Party has them.
    assert preview_ocr.buyer_name == "Oppdatert Kundenavn AS"
    assert preview_ocr.can_proceed is True
    assert not any(v.field.startswith("buyer_") for v in preview_ocr.blocking)
    # Preview also flagged the OCR mismatch against the fallback primary bank
    # account (instead of silently using the now-ineligible old_bank.ocr_enabled=True).
    assert any(v.field == "payment_reference" for v in preview_ocr.warnings)

    # Reverse direction: if the live Party loses address & orgnr even though
    # original's stale snapshot still had them, preview must catch the blocker
    # upfront instead of letting execute_etterfaktura fail mid-issue.
    original.buyer_address_line = "Gammelgate 1"
    saved_orgnr = customer.orgnr
    customer.address_line = None
    customer.postal_code = None
    customer.orgnr = None
    await db.flush()

    preview_missing_party = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        today=date(2026, 2, 20),
    )
    assert preview_missing_party.can_proceed is False
    assert any(v.field == "buyer_address_line" for v in preview_missing_party.blocking)

    # Restore live Party details and enable OCR on the fallback primary bank
    # account so preview has zero OCR warnings and execution succeeds cleanly.
    customer.address_line = "Nyveien 9"
    customer.postal_code = "0250"
    customer.orgnr = saved_orgnr
    for acc in company.bank_accounts:
        if acc.is_primary:
            acc.ocr_enabled = True
    await db.flush()

    preview_ok = await etterfakturering.preview_etterfaktura(
        db,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        today=date(2026, 2, 20),
    )
    assert preview_ok.can_proceed is True
    assert not any(v.field == "payment_reference" for v in preview_ok.warnings)
    assert preview_ok.buyer_name == "Oppdatert Kundenavn AS"

    executed = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 2, 20),
        user_id=user.id,
        today=date(2026, 2, 20),
    )
    assert executed.replacement.buyer_name == "Oppdatert Kundenavn AS"
    assert executed.replacement.bank_account_id is None


@pytest.mark.asyncio
async def test_etterfakturering_execute_checks_accounts_before_financial_year_and_credit_note(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """execute_etterfaktura fails fast on inactive 3000 before locking FY or crediting."""
    company, user = await _make_company(db, vat_registered=False, first_year=2026)
    storage = LocalDocumentStorage(tmp_path / "etter-p5-acct")

    customer = await ledger_parties.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Kunde AS",
        orgnr="987654325",
        address_line="Storgata 1",
        postal_code="0150",
        city="Oslo",
        country="NO",
    )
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
        db, company=company, vat_registered_from=date(2026, 2, 10)
    )

    acc_3000 = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "3000")
    )
    assert acc_3000 is not None
    acc_3000.is_active = False
    await db.flush()

    credit_called = False
    orig_credit = faktura_service.credit_note

    async def _spy_credit(*args: Any, **kwargs: Any) -> SalesDocument:
        nonlocal credit_called
        credit_called = True
        return await orig_credit(*args, **kwargs)

    monkeypatch.setattr(etterfakturering, "credit_note", _spy_credit)

    with pytest.raises(InactiveAccountError):
        await etterfakturering.execute_etterfaktura(
            db,
            storage,
            company=company,
            document_pk=original.id,
            tax_code="3",
            issue_date=date(2026, 2, 20),
            user_id=user.id,
            today=date(2026, 2, 20),
        )
    assert credit_called is False


# --- 3. Canonical lock ordering (ensure_seeded_account before ensure_financial_year)


@pytest.mark.asyncio
async def test_mva_write_paths_ensure_seeded_accounts_before_financial_year_lock(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adjustment, code-6 reclass, term-transfer, and § 8-6 seed accounts before FY lock."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1), first_year=2026
    )
    # Remove seeded 7830, 3100, 2990, and 2710 so each path must invoke ensure_seeded_account.
    await db.execute(
        delete(Account).where(
            Account.company_id == company.id,
            Account.account_number.in_(
                ("7830", "3100", OTHER_SHORT_TERM_DEBT_ACCOUNT, INPUT_VAT_ACCOUNT)
            ),
        )
    )
    await db.flush()

    events: list[str] = []
    orig_seed = kontoplan.ensure_seeded_account
    orig_fy = ledger_service.ensure_financial_year

    async def _spy_seed(*args: Any, **kwargs: Any) -> Account:
        events.append(f"seed:{kwargs.get('number', args[2] if len(args) > 2 else '?')}")
        return await orig_seed(*args, **kwargs)

    async def _spy_fy(*args: Any, **kwargs: Any) -> Any:
        events.append("fy")
        return await orig_fy(*args, **kwargs)

    monkeypatch.setattr(kontoplan, "ensure_seeded_account", _spy_seed)
    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_fy)

    # 1. record_retroactive_claim (seeds 2710 before FY lock)
    events.clear()
    await tilbakegaaende.record_retroactive_claim(
        db,
        company=company,
        occurred_on=date(2026, 1, 15),
        items=[
            RetroactiveItemInput(
                account_number="6500",
                tax_code="1",
                vat_amount=Decimal("250.00"),
                description="Verktøy før registrering",
            )
        ],
        created_by_user_id=user.id,
    )
    assert events.index(f"seed:{INPUT_VAT_ACCOUNT}") < events.index("fy")

    # 2. record_adjustment (tapPåKrav seeds 7830 before FY lock)
    events.clear()
    await adjustments.record_adjustment(
        db,
        company=company,
        spesifikasjon=Spesifikasjon.TAP_PAA_KRAV,
        occurred_on=date(2026, 2, 10),
        tax_code="1",
        amount=Decimal("1250.00"),
        description="Tap på fordring",
        created_by_user_id=user.id,
    )
    assert events.index("seed:7830") < events.index("fy")

    # 3. record_code6_reclassification (seeds 3100 before FY lock)
    events.clear()
    await adjustments.record_code6_reclassification(
        db,
        company=company,
        occurred_on=date(2026, 2, 12),
        amount=Decimal("5000.00"),
        description="Omsetning utenfor mva-loven",
        created_by_user_id=user.id,
    )
    assert events.index("seed:3100") < events.index("fy")

    # 4. record_term_transfer (seeds 2990 before FY lock)
    events.clear()
    await adjustments.record_term_transfer(
        db,
        company=company,
        from_date=date(2026, 2, 15),
        to_date=date(2026, 3, 15),
        tax_code="3",
        basis=Decimal("1000.00"),
        description="Flytt mellom terminer",
        created_by_user_id=user.id,
    )
    assert events.index(f"seed:{OTHER_SHORT_TERM_DEBT_ACCOUNT}") < events.index("fy")


# --- 4. Tilbakegående § 8-6 rejects zero original_gross_amount -------------------


@pytest.mark.asyncio
async def test_tilbakegaaende_rejects_zero_original_gross_amount(db: AsyncSession) -> None:
    """Explicit original_gross_amount=0.00 must be rejected instead of bypassing vat < gross."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1), first_year=2026
    )
    with pytest.raises(InvalidAdjustmentError, match="lavere enn opprinnelig kjøpsbeløp"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 2, 1),
            items=[
                RetroactiveItemInput(
                    account_number="6500",
                    tax_code="1",
                    vat_amount=Decimal("250.00"),
                    original_gross_amount=Decimal("0.00"),
                    description="Ugyldig 0 kr brutto",
                )
            ],
            created_by_user_id=user.id,
        )
