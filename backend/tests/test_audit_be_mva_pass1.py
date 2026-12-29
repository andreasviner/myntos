"""Pass 1 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- Post-I/O Company refresh, target revalidation, and settlement link preservation
  in ``mva_filing._submit_validated_filing`` and ``mva_helpers.lock_company_and_mva_filing``
- ``mva_overview`` settings lock & ``2711`` inclusion in ``GET /mva/termin`` reconciliation
- ``mva_elsewhere`` bulk-year idempotency & locking
- ``adjustments._check_amount`` Decimal finiteness/overflow bounds across adjustments,
  code-6 reclassifications, termin transfers, and § 8-6 retroactive claims
- ``tilbakegaaende`` rejection of non-purchase source vouchers and VAT >= gross
- ``_altinn_xml`` line-count cap and ``spesifikasjon`` length bound; ``melding``
  9-digit orgnr validation, whitespace merknad omission, and ``ROUND_HALF_UP``
- ``frister/mva_deadlines`` isolation of ``omvendtAvgiftsplikt`` from ordinary VAT schedules
- ``mva_justering`` split-næring ``termin_label`` resolution on POST responses
- ``mva_lookups`` local register fallback honoring ``vat_registered_until``
- Defense-in-depth draft-reversal filtering (``payments``, ``elsewhere``) and
  RFC 5545 control-character sanitization (``calendar_feed``)
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import mva_filing, mva_helpers
from myntos.domain.frister import calendar_feed
from myntos.domain.frister import service as frister_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    IMPORT_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    _altinn_xml,
    adjustments,
    altinn_import,
    elsewhere,
    melding,
    naering,
    payments,
    registration,
    settlement,
    tilbakegaaende,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import (
    InvalidAdjustmentError,
    MeldingNotBuildableError,
    NotVatRegisteredError,
)
from myntos.domain.mva.melding import MELDING_NAMESPACE
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.tilbakegaaende import RetroactiveItemInput
from myntos.integrations.altinn.instances import Instance, InstanceRef
from myntos.integrations.skatteetaten import mva as mva_integration
from myntos.integrations.skatteetaten import mva_lookup
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _add_filing,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Filing post-I/O TOCTOU & settlement link preservation ---------------------


@pytest.mark.asyncio
async def test_submit_validated_filing_refreshes_company_and_blocks_post_io_deregistration(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deregistration during ID-porten token exchange must stop submission before Altinn."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    setup = await naering.load(db, company)
    chosen = setup.main
    termin = chosen.termin(2025, 1)
    built = await mva_service.build_melding(db, company, termin, chosen, setup)
    filing = MvaFiling(
        company_id=company.id,
        year=termin.year,
        period_type=termin.period_type.value,
        period_index=termin.index,
        category=chosen.category.value,
        status=FilingStatus.VALIDERT.value,
        reference=f"ref-{uuid.uuid4().hex[:8]}",
        content_hash=mva_service.content_hash(built),
        fastsatt_merverdiavgift=built.fastsatt_merverdiavgift,
        lines=[],
        melding_xml=melding.melding_xml(built, reference="r1", system_version="0.1").decode(),
        validation_xml="<valideringsresultat/>",
        validation_status="ingen avvik",
        altinn_instance_id=None,
    )
    db.add(filing)
    await db.commit()

    class _FakeToken:
        value = "altinn-tok"

    async def _deregistering_exchange(_token: str) -> _FakeToken:
        # Simulate another worker clearing vat_registered while HTTP exchange ran.
        await db.execute(
            text("UPDATE company SET vat_registered = 0 WHERE id = :cid"),
            {"cid": company.id},
        )
        await db.commit()
        return _FakeToken()

    create_called = False

    class _GuardClient:
        async def create_instance(self, **_kw: Any) -> Any:
            nonlocal create_called
            create_called = True
            raise AssertionError("create_instance must never be called after deregistration")

    monkeypatch.setattr("myntos.api.v1.mva.exchange_id_porten_token", _deregistering_exchange)

    with pytest.raises(NotVatRegisteredError):
        await mva_filing._submit_validated_filing(
            db,
            LocalDocumentStorage(tmp_path / "mva-dereg"),
            company=company,
            user=user,
            filing=filing,
            current=built,
            termin=termin,
            chosen=chosen,
            setup=setup,
            orgnr=ORGNR,
            client=_GuardClient(),  # type: ignore[arg-type]
            government_token="idp-tok",
        )
    assert create_called is False


@pytest.mark.asyncio
async def test_submit_validated_filing_preserves_concurrent_settlement_pk(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If fetch_feedback already linked settlement_transaction_pk, submit must not clear it."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    setup = await naering.load(db, company)
    chosen = setup.main
    termin = chosen.termin(2025, 1)
    built = await mva_service.build_melding(db, company, termin, chosen, setup)
    existing_sett = await _post_manual_tx(
        db,
        company,
        journal_id="MVA",
        tx_date=date(2025, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("250.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("250.00"), None, None, None),
        ],
    )
    filing = MvaFiling(
        company_id=company.id,
        year=termin.year,
        period_type=termin.period_type.value,
        period_index=termin.index,
        category=chosen.category.value,
        status=FilingStatus.VALIDERT.value,
        reference=f"ref-{uuid.uuid4().hex[:8]}",
        content_hash=mva_service.content_hash(built),
        fastsatt_merverdiavgift=built.fastsatt_merverdiavgift,
        lines=[],
        melding_xml=melding.melding_xml(built, reference="r2", system_version="0.1").decode(),
        validation_xml="<valideringsresultat/>",
        validation_status="ingen avvik",
        altinn_instance_id=None,
    )
    db.add(filing)
    await db.commit()
    existing_sett_id = existing_sett.id
    filing_pk = filing.id

    class _FakeToken:
        value = "altinn-tok"

    monkeypatch.setattr(
        "myntos.api.v1.mva.exchange_id_porten_token",
        AsyncMock(return_value=_FakeToken()),
    )

    ref = InstanceRef(party_id=5001, instance_guid="00000000-0000-0000-0000-000000000001")
    fake_inst = Instance(
        ref=ref,
        data=(),
        current_task=None,
        process_ended=True,
        raw={},
    )

    class _OkClient:
        async def create_instance(self, **_kw: Any) -> Instance:
            return fake_inst

        async def upload_melding(self, *_a: Any, **_kw: Any) -> None:
            return None

        async def submit(self, *_a: Any, **_kw: Any) -> None:
            return None

        async def feedback(self, *_a: Any, **_kw: Any) -> mva_integration.MvaFeedback:
            return mva_integration.MvaFeedback(instance=fake_inst, documents={})

    real_lock = mva_helpers.lock_company_and_mva_filing
    lock_calls = 0

    async def _simulating_lock(session: AsyncSession, comp: Company, fid: int) -> MvaFiling:
        nonlocal lock_calls
        lock_calls += 1
        # On the 4th lock (right before settlement posting), simulate a concurrent
        # fetch_feedback having already posted and linked settlement_transaction_pk.
        if lock_calls == 4:
            await session.execute(
                text("UPDATE mva_filing SET settlement_transaction_pk = :spk WHERE id = :fid"),
                {"spk": existing_sett_id, "fid": fid},
            )
            await session.commit()
        return await real_lock(session, comp, fid)

    monkeypatch.setattr(mva_filing, "lock_company_and_mva_filing", _simulating_lock)
    post_settlement_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(mva_service, "post_settlement", post_settlement_mock)

    await mva_filing._submit_validated_filing(
        db,
        LocalDocumentStorage(tmp_path / "mva-sett-race"),
        company=company,
        user=user,
        filing=filing,
        current=built,
        termin=termin,
        chosen=chosen,
        setup=setup,
        orgnr=ORGNR,
        client=_OkClient(),  # type: ignore[arg-type]
        government_token="idp-tok",
    )

    reloaded = await mva_service.get_filing(db, company, filing_pk)
    assert reloaded.settlement_transaction_pk == existing_sett_id
    post_settlement_mock.assert_not_awaited()


# --- 2. Decimal overflow & precision bounds in adjustments & tilbakegående --------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_amount",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("1E+27"),
        Decimal("1E+16"),
        Decimal("1000000000000.00"),
    ],
)
async def test_adjustments_and_retroactive_reject_unbounded_or_nonfinite_decimals(
    db: AsyncSession,
    bad_amount: Decimal,
) -> None:
    """Oversized or non-finite Decimals raise 422 InvalidAdjustmentError, never 500."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1)
    )
    for kind, code in (
        (Spesifikasjon.UTTAK, "3"),
        (Spesifikasjon.TAP_PAA_KRAV, "1"),
        (Spesifikasjon.JUSTERING, "1"),
        (Spesifikasjon.TILBAKEFOERING, "1"),
    ):
        with pytest.raises(InvalidAdjustmentError):
            await adjustments.record_adjustment(
                db,
                company=company,
                spesifikasjon=kind,
                occurred_on=date(2026, 2, 10),
                tax_code=code,
                amount=bad_amount,
                description="Overflow test",
                created_by_user_id=user.id,
            )

    with pytest.raises(InvalidAdjustmentError):
        await adjustments.record_code6_reclassification(
            db,
            company=company,
            occurred_on=date(2026, 2, 10),
            amount=bad_amount,
            description="Overflow kode 6",
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAdjustmentError):
        await adjustments.record_term_transfer(
            db,
            company=company,
            from_date=date(2026, 2, 10),
            to_date=date(2026, 3, 10),
            tax_code="3",
            basis=bad_amount,
            description="Overflow flytting",
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAdjustmentError):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 2, 10),
            items=[
                RetroactiveItemInput(
                    account_number="6800",
                    tax_code="12",
                    vat_amount=bad_amount,
                    description="Overflow § 8-6",
                )
            ],
            created_by_user_id=user.id,
        )


