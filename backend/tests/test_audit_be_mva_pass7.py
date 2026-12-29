"""Pass 7 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- ``etterfakturering.execute_etterfaktura``: pre-seeds ``8060``/``8160`` FX
  gain/loss accounts strictly BEFORE locking ``FinancialYear`` rows when
  reallocating foreign-currency payments (preventing AB-BA lock inversion with
  ``kontoplan.create_account``) and handles empty ``settlement.payments`` safely
- ``_altinn_dialogs._extract_mva_receipts_from_dialogs``: rejects temporally
  impossible Dialogporten receipts (e.g. a Feb/Mar receipt without a year in
  its title for the previous year's 6. termin or annual return) so
  ``sync_mva_from_altinn`` never falsely closes an unfiled current-year term as
  ``annet_program``
- ``mva_helpers._term_applicable`` & ``_is_overdue``: enforce ``wound_up_on``
  and ``has_orgnr`` for ``omvendtAvgiftsplikt`` companies (matching
  ``frister/mva_deadlines.py``) so wound-up or orgnr-less companies are never
  flagged overdue / ``forfalt`` on post-dissolution or impossible quarters
- ``registration._list_etterfakturering_state``: excludes original invoices
  that already have a draft supplemental invoice from
  ``etterfakturering_candidates`` while keeping unissued drafts out of
  ``completed_etterfakturaer`` (matching ``etterfakturering`` validation)
- ``naering.guard_main_category``: lets unsupported categories (``kompensasjon``,
  ``eHandel``) return 422 ``unsupported_category`` instead of 409
  ``filed_lines_would_move`` on split-næring companies with filings
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import mva_helpers
from myntos.domain.altinn import dialoger
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT
from myntos.domain.ledger.models import Account, Company
from myntos.domain.mva import (
    _altinn_dialogs,
    altinn_import,
    etterfakturering,
    registration,
)
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations import norgesbank
from myntos.integrations.altinn.dialogporten import DialogSummary
from myntos.integrations.skatteetaten import mva_lookup
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _make_company,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Foreign-currency etterfakturering pre-seeds 8060/8160 before FY lock -----


@pytest.mark.asyncio
async def test_etterfakturering_fx_payment_reallocation_seeds_fx_accounts_before_fy_lock(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Foreign-currency etterfakturering with payments must seed 8060/8160 before FY locks."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        first_year=2026,
        orgnr=ORGNR,
    )
    company.address_line = "Storgata 1"
    company.postal_code = "0150"
    company.city = "Oslo"
    await db.flush()

    storage = LocalDocumentStorage(tmp_path)
    draft = await faktura_service.create_draft(
        db,
        company=company,
        buyer_name="Euro Kunde AS",
        buyer_orgnr="910000012",
        buyer_address_line="Kundeveien 2",
        buyer_postal_code="0151",
        buyer_city="Oslo",
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        currency_code="EUR",
        exchange_rate=Decimal("11.00"),
        exchange_rate_date=date(2026, 2, 10),
        lines=[
            faktura_service.LineInput(
                description="Konsulenttjenester",
                quantity=Decimal("1"),
                unit_price=Decimal("5000.00"),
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
    # Record a full EUR payment on the original 0 % invoice.
    await faktura_payments.register_payment(
        db,
        company=company,
        document_pk=original.id,
        paid_on=date(2026, 2, 15),
        paid_nok=Decimal("55000.00"),
        settled_foreign_amount=Decimal("5000.00"),
        created_by_user_id=user.id,
        today=date(2026, 2, 15),
    )
    await db.commit()

    # Remove 8060 and 8160 to simulate a legacy company chart before FX auto-seeding.
    await db.execute(
        delete(Account).where(
            Account.company_id == company.id,
            Account.account_number.in_((FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT)),
        )
    )
    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 2, 1),
    )
    await db.commit()

    # Return a different FX rate on replacement issue date so transfer posts to 8160.
    async def _fake_prefetch(_db: AsyncSession, *, currency_code: str, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency_code,
            kroner_per_unit=Decimal("11.50"),
            quoted_on=on,
        )

    monkeypatch.setattr(etterfakturering, "prefetch_norgesbank_rate", _fake_prefetch)

    events: list[str] = []
    orig_ensure_seeded = kontoplan.ensure_seeded_account
    orig_ensure_fy = ledger_service.ensure_financial_year

    async def _spy_ensure_seeded(*args: Any, **kwargs: Any) -> Account:
        num = kwargs.get("number")
        if num in (FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT):
            events.append(f"seed:{num}")
        return await orig_ensure_seeded(*args, **kwargs)

    async def _spy_ensure_fy(*args: Any, **kwargs: Any) -> Any:
        events.append("fy_lock")
        return await orig_ensure_fy(*args, **kwargs)

    monkeypatch.setattr(kontoplan, "ensure_seeded_account", _spy_ensure_seeded)
    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_ensure_fy)

    result = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=company,
        document_pk=original.id,
        tax_code="3",
        issue_date=date(2026, 3, 5),
        due_date=date(2026, 3, 19),
        user_id=user.id,
        today=date(2026, 3, 5),
    )
    assert result.payment_transfer_voucher is not None
    assert result.transferred_payment_amount == Decimal("5000.00")
    assert result.transferred_payment_nok == Decimal("57500.00")

    first_fy_idx = events.index("fy_lock")
    assert f"seed:{FX_GAIN_ACCOUNT}" in events[:first_fy_idx]
    assert f"seed:{FX_LOSS_ACCOUNT}" in events[:first_fy_idx]


# --- 2. Dialogporten temporal guard against prior-year receipts without year -----


def _make_dialog(
    *,
    dialog_id: str,
    title: str,
    summary: str,
    updated_at: datetime,
    orgnr: str = ORGNR,
) -> DialogSummary:
    return DialogSummary(
        dialog_id=dialog_id,
        org="skd",
        service_resource="urn:altinn:resource:skd-mva-melding",
        party=f"urn:altinn:organization:identifier-no:{orgnr}",
        title=title,
        summary=summary,
        sender_name="Skatteetaten",
        status="Completed",
        extended_status=None,
        created_at=updated_at,
        updated_at=updated_at,
        due_at=None,
        has_unopened_content=False,
        is_unread=False,
        from_service_owner_transmissions_count=1,
        altinn_url=f"https://af.altinn.no/inbox/{dialog_id}",
    )


def test_dialogporten_rejects_temporally_impossible_prior_year_receipts() -> None:
    """Year-less Feb/Mar receipts for prior-year 6. termin or annual return never match new year."""
    dialogs = (
        # Filed Feb 10, 2026 for Nov-Dec 2025, title omits year: MUST NOT match 2026 T6!
        _make_dialog(
            dialog_id="prior-t6",
            title="Kvittering for mva-melding 6. termin (november-desember)",
            summary="Mva-meldingen er mottatt.",
            updated_at=datetime(2026, 2, 10, 10, 0, tzinfo=UTC),
        ),
        # Filed Mar 15, 2026 for Jan-Feb 2026, title omits year: valid (after 2026-02-28)!
        _make_dialog(
            dialog_id="valid-t1",
            title="Kvittering for mva-melding 1. termin (januar-februar)",
            summary="Mva-meldingen er mottatt.",
            updated_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
        ),
        # Explicit year 2026 but dated Feb 2026 (before Nov 2026 start): impossible!
        _make_dialog(
            dialog_id="impossible-explicit-t6",
            title="Kvittering for mva-melding 6. termin 2026 (november-desember)",
            summary="Mva-meldingen er mottatt.",
            updated_at=datetime(2026, 2, 10, 10, 0, tzinfo=UTC),
        ),
    )
    bimonthly = _altinn_dialogs._extract_mva_receipts_from_dialogs(
        dialogs,
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.TO_MAANEDER,
        category=Meldingskategori.ALMINNELIG,
    )
    assert list(bimonthly.keys()) == [1]
    assert bimonthly[1].reference == "valid-t1"

    # Annual return filed Mar 10, 2026 for 2025 (no year in title): MUST NOT match 2026!
    annual_dialogs = (
        _make_dialog(
            dialog_id="prior-annual",
            title="Kvittering for levert årlig mva-melding",
            summary="Mva-meldingen er mottatt.",
            updated_at=datetime(2026, 3, 10, 9, 0, tzinfo=UTC),
        ),
    )
    annual = _altinn_dialogs._extract_mva_receipts_from_dialogs(
        annual_dialogs,
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.AAR,
        category=Meldingskategori.ALMINNELIG,
    )
    assert annual == {}


@pytest.mark.asyncio
async def test_sync_mva_from_altinn_in_2027_does_not_mark_2026_t6_from_2025_receipt(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Syncing 2026 in Jan 2027 must not close Nov-Dec 2026 from a Feb 2026 receipt for 2025."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
        orgnr=ORGNR,
    )

    async def _fake_dialogs(*_args: Any, **_kwargs: Any) -> dialoger.DialogerOversikt:
        return dialoger.DialogerOversikt(
            tilgjengelig=True,
            status="ok",
            status_melding=None,
            systembruker_godkjent=True,
            altinn_innboks_url="https://af.altinn.no",
            items=(
                _make_dialog(
                    dialog_id="feb-2026-receipt-for-2025-t6",
                    title="Kvittering for mva-melding 6. termin (november-desember)",
                    summary="Mva-meldingen er mottatt.",
                    updated_at=datetime(2026, 2, 10, 10, 0, tzinfo=UTC),
                ),
            ),
            has_next_page=False,
            continuation_token=None,
        )

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: False)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _s=None: False)
    monkeypatch.setattr(dialoger, "is_dialogporten_available", lambda _s=None: True)
    monkeypatch.setattr(dialoger, "list_for_company", _fake_dialogs)

    result = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2026,
        dry_run=False,
        user_id=user.id,
        today=date(2027, 1, 20),
    )
    assert result.marked_count == 0
    by_term = {row.termin: row for row in result.terms}
    assert by_term[6].altinn_status is None
    assert by_term[6].action == "ikke_levert"
    assert by_term[6].marked is False


# --- 3. Wound-up and orgnr-less omvendtAvgiftsplikt overdue / applicability ------


@pytest.mark.asyncio
async def test_omvendt_avgiftsplikt_wound_up_and_private_never_overdue(
    db: AsyncSession,
) -> None:
    """Wound-up and orgnr-less omvendtAvgiftsplikt companies must not flag invalid terms overdue."""
    wound_up_company, _ = await _make_company(
        db,
        vat_registered=False,
        first_year=2025,
        orgnr=ORGNR,
    )
    wound_up_company.vat_category = Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
    wound_up_company.vat_period_type = PeriodType.TRE_MAANEDER.value
    wound_up_company.wound_up_on = date(2025, 6, 30)
    await db.flush()

    q2_2025 = Termin(PeriodType.TRE_MAANEDER, 2025, 2)
    q3_2025 = Termin(PeriodType.TRE_MAANEDER, 2025, 3)
    today = date(2026, 4, 1)

    # Q2 2025 started before wound_up_on -> applicable and overdue.
    assert (
        mva_helpers._term_applicable(
            wound_up_company,
            q2_2025,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
            register_unit=None,
            has_records=False,
        )
        is True
    )
    assert (
        mva_helpers._is_overdue(
            wound_up_company,
            q2_2025,
            q2_2025.deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT),
            False,
            today,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
        )
        is True
    )

    # Q3 2025 starts after wound_up_on -> omitted (without records) and NEVER overdue.
    assert (
        mva_helpers._term_applicable(
            wound_up_company,
            q3_2025,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
            register_unit=None,
            has_records=False,
        )
        is False
    )
    assert (
        mva_helpers._is_overdue(
            wound_up_company,
            q3_2025,
            q3_2025.deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT),
            False,
            today,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
        )
        is False
    )

    # Private individual (no orgnr) with omvendtAvgiftsplikt is NEVER overdue.
    private_company = Company(
        organization_id=wound_up_company.organization_id,
        orgnr=None,
        name="Privatperson",
        vat_registered=False,
        vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        vat_period_type=PeriodType.TRE_MAANEDER.value,
    )
    assert (
        mva_helpers._is_overdue(
            private_company,
            q2_2025,
            q2_2025.deadline(Meldingskategori.OMVENDT_AVGIFTSPLIKT),
            False,
            today,
            category=Meldingskategori.OMVENDT_AVGIFTSPLIKT,
        )
        is False
    )


# --- 4. Draft supplemental invoice excluded from etterfakturering candidates -----


@pytest.mark.asyncio
async def test_registration_overview_excludes_invoice_with_draft_supplement(
    db: AsyncSession,
    tmp_path: Path,
) -> None:
    """An invoice with a draft supplemental invoice is excluded from candidates and completed."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        first_year=2026,
        orgnr=ORGNR,
    )
    company.address_line = "Storgata 1"
    company.postal_code = "0150"
    company.city = "Oslo"
    await db.flush()

    storage = LocalDocumentStorage(tmp_path)
    draft = await faktura_service.create_draft(
        db,
        company=company,
        buyer_name="Kunde AS",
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
                description="Utvikling",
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
        vat_registered_from=date(2026, 2, 1),
    )

    # Before draft supplement exists, original is offered as a candidate.
    before = await registration.get_registration_overview(
        db, company=company, as_of=date(2026, 3, 1)
    )
    assert [c.document_id for c in before.etterfakturering_candidates] == [original.id]
    assert before.completed_etterfakturaer == ()

    # Attach an unissued draft supplemental invoice referencing original.
    draft_supplement = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name="Kunde AS",
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        supplements_document_pk=original.id,
    )
    db.add(draft_supplement)
    await db.flush()

    after = await registration.get_registration_overview(
        db, company=company, as_of=date(2026, 3, 1)
    )
    assert after.etterfakturering_candidates == ()
    assert after.completed_etterfakturaer == ()