@pytest.mark.asyncio
async def test_adjustment_accepts_scientific_notation_within_bounds(db: AsyncSession) -> None:
    """Finite scientific-notation Decimal within bounds normalizes to 2 decimals cleanly."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1)
    )
    tx = await adjustments.record_adjustment(
        db,
        company=company,
        spesifikasjon=Spesifikasjon.JUSTERING,
        occurred_on=date(2026, 2, 10),
        tax_code="1",
        amount=Decimal("1E+3"),
        description="Scientific valid",
        created_by_user_id=user.id,
    )
    assert tx.posted_at is not None


# --- 3. Tilbakegående § 8-6 non-purchase voucher & manual gross check -------------


@pytest.mark.asyncio
async def test_tilbakegaaende_rejects_non_purchase_source_and_manual_vat_ge_gross(
    db: AsyncSession,
) -> None:
    """A sales/bank voucher with zero cost/asset debits cannot be claimed under § 8-6."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 3, 1)
    )
    sales_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 1, 15),
        lines=[
            ("1500", Decimal("10000.00"), ZERO, None, None, None),
            ("3100", ZERO, Decimal("10000.00"), "0", None, None),
        ],
    )
    with pytest.raises(InvalidAdjustmentError, match="ingen kostnads- eller eiendelslinjer"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 3, 10),
            items=[
                RetroactiveItemInput(
                    source_transaction_id=sales_tx.id,
                    account_number="6800",
                    tax_code="1",
                    vat_amount=Decimal("2000.00"),
                    description="Salgsbilag som kjøp",
                )
            ],
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAdjustmentError, match="lavere enn opprinnelig kjøpsbeløp"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 3, 10),
            items=[
                RetroactiveItemInput(
                    account_number="6800",
                    tax_code="1",
                    vat_amount=Decimal("500.00"),
                    original_gross_amount=Decimal("500.00"),
                    description="Manuell mva lik brutto",
                )
            ],
            created_by_user_id=user.id,
        )


# --- 4. XML bounds, orgnr validation, whitespace merknad, ROUND_HALF_UP -----------


def test_altinn_xml_caps_line_count_and_spesifikasjon_length() -> None:
    """Uploaded MVA XML refuses > MAX_MVA_XML_LINES lines and bounds spesifikasjon length."""
    too_many = "".join(
        "<mvaSpesifikasjonslinje><mvaKode>1</mvaKode><merverdiavgift>-1</merverdiavgift>"
        "</mvaSpesifikasjonslinje>"
        for _ in range(_altinn_xml.MAX_MVA_XML_LINES + 1)
    )
    oversized_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>2026</aar>
    </skattleggingsperiode>
    <fastsattMerverdiavgift>-501</fastsattMerverdiavgift>
    {too_many}
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()

    with pytest.raises(MeldingNotBuildableError, match="for mange linjer"):
        altinn_import.parse_mva_melding_xml(oversized_xml, expected_orgnr=ORGNR)

    long_spes = "x" * 300
    long_spes_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>2026</aar>
    </skattleggingsperiode>
    <fastsattMerverdiavgift>-100</fastsattMerverdiavgift>
    <mvaSpesifikasjonslinje>
      <mvaKode>1</mvaKode>
      <spesifikasjon>{long_spes}</spesifikasjon>
      <merverdiavgift>-100</merverdiavgift>
    </mvaSpesifikasjonslinje>
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()

    parsed = altinn_import.parse_mva_melding_xml(long_spes_xml, expected_orgnr=ORGNR)
    assert parsed.lines[0].spesifikasjon is not None
    assert len(parsed.lines[0].spesifikasjon) == 128