# --- 5. Split-næring unsupported category returns 422 instead of 409 -------------


def test_split_naering_unsupported_category_returns_422_not_409(client: TestClient) -> None:
    """Setting kompensasjon/eHandel on a split-næring company returns 422, never 409."""
    session = register(client, "audit-mva-p7-split@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Gård & Drift AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "vat_registered_from": "2025-01-01",
            "organisation_form": "AS",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Configure second melding (primaernaering) and close a 2025 term so
    # guard_main_category sees existing filings.
    second = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/andre-melding",
        json={
            "period_type": "aar",
            "valid_from": "2025-01-01",
            "accounts": ["3010"],
        },
    )
    assert second.status_code == 200, second.text

    marked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": 2025,
            "termin": 1,
            "filed_on": "2025-04-08",
        },
    )
    assert marked.status_code == 200, marked.text

    for unsupported in ("kompensasjon", "eHandel"):
        resp = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/mva/innstillinger",
            json={"category": unsupported},
        )
        assert resp.status_code == 422, f"{unsupported}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "unsupported_category"

    # Sanity: swapping to the valid other category still returns 409 filed_lines_would_move.
    swap = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/innstillinger",
        json={"category": "primaernaering"},
    )
    assert swap.status_code == 409, swap.text
    assert swap.json()["code"] == "filed_lines_would_move"