def test_melding_xml_validates_orgnr_strips_blank_merknad_and_rounds_half_up() -> None:
    """melding_xml/envelope_xml require 9 ASCII digits; blank merknad omitted; half-up."""
    assert melding.format_amount(Decimal("2.50")) == "3"
    assert melding.format_amount(Decimal("-2.50")) == "-3"

    termin = Termin(PeriodType.TO_MAANEDER, 2026, 1)
    for bad_orgnr in (None, "", "12345", "91000000A", "910 000 004", "٩١٠٠٠٠٠٠٤"):
        bad_m = melding.build(
            [], termin=termin, category=Meldingskategori.ALMINNELIG, orgnr=bad_orgnr
        )
        with pytest.raises(melding.MeldingError, match="9-sifret organisasjonsnummer"):
            melding.melding_xml(bad_m, reference="r", system_version="1.0")
        with pytest.raises(melding.MeldingError, match="9-sifret organisasjonsnummer"):
            melding.envelope_xml(
                bad_m, created_by="Test", created_at=datetime(2026, 3, 1, tzinfo=UTC)
            )

    good_m = melding.build([], termin=termin, category=Meldingskategori.ALMINNELIG, orgnr=ORGNR)
    xml_bytes = melding.melding_xml(
        good_m, reference="r", system_version="1.0", merknad="\x00   \t\n  "
    )
    assert b"<merknad>" not in xml_bytes


# --- 5. Frister mva_deadlines isolates omvendtAvgiftsplikt from ordinary VAT ------


@pytest.mark.asyncio
async def test_frister_isolates_omvendt_filings_from_ordinary_mva_schedule(
    db: AsyncSession,
) -> None:
    """Closed Q1 omvendtAvgiftsplikt must not hijack 2026 alminnelig deadlines or 2. termin."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        vat_period_type="treMaaneder",
        vat_category="omvendtAvgiftsplikt",
    )
    # Book a March reverse-charge code 87 entry and close Q1 under omvendtAvgiftsplikt.
    await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 3, 15),
        lines=[
            ("6800", Decimal("1250.00"), ZERO, "87", Decimal("250.00"), ZERO),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("250.00"), None, None, None),
            ("1920", ZERO, Decimal("1000.00"), None, None, None),
        ],
    )
    q1 = Termin(PeriodType.TRE_MAANEDER, 2026, 1)
    q1_sett = await settlement.post_settlement(
        db, company=company, termin=q1, created_by_user_id=user.id
    )
    assert q1_sett is not None
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("250.00"),
        settlement_transaction_pk=q1_sett.id,
    )

    # Company registers for ordinary two-monthly VAT from 2026-04-01 (no April postings).
    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 4, 1),
        vat_period_type="toMaaneder",
        vat_category="alminnelig",
    )

    # Evaluate deadlines on 2026-07-01 (after 2. termin Mar-Apr due 2026-06-10).
    res = await frister_service.for_company(db, company, date(2026, 7, 1))
    mva_frister = [f for f in res.frister if f.kind.value == "mva_melding" and f.year == 2026]
    # Must show two-monthly ordinary terms (3. termin mai-juni, 4. termin jul-aug, etc.),
    # never quarterly terms from the earlier omvendtAvgiftsplikt filing.
    assert any("mai-juni" in f.label for f in mva_frister)
    assert not any("april-juni" in f.label or "juli-september" in f.label for f in mva_frister)
    # 2. termin (mars-april) had ONLY the March code-87 entry already closed under Q1 omvendt,
    # so it must NOT show as an overdue non-zero return on /frister/.
    assert not any(f.termin == 2 and f.is_overdue(date(2026, 7, 1)) for f in mva_frister)


# --- 6. API: split-næring termin_label on POST, 2711 input_account, local fallback -


def test_api_split_naering_ompostering_labels_2711_reconciliation_and_register_fallback(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify split-næring POST labels, 2711 in /mva/termin, and deregistered local fallback."""
    session = register(client, "audit-mva-p1@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000020",
            "name": "Audit MVA AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "vat_registered_from": "2025-01-01",
            "organisation_form": "AS",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Seed account 2711 through kontoplan.
    acc_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={
            "number": IMPORT_INPUT_VAT_ACCOUNT,
            "description": "Inngående mva innførsel",
            "account_type": "gjeld",
        },
    )
    assert acc_resp.status_code == 201, acc_resp.text
    # Set up second melding (primærnæring, annual) on account 3020.
    sec = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/andre-melding",
        json={"period_type": "aar", "valid_from": "2025-01-01", "accounts": ["3020"]},
    )
    assert sec.status_code == 200

    # POST terminflytting across 2025 -> 2026 on annual account 3020 returns
    # "Hele 2025" / "Hele 2026".
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/terminflytting",
        json={
            "from_date": "2025-12-15",
            "to_date": "2026-01-15",
            "tax_code": "33",
            "basis": "1000.00",
            "account_number": "3020",
            "description": "Flytt årsoppgjør",
        },
    )
    assert tr.status_code == 201, tr.text
    tr_body = tr.json()
    assert tr_body["from_termin_label"] == "Hele 2025"
    assert tr_body["to_termin_label"] == "Hele 2026"
    assert tr_body["description"] == "Flytt årsoppgjør"

    # POST code-6 reclassification on annual account 3020 returns "Hele 2025"
    # on create and reverse.
    c6 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6",
        json={
            "occurred_on": "2025-06-10",
            "amount": "500.00",
            "account_number": "3020",
            "description": "Kode 6 år",
        },
    )
    assert c6.status_code == 201, c6.text
    assert c6.json()["termin_label"] == "Hele 2025"
    c6_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/omsetning-kode6/{c6.json()['id']}/reversering",
    )
    assert c6_rev.status_code == 201, c6_rev.text
    assert c6_rev.json()["termin_label"] == "Hele 2025"

    # Book a customs declaration in 2. termin (code 81 -> 2700 output + 2711 import_input) and
    # verify GET /mva/termin reports 2711 inside reconciliation.input_account with 0.00 difference.
    decl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TVINN-2026-0001",
            "declaration_date": "2026-03-20",
            "supplier_name": "Foreign Supplier GmbH",
            "currency": "NOK",
            "customs_value_nok": "1000.00",
            "mva_code": "81",
        },
    )
    assert decl.status_code == 201, decl.text
    decl_id = decl.json()["id"]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor",
        json={},
    )
    assert booked.status_code == 200, booked.text

    term_resp = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=2")
    assert term_resp.status_code == 200
    rec = term_resp.json()["reconciliation"]
    assert Decimal(rec["output_account"]) == Decimal("250.00")
    assert Decimal(rec["input_account"]) == Decimal("250.00")
    assert Decimal(rec["difference"]) == ZERO

    # Bulk mark_year_filed_elsewhere is serialized under company lock and stays idempotent.
    mark_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/aar/annet-program",
        json={"aar": 2025},
    )
    assert mark_1.status_code == 200, mark_1.text
    assert mark_1.json()["marked_count"] == 6
    mark_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/aar/annet-program",
        json={"aar": 2025},
    )
    assert mark_2.status_code == 200, mark_2.text
    assert mark_2.json()["marked_count"] == 0
    assert mark_2.json()["skipped_count"] == 6

    # Local registerstatus fallback must honor vat_registered_until when deregistered.
    patch_comp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"vat_registered": False, "vat_registered_until": "2025-12-31"},
    )
    assert patch_comp.status_code == 200, patch_comp.text
    monkeypatch.setattr(mva_lookup, "is_register_configured", lambda _s=None: False)
    reg_resp = client.get(f"/api/v1/companies/{cid}/mva/registerstatus")
    assert reg_resp.status_code == 200
    reg_body = reg_resp.json()
    assert reg_body["registered"] is False
    assert reg_body["deregistration_date"] == "2025-12-31"


# --- 7. Defense-in-depth: unposted draft reversals & ICS control characters -------


@pytest.mark.asyncio
async def test_unposted_draft_reversals_do_not_hide_payments_or_elsewhere_proposals(
    db: AsyncSession,
) -> None:
    """Draft (unposted) reversal rows must never suppress posted 2740 payments or proposals."""
    company, _user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 1, 1)
    )
    filing = await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("1000.00"),
    )
    pay_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 3, 20),
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("1000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("1000.00"), None, None, None),
        ],
    )
    # Create an UNPOSTED draft reversal pointing at pay_tx.
    draft_rev = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 3, 21),
        lines=[
            ("1920", Decimal("1000.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("1000.00"), None, None, None),
        ],
        post=False,
    )
    draft_rev.reverses_transaction_pk = pay_tx.id
    await db.flush()

    paid_map = await payments.payments(db, company, [filing])
    assert paid_map[filing.id].unpaid == ZERO
    paid_by = paid_map[filing.id].paid_by
    assert paid_by is not None
    assert paid_by.voucher_pk == pay_tx.id

    # Imported settlement voucher for T2 with an UNPOSTED draft reversal still generates a proposal.
    imp_tx = await _post_manual_tx(
        db,
        company,
        journal_id=IMPORT_JOURNAL_ID,
        tx_date=date(2026, 4, 30),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("500.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("500.00"), None, None, None),
        ],
    )
    draft_imp_rev = await _post_manual_tx(
        db,
        company,
        journal_id=IMPORT_JOURNAL_ID,
        tx_date=date(2026, 4, 30),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("500.00"), ZERO, None, None, None),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("500.00"), None, None, None),
        ],
        post=False,
    )
    draft_imp_rev.reverses_transaction_pk = imp_tx.id
    await db.flush()

    setup = await naering.load(db, company)
    summaries = await mva_service.year_overview(db, company, 2026, setup.main, setup)
    found = await elsewhere.proposals(db, company, summaries, setup)
    assert 2 in found
    assert found[2].voucher_pk == imp_tx.id


def test_calendar_feed_escape_ics_text_strips_control_chars_and_unicode_newlines() -> None:
    """escape_ics_text strips RFC 5545 forbidden control chars and normalizes U+2028/U+2029."""
    raw = "Acme\x00\x07\x1f\x7f AS\u2028Line2\u2029Line3\u0085Line4;comma,slash\\"
    escaped = calendar_feed.escape_ics_text(raw)
    assert "\x00" not in escaped
    assert "\x07" not in escaped
    assert "\x1f" not in escaped
    assert "\x7f" not in escaped
    assert "\u2028" not in escaped
    assert "\u2029" not in escaped
    assert "\u0085" not in escaped
    assert escaped == r"Acme AS\nLine2\nLine3\nLine4\;comma\,slash\\"


def test_settings_update_and_elsewhere_year_lock_company_before_reads() -> None:
    """_apply_settings_update and mark_year_filed_elsewhere acquire Company FOR UPDATE first."""
    import inspect

    from myntos.api.v1 import mva_elsewhere, mva_overview

    settings_src = inspect.getsource(mva_overview._apply_settings_update)
    assert "naering_module.lock_company" in settings_src
    assert settings_src.index("naering_module.lock_company") < settings_src.index(
        "naering_module.load"
    )
    assert settings_src.index("naering_module.lock_company") < settings_src.index(
        "guard_period_type"
    )

    elsewhere_src = inspect.getsource(mva_elsewhere.mark_year_filed_elsewhere)
    assert "naering_module.lock_company" in elsewhere_src
    assert elsewhere_src.index("naering_module.lock_company") < elsewhere_src.index(
        "naering_module.load"
    )


@pytest.mark.asyncio
async def test_etterfakturering_refuses_duplicate_when_draft_supplement_has_no_number(
    db: AsyncSession,
) -> None:
    """Unissued draft supplement (document_number=None) must block duplicate etterfaktura."""
    from myntos.domain.faktura.models import (
        DocumentType,
        InvoiceStatus,
        SalesDocument,
        SalesDocumentLine,
    )
    from myntos.domain.mva import etterfakturering
    from myntos.domain.mva.errors import InvalidAdjustmentError

    company, _user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 2, 1)
    )
    original = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0001",
        buyer_name="Kunde AS",
        buyer_orgnr="910000039",
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        seller_vat_registered=False,
        issue_date=date(2026, 2, 10),
        delivery_date=date(2026, 2, 10),
        due_date=date(2026, 2, 24),
        issued_at=datetime(2026, 2, 10, 12, 0, tzinfo=UTC),
    )
    db.add(original)
    await db.flush()
    db.add(
        SalesDocumentLine(
            document_pk=original.id,
            line_no=1,
            description="Konsulenttimer",
            quantity=Decimal("1"),
            unit_price=Decimal("1000.00"),
            tax_code="0",
            tax_rate=ZERO,
            income_account_number="3000",
            net_amount=Decimal("1000.00"),
            vat_amount=ZERO,
        )
    )
    draft_supplement = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        document_number=None,
        supplements_document_pk=original.id,
        buyer_name="Kunde AS",
        buyer_orgnr="910000039",
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        seller_vat_registered=True,
    )
    db.add(draft_supplement)
    await db.flush()

    with pytest.raises(
        InvalidAdjustmentError, match=r"^faktura 2026-0001 er allerede etterfakturert$"
    ):
        await etterfakturering.preview_etterfaktura(db, company=company, document_pk=original.id)
