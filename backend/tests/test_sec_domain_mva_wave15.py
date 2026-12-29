"""Wave 15 behavioral regression tests for domain/mva and integrations/skatteetaten.

Covers all 18 assigned `#523` findings:
- domain/mva: #15, #16, #47, #51, #52, #53, #89, #94, #95, #114
- integrations/skatteetaten: #17, #21, #22, #66, #67, #68, #89, #91, #99
"""

from __future__ import annotations

import base64
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from myntos.core.config import Settings
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    IMPORT_JOURNAL_ID,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import VoucherNotFoundError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva import (
    altinn_import,
    elsewhere,
    melding,
    naering,
    reconciliation,
    registration,
    settlement,
    tilbakegaaende,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import (
    AlreadyFiledError,
    FiledElsewhereError,
    InvalidPeriodError,
    NotVatRegisteredError,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.naering import InvalidNaeringSetupError
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.tilbakegaaende import RetroactiveItemInput
from myntos.integrations.altinn.dialogporten import DialogSummary
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.skatteetaten import (
    aksjonaer,
    amelding,
    frister,
    krav,
    mva_lookup,
    skattekort,
)
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.integrations.skatteetaten._common import parse_error_payload, parse_json_decimal
from myntos.integrations.skatteetaten.amelding import a07_parser
from myntos.integrations.skatteetaten.amelding import types as amelding_types
from myntos.integrations.skatteetaten.mva_lookup import _common as mva_lookup_common

ORGNR = "910000004"
OTHER_ORGNR = "910000012"
SECRET_FNR = "12058812345"
DEEP_JSON = ("[" * 2000 + "]" * 2000).encode("utf-8")


@pytest_asyncio.fixture
async def db(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url, poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_isolation(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _emit_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _make_company(
    db: AsyncSession,
    *,
    orgnr: str = ORGNR,
    vat_registered: bool = True,
    vat_registered_from: date | None = None,
    first_year: int = 2026,
    vat_period_type: str = "toMaaneder",
    vat_category: str = "alminnelig",
) -> tuple[Company, User]:
    user = User(email=f"w15-{uuid.uuid4().hex[:8]}@example.no", full_name="Wave 15 Bruker")
    org = Organization(slug=f"w15-{uuid.uuid4().hex[:8]}", name="Wave 15 Org")
    db.add_all([user, org])
    await db.flush()
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=orgnr,
        name="Wave 15 AS",
        first_financial_year=first_year,
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        vat_registered=vat_registered,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account="12345678903",
    )
    company.vat_period_type = vat_period_type
    company.vat_category = vat_category
    company.vat_registered_from = vat_registered_from
    await db.flush()
    return company, user


async def _post_tx(
    db: AsyncSession,
    company: Company,
    *,
    journal_id: str,
    tx_date: date,
    lines: list[
        tuple[
            str,
            Decimal,
            Decimal,
            str | None,
            Decimal | None,
            Decimal | None,
            Decimal | None,
            Decimal | None,
        ]
    ],
    voucher_type: str = "manual",
    description: str = "Testbilag",
    reverses_pk: int | None = None,
) -> Transaction:
    """Post a balanced Transaction with (acct, debit, credit, code, rate, base, dtax, ctax)."""
    journal = await db.scalar(
        select(Journal).where(Journal.company_id == company.id, Journal.journal_id == journal_id)
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=journal_id,
            description=journal_id,
            journal_type="G",
        )
        db.add(journal)
        await db.flush()
    await ledger_service.ensure_financial_year(db, company, tx_date.year, on=tx_date)
    accounts = {
        a.account_number: a
        for a in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    tax_codes = {
        t.code: t
        for t in await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    }
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, tx_date.year),
        financial_year=tx_date.year,
        period=tx_date.month,
        transaction_date=tx_date,
        gl_posting_date=tx_date,
        description=description,
        voucher_type=voucher_type,
        reverses_transaction_pk=reverses_pk,
    )
    tx_lines: list[TransactionLine] = []
    for idx, (acct, dr, cr, code, rate, base, dtax, ctax) in enumerate(lines, start=1):
        tc = tax_codes[code] if code is not None else None
        tx_lines.append(
            TransactionLine(
                record_id=str(idx),
                account=accounts[acct],
                description=description,
                debit=dr,
                credit=cr,
                tax_code=tc,
                tax_rate=rate,
                tax_base=base,
                debit_tax_amount=dtax,
                credit_tax_amount=ctax,
            )
        )
    tx.lines = tx_lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    return tx


async def _add_filing(
    db: AsyncSession,
    company: Company,
    *,
    year: int = 2026,
    period_type: str = "toMaaneder",
    period_index: int = 1,
    category: str = "alminnelig",
    status: FilingStatus = FilingStatus.SENDT,
    fastsatt: Decimal = Decimal("1000.00"),
    settlement_transaction_pk: int | None = None,
) -> MvaFiling:
    filing = MvaFiling(
        company_id=company.id,
        year=year,
        period_type=period_type,
        period_index=period_index,
        category=category,
        status=status.value,
        reference=f"ref-{uuid.uuid4().hex[:10]}",
        melding_xml="<mvaMeldingDto/>",
        content_hash=uuid.uuid4().hex,
        fastsatt_merverdiavgift=fastsatt,
        lines=[],
        validation_status="ingen avvik",
        validation_xml="<ok/>",
        settlement_transaction_pk=settlement_transaction_pk,
    )
    db.add(filing)
    await db.flush()
    return filing


def _plain(
    acct: str, dr: str = "0.00", cr: str = "0.00"
) -> tuple[str, Decimal, Decimal, None, None, None, None, None]:
    return (acct, Decimal(dr), Decimal(cr), None, None, None, None, None)


# ==============================================================================
# PART A - domain/mva (#15, #16, #47, #51, #52, #53, #89, #94, #95, #114)
# ==============================================================================


@pytest.mark.anyio
async def test_15_midyear_omvendt_to_alminnelig_no_double_report_or_settle(
    db: AsyncSession,
) -> None:
    """#15: Closed Q1 omvendtAvgiftsplikt lines in March are excluded from ordinary 2. termin."""
    company, user = await _make_company(
        db,
        vat_registered=False,
        vat_period_type="treMaaneder",
        vat_category="omvendtAvgiftsplikt",
    )
    # Book a March 15 reverse-charge remote service (code 87, 1000 kr net, 250 kr output VAT).
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 3, 15),
        description="SaaS fra utland",
        lines=[
            (
                "6800",
                Decimal("1250.00"),
                Decimal("0.00"),
                "87",
                Decimal("0.25"),
                Decimal("1000.00"),
                Decimal("250.00"),
                Decimal("0.00"),
            ),
            (OUTPUT_VAT_ACCOUNT, Decimal("0.00"), Decimal("250.00"), None, None, None, None, None),
            ("1920", Decimal("0.00"), Decimal("1000.00"), None, None, None, None, None),
        ],
    )
    # Close & settle Q1 (Jan-Mar) under omvendtAvgiftsplikt.
    q1 = Termin(PeriodType.TRE_MAANEDER, 2026, 1)
    q1_melding = await mva_service.build_melding(db, company, q1)
    assert q1_melding.fastsatt_merverdiavgift == Decimal("250.00")
    q1_settlement = await settlement.post_settlement(
        db, company=company, termin=q1, created_by_user_id=user.id
    )
    assert q1_settlement is not None
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        category="omvendtAvgiftsplikt",
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("250.00"),
        settlement_transaction_pk=q1_settlement.id,
    )

    # Company registers for ordinary VAT (alminnelig, toMaaneder) effective 2026-04-01.
    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 4, 1),
        vat_period_type="toMaaneder",
        vat_category="alminnelig",
    )
    # Book an April 10 domestic sale (code 3, 4000 kr net, 1000 kr output VAT).
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 4, 10),
        description="Salg april",
        lines=[
            ("1920", Decimal("5000.00"), Decimal("0.00"), None, None, None, None, None),
            (
                "3000",
                Decimal("0.00"),
                Decimal("4000.00"),
                "3",
                Decimal("0.25"),
                Decimal("4000.00"),
                Decimal("0.00"),
                Decimal("1000.00"),
            ),
            (OUTPUT_VAT_ACCOUNT, Decimal("0.00"), Decimal("1000.00"), None, None, None, None, None),
        ],
    )

    t2 = Termin(PeriodType.TO_MAANEDER, 2026, 2)
    t2_melding = await mva_service.build_melding(db, company, t2)
    assert [ln.mva_kode for ln in t2_melding.lines] == ["3"]
    assert t2_melding.fastsatt_merverdiavgift == Decimal("1000.00")

    overview = await mva_service.year_overview(db, company, 2026)
    assert overview[0].melding.fastsatt_merverdiavgift == Decimal("0.00")
    assert overview[1].melding.fastsatt_merverdiavgift == Decimal("1000.00")

    bal_to_settle = await settlement.to_settle(db, company, t2)
    assert bal_to_settle.output == Decimal("1000.00")
    assert bal_to_settle.input == Decimal("0.00")

    rec = await reconciliation.reconcile_term(
        db, company, year=2026, termin_index=2, today=date(2026, 5, 1)
    )
    assert rec.utgaaende_konto == Decimal("1000.00")
    assert rec.utgaaende_melding == Decimal("1000.00")
    assert rec.differanse == Decimal("0.00")
    assert not any(f.kode == "avvik_utgaaende_konto" for f in rec.funn)

    # Settle 2. termin and verify 2700 nets to 0.00 and 2740 equals 250 + 1000 = 1250.
    t2_settlement = await settlement.post_settlement(
        db, company=company, termin=t2, created_by_user_id=user.id
    )
    assert t2_settlement is not None
    raw_t2 = await settlement.vat_balances(db, company, t2, include_settlement=True)
    assert raw_t2.output == Decimal("0.00")
    bal_2740 = await mva_service.settlement_account_balance(db, company)
    assert bal_2740 == Decimal("1250.00")


def _dialog(
    dialog_id: str, *, title: str, summary: str, dt: datetime, orgnr: str = ORGNR
) -> DialogSummary:
    return DialogSummary(
        dialog_id=dialog_id,
        org="skd",
        sender_name="Skatteetaten",
        service_resource="urn:altinn:resource:app_skd_mva-melding-innsending-v1",
        party=f"urn:altinn:organization:identifier-no:{orgnr}",
        status="Completed",
        extended_status="levert",
        title=title,
        summary=summary,
        created_at=dt,
        updated_at=dt,
        due_at=None,
        has_unopened_content=False,
        is_unread=False,
        from_service_owner_transmissions_count=0,
        altinn_url=f"https://af.altinn.no/inbox/{dialog_id}",
    )


class _StubToken:
    async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
        return "tok"


def _make_skatt_client() -> skatt_client.SkattemeldingClient:
    return skatt_client.SkattemeldingClient(
        token_provider=_StubToken(),
        base_url="https://api-test.sits.no",
        idporten_base_url="https://idporten-api-test.sits.no",
        app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/test"),
    )


def test_16_dialogporten_filters_category_and_rejects_subannual_for_aar() -> None:
    """#16: Dialogporten filters mismatched categories and rejects sub-annual tokens for AAR."""
    dt = datetime(2026, 4, 5, 10, 0, tzinfo=UTC)
    dialogs = (
        _dialog(
            "dlg-alm-t1",
            title="MVA-melding 1. termin 2026 (januar-februar) - Alminnelig næring",
            summary="Mottatt 10.03.2026",
            dt=dt,
        ),
        _dialog(
            "dlg-omvendt-q1",
            title="MVA-melding Q1 2026 - Omvendt avgiftsplikt",
            summary="Levert 20.04.2026",
            dt=dt,
        ),
    )

    # Sub-annual bimonthly/quarterly dialogs must never close an annual primærnæring return.
    assert (
        altinn_import._extract_mva_receipts_from_dialogs(
            dialogs,
            orgnr=ORGNR,
            year=2026,
            period_type=PeriodType.AAR,
            category=Meldingskategori.PRIMAERNAERING,
        )
        == {}
    )
    # Even without category, AAR rejects sub-annual period tokens.
    assert (
        altinn_import._extract_dialog_termin_index(
            "MVA-melding 1. termin 2026 (januar-februar)", PeriodType.AAR, year=2026
        )
        is None
    )
    assert (
        altinn_import._extract_dialog_termin_index("MVA-melding Q1 2026", PeriodType.AAR, year=2026)
        is None
    )
    assert (
        altinn_import._extract_dialog_termin_index(
            "MVA-melding mars 2026", PeriodType.AAR, year=2026
        )
        is None
    )
    # Valid annual primærnæring receipt (with or without explicit 'årlig') still matches.
    annual_dialog = _dialog(
        "dlg-prim-2026",
        title="MVA-melding 2026 - Primærnæring",
        summary="Levert 10. april 2027",
        dt=datetime(2027, 4, 10, 12, 0, tzinfo=UTC),
    )
    matched = altinn_import._extract_mva_receipts_from_dialogs(
        (*dialogs, annual_dialog),
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.AAR,
        category=Meldingskategori.PRIMAERNAERING,
    )
    assert set(matched) == {1}
    assert matched[1].reference == "dlg-prim-2026"
    # Syncing alminnelig (toMaaneder) ignores the omvendtAvgiftsplikt dialog and keeps alminnelig.
    matched_alm = altinn_import._extract_mva_receipts_from_dialogs(
        (*dialogs, annual_dialog),
        orgnr=ORGNR,
        year=2026,
        period_type=PeriodType.TO_MAANEDER,
        category=Meldingskategori.ALMINNELIG,
    )
    assert set(matched_alm) == {1}
    assert matched_alm[1].reference == "dlg-alm-t1"


@pytest.mark.anyio
async def test_47_company_for_update_populates_existing_and_revalidates(db: AsyncSession) -> None:
    """#47: Stale in-memory Company attributes are refreshed under FOR UPDATE before validation."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2026, 1, 1),
        vat_period_type="toMaaneder",
        vat_category="alminnelig",
    )
    # 1. naering.set_second sees concurrent switch to omvendtAvgiftsplikt in DB.
    await db.execute(
        text(
            "UPDATE company SET vat_category = 'omvendtAvgiftsplikt', "
            "vat_period_type = 'treMaaneder' WHERE id = :cid"
        ),
        {"cid": company.id},
    )
    assert company.vat_category == "alminnelig"  # stale in-memory
    with pytest.raises(InvalidNaeringSetupError):
        await naering.set_second(
            db,
            company,
            period_type="aar",
            valid_from=date(2026, 1, 1),
            account_numbers=["3000"],
        )
    assert company.vat_category == "omvendtAvgiftsplikt"

    # 2. tilbakegaaende.record_retroactive_claim sees refreshed unregistered state from DB.
    company.vat_registered = True
    company.vat_category = "alminnelig"
    company.vat_period_type = "toMaaneder"
    await db.flush()
    await db.execute(
        text("UPDATE company SET vat_registered = 0 WHERE id = :cid"),
        {"cid": company.id},
    )
    assert company.vat_registered is True  # stale in-memory
    with pytest.raises(NotVatRegisteredError):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2026, 2, 1),
            items=[
                RetroactiveItemInput(
                    account_number="6800",
                    tax_code="1",
                    vat_amount=Decimal("100.00"),
                    description="Test",
                )
            ],
            created_by_user_id=user.id,
        )

    # 3. registration.activate_vat_registration refreshes omvendtAvgiftsplikt/treMaaneder from DB.
    company.vat_category = "alminnelig"
    company.vat_period_type = "aar"
    await db.flush()
    await db.execute(
        text(
            "UPDATE company SET vat_category = 'omvendtAvgiftsplikt', "
            "vat_period_type = 'treMaaneder', vat_registered = 0 WHERE id = :cid"
        ),
        {"cid": company.id},
    )
    assert company.vat_period_type == "aar"  # stale in-memory
    activated = await registration.activate_vat_registration(
        db, company=company, vat_registered_from=date(2026, 4, 1)
    )
    # DB had omvendtAvgiftsplikt + treMaaneder, so defaults become alminnelig + toMaaneder.
    assert activated.vat_category == "alminnelig"
    assert activated.vat_period_type == "toMaaneder"

    # 4. elsewhere.record refreshes company/setup under lock and rejects stale period_type.
    stale_setup = await naering.load(db, company)
    stale_naering = stale_setup.main
    await db.execute(
        text("UPDATE company SET vat_period_type = 'aar' WHERE id = :cid"),
        {"cid": company.id},
    )
    with pytest.raises(InvalidPeriodError):
        await elsewhere.record(
            db,
            company=company,
            naering=stale_naering,
            setup=stale_setup,
            termin=Termin(PeriodType.TO_MAANEDER, 2026, 1),
            filed_on=date(2026, 3, 15),
            amount=Decimal("0.00"),
            voucher_id=None,
            user_id=user.id,
            key_id=None,
        )


@pytest.mark.anyio
async def test_51_split_naering_to_settle_ignores_uncoded_2711_and_handles_mixed(
    db: AsyncSession,
) -> None:
    """#51: Uncoded 2711 postings must not corrupt 2710 in split-næring to_settle."""
    company, _user = await _make_company(db, vat_registered=True)
    await naering.set_second(
        db,
        company,
        period_type="toMaaneder",
        valid_from=date(2026, 1, 1),
        account_numbers=["6300"],
    )
    setup = await naering.load(db, company)
    # Ensure 2711 exists.
    db.add(
        Account(
            company_id=company.id,
            account_number=IMPORT_INPUT_VAT_ACCOUNT,
            description="Inngående mva innførsel",
            account_type=AccountType.GJELD,
        )
    )
    await db.flush()

    # Regular input VAT on main (alminnelig): 250 kr on 2710.
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 1, 10),
        lines=[
            (
                "6800",
                Decimal("1000.00"),
                Decimal("0.00"),
                "1",
                Decimal("0.25"),
                Decimal("1000.00"),
                Decimal("250.00"),
                Decimal("0.00"),
            ),
            (INPUT_VAT_ACCOUNT, Decimal("250.00"), Decimal("0.00"), None, None, None, None, None),
            ("1920", Decimal("0.00"), Decimal("1250.00"), None, None, None, None, None),
        ],
    )
    # Uncoded manual 1000 kr debit directly on 2711 (no reportable tax code).
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 1, 15),
        lines=[
            _plain(IMPORT_INPUT_VAT_ACCOUNT, dr="1000.00"),
            _plain("1920", cr="1000.00"),
        ],
    )
    # Mixed-næring import VAT voucher (code 81 on 6800 [main, 300 kr] and 6300 [second, 200 kr]).
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 1, 20),
        lines=[
            (
                "6800",
                Decimal("1200.00"),
                Decimal("0.00"),
                "81",
                Decimal("0.25"),
                Decimal("1200.00"),
                Decimal("300.00"),
                Decimal("0.00"),
            ),
            (
                "6300",
                Decimal("800.00"),
                Decimal("0.00"),
                "81",
                Decimal("0.25"),
                Decimal("800.00"),
                Decimal("200.00"),
                Decimal("0.00"),
            ),
            _plain(IMPORT_INPUT_VAT_ACCOUNT, dr="500.00"),
            _plain(OUTPUT_VAT_ACCOUNT, cr="500.00"),
            _plain("1920", cr="2000.00"),
        ],
    )

    t1 = Termin(PeriodType.TO_MAANEDER, 2026, 1)
    main_bal = await settlement.to_settle(db, company, t1, setup.main, setup)
    assert main_bal.input == Decimal("250.00")  # never negative from uncoded 2711!
    assert main_bal.import_input == Decimal("300.00")

    assert setup.second is not None
    sec_bal = await settlement.to_settle(db, company, t1, setup.second, setup)
    assert sec_bal.input == Decimal("0.00")
    assert sec_bal.import_input == Decimal("200.00")


@pytest.mark.anyio
async def test_52_reconciliation_zero_diff_correction_chain_no_2740_false_alarm(
    db: AsyncSession,
) -> None:
    """#52: Zero-VAT-diff correction on a not-yet-due settled term must not flag 2740."""
    company, user = await _make_company(db, vat_registered=True)
    await _post_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2026, 1, 20),
        lines=[
            ("1920", Decimal("50000.00"), Decimal("0.00"), None, None, None, None, None),
            (
                "3000",
                Decimal("0.00"),
                Decimal("40000.00"),
                "3",
                Decimal("0.25"),
                Decimal("40000.00"),
                Decimal("0.00"),
                Decimal("10000.00"),
            ),
            (
                OUTPUT_VAT_ACCOUNT,
                Decimal("0.00"),
                Decimal("10000.00"),
                None,
                None,
                None,
                None,
                None,
            ),
        ],
    )
    t1 = Termin(PeriodType.TO_MAANEDER, 2026, 1)
    sett_tx = await settlement.post_settlement(
        db, company=company, termin=t1, created_by_user_id=user.id
    )
    assert sett_tx is not None
    # Original filing settled 10 000 kr onto 2740.
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        category="alminnelig",
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("10000.00"),
        settlement_transaction_pk=sett_tx.id,
    )
    # Later zero-VAT-diff correction (e.g. merknad change) has settlement_transaction_pk=None.
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        category="alminnelig",
        status=FilingStatus.MOTTATT,
        fastsatt=Decimal("10000.00"),
        settlement_transaction_pk=None,
    )

    rec = await reconciliation.reconcile_term(
        db, company, year=2026, termin_index=2, today=date(2026, 3, 20)
    )
    assert rec.oppgjorskonto_saldo == Decimal("10000.00")
    assert not any(f.kode == "aapen_oppgjorskonto" for f in rec.funn)


@pytest.mark.anyio
async def test_53_elsewhere_record_rejects_reversed_reversal_and_already_linked_vouchers(
    db: AsyncSession,
) -> None:
    """#53: elsewhere.record rejects reversed, reversal, and already-linked imported vouchers."""
    company, user = await _make_company(db, vat_registered=True)
    setup = await naering.load(db, company)

    imported_v1 = await _post_tx(
        db,
        company,
        journal_id=IMPORT_JOURNAL_ID,
        tx_date=date(2026, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        description="Importert oppgjør T1",
        lines=[
            _plain(OUTPUT_VAT_ACCOUNT, dr="1000.00"),
            _plain(VAT_SETTLEMENT_ACCOUNT, cr="1000.00"),
        ],
    )
    await elsewhere.record(
        db,
        company=company,
        naering=setup.main,
        setup=setup,
        termin=Termin(PeriodType.TO_MAANEDER, 2026, 1),
        filed_on=date(2026, 3, 10),
        amount=Decimal("1000.00"),
        voucher_id=imported_v1.id,
        user_id=user.id,
        key_id=None,
    )
    # Linking the exact same voucher to Term 2 must fail with FiledElsewhereError.
    with pytest.raises(FiledElsewhereError):
        await elsewhere.record(
            db,
            company=company,
            naering=setup.main,
            setup=setup,
            termin=Termin(PeriodType.TO_MAANEDER, 2026, 2),
            filed_on=date(2026, 5, 10),
            amount=Decimal("1000.00"),
            voucher_id=imported_v1.id,
            user_id=user.id,
            key_id=None,
        )

    # Reversed imported settlement voucher and its reversal must both be rejected.
    imported_v2 = await _post_tx(
        db,
        company,
        journal_id=IMPORT_JOURNAL_ID,
        tx_date=date(2026, 4, 30),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        description="Importert oppgjør T2",
        lines=[
            _plain(OUTPUT_VAT_ACCOUNT, dr="500.00"),
            _plain(VAT_SETTLEMENT_ACCOUNT, cr="500.00"),
        ],
    )
    reversal_v2 = await _post_tx(
        db,
        company,
        journal_id=IMPORT_JOURNAL_ID,
        tx_date=date(2026, 4, 30),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        description="Reversering T2",
        reverses_pk=imported_v2.id,
        lines=[
            _plain(VAT_SETTLEMENT_ACCOUNT, dr="500.00"),
            _plain(OUTPUT_VAT_ACCOUNT, cr="500.00"),
        ],
    )
    for bad_pk in (imported_v2.id, reversal_v2.id):
        with pytest.raises(VoucherNotFoundError):
            await elsewhere.record(
                db,
                company=company,
                naering=setup.main,
                setup=setup,
                termin=Termin(PeriodType.TO_MAANEDER, 2026, 2),
                filed_on=date(2026, 5, 10),
                amount=Decimal("500.00"),
                voucher_id=bad_pk,
                user_id=user.id,
                key_id=None,
            )


def test_89_mva_xml_rejects_non_ascii_digits_with_invalid_period_error() -> None:
    """#89 (mva): Unicode superscript digits in <aar> or periode raise InvalidPeriodError."""
    bad_year_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<mvaMeldingDto>"
        "<skattegrunnlagOgBeregnetSkatt>"
        "<skattleggingsperiode><periode>"
        "<skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder>"
        "</periode><aar>²</aar></skattleggingsperiode>"
        "<fastsattMerverdiavgift>0</fastsattMerverdiavgift>"
        "</skattegrunnlagOgBeregnetSkatt>"
        f"<skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>"
        "<meldingskategori>alminnelig</meldingskategori>"
        "</mvaMeldingDto>"
    ).encode()
    with pytest.raises(InvalidPeriodError):
        altinn_import.parse_mva_melding_xml(bad_year_xml, expected_orgnr=ORGNR)

    bad_term_xml = bad_year_xml.replace(b"<aar>\xc2\xb2</aar>", b"<aar>2026</aar>").replace(
        b"januar-februar", "²".encode()
    )
    with pytest.raises(InvalidPeriodError):
        altinn_import.parse_mva_melding_xml(bad_term_xml, expected_orgnr=ORGNR)


def test_94_melding_normalizes_negative_zero_in_xml_snapshot_and_hash() -> None:
    """#94: Small credit notes rounding to -0 never emit '-0' or '-0.00'."""
    assert str(melding.in_kroner(Decimal("-0.25"))) == "0.00"
    assert str(melding.in_kroner(Decimal("-0.00"))) == "0.00"
    assert melding.format_amount(Decimal("-0.00")) == "0"
    assert melding.format_amount(Decimal("-0.25")) == "0"

    built = melding.build(
        [
            melding.TaxedLine(
                code="3",
                rate=Decimal("0.25"),
                is_debit=True,
                base=Decimal("1.00"),
                debit_tax=Decimal("0.25"),
                credit_tax=Decimal("0.00"),
            )
        ],
        termin=Termin(PeriodType.TO_MAANEDER, 2026, 1),
        category=Meldingskategori.ALMINNELIG,
        orgnr=ORGNR,
    )
    assert len(built.lines) == 1
    assert str(built.lines[0].merverdiavgift) == "0.00"
    xml_text = melding.melding_xml(built, reference="REF-NEG0", system_version="1.0").decode()
    assert "<merverdiavgift>0</merverdiavgift>" in xml_text
    assert "<fastsattMerverdiavgift>0</fastsattMerverdiavgift>" in xml_text
    assert ">-0<" not in xml_text
    snap = mva_service.lines_snapshot(built)
    assert snap[0]["merverdiavgift"] == "0.00"
    assert mva_service.content_hash(built)


@pytest.mark.anyio
async def test_95_sync_mva_from_altinn_refreshes_post_io_and_handles_concurrent_close(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#95: sync_mva_from_altinn refreshes after remote I/O and skips concurrent closes."""
    company, user = await _make_company(db, vat_registered=True)
    await db.commit()
    cfg = Settings(
        maskinporten_client_id="cid",
        maskinporten_jwk="dummy",
        skatteetaten_api_base_url="https://api-test.sits.no",
        maskinporten_scopes=mva_lookup.STATUS_SCOPE,
    )

    async def fake_token(_db: AsyncSession, _co: Company, _scope: str) -> str:
        return "tok"

    async def fake_status(
        _tok: str, *, orgnr: str, year: int, settings: Settings | None = None
    ) -> mva_lookup.MvaSubmissionStatusOverview:
        # Simulate another transaction closing Term 1 DURING slow remote HTTP I/O.
        await _add_filing(
            db,
            company,
            year=year,
            period_type="toMaaneder",
            period_index=1,
            category="alminnelig",
            status=FilingStatus.MOTTATT,
            fastsatt=Decimal("0.00"),
        )
        await db.commit()
        return mva_lookup.MvaSubmissionStatusOverview(
            orgnr=orgnr,
            year=year,
            terms=(
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=1,
                    period_name="januar-februar",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(year, 3, 5, tzinfo=UTC),
                    deadline=date(year, 4, 10),
                    reference="REF-1",
                ),
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=2,
                    period_name="mars-april",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(year, 5, 5, tzinfo=UTC),
                    deadline=date(year, 6, 10),
                    reference="REF-2",
                ),
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=3,
                    period_name="mai-juni",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(year, 7, 5, tzinfo=UTC),
                    deadline=date(year, 8, 10),
                    reference="REF-3",
                ),
            ),
            fetched_at=datetime(year, 9, 1, tzinfo=UTC),
        )

    monkeypatch.setattr(mva_lookup, "fetch_mva_submission_status", fake_status)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _s=None: False)

    # Also simulate a race on Term 2 where another worker closes Term 2 right as
    # elsewhere.record is called; sync must skip Term 2 idempotently and still mark Term 3.
    real_record = elsewhere.record

    async def racing_record(session: AsyncSession, **kwargs: Any) -> MvaFiling:
        term: Termin = kwargs["termin"]
        if term.index == 2:
            await _add_filing(
                session,
                company,
                year=term.year,
                period_type=term.period_type.value,
                period_index=2,
                category="alminnelig",
                status=FilingStatus.SENDT,
                fastsatt=Decimal("0.00"),
            )
            raise AlreadyFiledError("already filed concurrently")
        return await real_record(session, **kwargs)

    monkeypatch.setattr(elsewhere, "record", racing_record)

    result = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2026,
        dry_run=False,
        user_id=user.id,
        today=date(2026, 9, 1),
        settings=cfg,
        token_fetcher=fake_token,
    )
    by_term = {row.termin: row for row in result.terms}
    assert by_term[1].action == "allerede_i_myntos"
    assert by_term[2].action == "allerede_i_myntos"
    assert by_term[2].marked is False
    assert by_term[3].marked is True
    assert result.marked_count == 1
    assert result.already_closed_count == 2


def test_114_altinn_import_removes_dead_private_reexports_and_keeps_parse_xml_safe() -> None:
    """#114: Unused _CODE_DESCRIPTIONS/_DISPLAY_RANK/_MATCH_TOLERANCE gone; _parse_xml_safe kept."""
    assert not hasattr(altinn_import, "_CODE_DESCRIPTIONS")
    assert not hasattr(altinn_import, "_DISPLAY_RANK")
    assert not hasattr(altinn_import, "_MATCH_TOLERANCE")
    assert callable(altinn_import._parse_xml_safe)


# ==============================================================================
# PART B - integrations/skatteetaten (#17, #21, #22, #66, #67, #68, #89, #91, #99)
# ==============================================================================


@pytest.mark.parametrize(
    "raw_status",
    [
        "ikkeLevert",
        "ikkeMottatt",
        "ikkeInnlevert",
        "ikkeGodkjent",
        "ikkeFastsatt",
        "notSubmitted",
        "ikke-levert",
        "ikke_levert",
        "unsubmitted",
    ],
)
def test_17_normalize_term_status_never_marks_negated_as_levert(raw_status: str) -> None:
    """#17: CamelCase/hyphenated negated statuses must never match positive substrings."""
    today = date(2026, 5, 1)
    assert (
        mva_lookup_common._normalize_term_status(
            raw_status, deadline=date(2026, 6, 10), today=today
        )
        == "ikke_levert"
    )
    assert (
        mva_lookup_common._normalize_term_status(
            raw_status, deadline=date(2026, 4, 10), today=today
        )
        == "forfalt"
    )


def test_17_normalize_term_status_fritatt_and_positive() -> None:
    today = date(2026, 5, 1)
    assert (
        mva_lookup_common._normalize_term_status("ikkePliktig", deadline=None, today=today)
        == "fritatt"
    )
    assert (
        mva_lookup_common._normalize_term_status("ikke-pliktig", deadline=None, today=today)
        == "fritatt"
    )
    assert (
        mva_lookup_common._normalize_term_status("levert", deadline=None, today=today) == "levert"
    )
    assert (
        mva_lookup_common._normalize_term_status("submitted", deadline=None, today=today)
        == "levert"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("to måneder", "toMaaneder"),
        ("tomånedlig", "toMaaneder"),
        ("tre måneder", "treMaaneder"),
        ("tremånedlig", "treMaaneder"),
        ("seks måneder", "seksMaaneder"),
        ("skattleggingsperiodeSeksMaaneder", "seksMaaneder"),
        ("halvår", "seksMaaneder"),
        ("halvårlig", "seksMaaneder"),
        ("skattleggingsperiodeHalvMaaned", "halvMaaned"),
        ("halvmåned", "halvMaaned"),
        ("måned", "maaned"),
        ("årlig", "aar"),
    ],
)
def test_67_normalize_period_type_bokmaal_and_half_periods(raw: str, expected: str) -> None:
    """#67: Normalize å -> aa first and classify half-year/half-month before maaned/aar."""
    assert mva_lookup_common._normalize_period_type(raw) == expected


@pytest.mark.anyio
async def test_21_bounded_http_reads_across_six_skatteetaten_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#21: All 6 Skatteetaten clients enforce response byte limits and cumulative prefill cap."""
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    huge_header_resp = httpx.Response(
        200, headers={"content-length": str(999 * 1024 * 1024)}, content=b"{}"
    )
    transport = httpx.MockTransport(lambda _req: huge_header_resp)
    make_client = lambda: httpx.AsyncClient(transport=transport)  # noqa: E731

    monkeypatch.setattr(mva_lookup, "_client", make_client)
    monkeypatch.setattr(frister, "_client", make_client)
    monkeypatch.setattr(krav, "_client", make_client)
    monkeypatch.setattr(skattekort, "_client", make_client)
    monkeypatch.setattr(aksjonaer, "_client", make_client)

    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as e1:
        await mva_lookup.fetch_mva_register_status("tok", orgnr=ORGNR, settings=cfg)
    assert e1.value.status_code == 502

    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as e2:
        await mva_lookup.fetch_mva_submission_status("tok", orgnr=ORGNR, year=2026, settings=cfg)
    assert e2.value.status_code == 502

    with pytest.raises(frister.SkatteetatenFristerError) as e3:
        await frister.fetch_kommende(
            "tok", orgnr=ORGNR, from_date=date(2026, 1, 1), to_date=date(2026, 6, 1), settings=cfg
        )
    assert e3.value.status_code == 502

    # Ensure protected symbol fetch_alle_krav stays intact too.
    assert callable(krav.fetch_alle_krav)
    with pytest.raises(krav.SkatteetatenKravError) as e4:
        await krav.fetch_aapne_krav("tok", orgnr=ORGNR, settings=cfg)
    assert e4.value.status_code == 502

    with pytest.raises(skattekort.SkatteetatenSkattekortError) as e5:
        await skattekort.order_skattekort(
            "tok", orgnr=ORGNR, year=2026, fnrs=[SECRET_FNR], settings=cfg
        )
    assert e5.value.status_code == 502

    with pytest.raises(skattekort.SkatteetatenSkattekortError) as e6:
        await skattekort.fetch_skattekort_batch(
            "tok", bestillingsreferanse="BR1", year=2026, orgnr=ORGNR, settings=cfg
        )
    assert e6.value.status_code == 502

    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as e7:
        await aksjonaer.submit_hovedskjema(
            "tok", year=2025, xml="<x/>", idempotency_key="k1", settings=cfg
        )
    assert e7.value.status_code == 502

    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as e8:
        await aksjonaer.submit_underskjema(
            "tok", year=2025, hovedskjema_id="hid", xml="<x/>", idempotency_key="k2", settings=cfg
        )
    assert e8.value.status_code == 502

    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as e9:
        await aksjonaer.confirm_submission(
            "tok", year=2025, hovedskjema_id="hid", antall_underskjema=1, settings=cfg
        )
    assert e9.value.status_code == 502

    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as e10:
        await aksjonaer.fetch_prefill("tok", year=2025, orgnr=ORGNR, settings=cfg)
    assert e10.value.status_code == 502

    # Cumulative byte cap across multiple pages in fetch_all_prefill.
    monkeypatch.setattr(aksjonaer, "_MAX_PREFILL_TOTAL_BYTES", 100)

    async def fake_prefill_page(
        _tok: str, *, year: int, orgnr: str, page: int = 0, settings: Settings | None = None
    ) -> aksjonaer.PrefillPage:
        return aksjonaer.PrefillPage(
            total_items=3,
            total_pages=3,
            current_page=page,
            oppgave_status="GODKJENT",
            dokumenter=(aksjonaer.PrefillDocument(None, None, "x" * 60),),
        )

    monkeypatch.setattr(aksjonaer, "fetch_prefill", fake_prefill_page)
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as e_cum:
        await aksjonaer.fetch_all_prefill("tok", year=2025, orgnr=ORGNR, settings=cfg)
    assert e_cum.value.status_code == 502


@pytest.mark.anyio
async def test_22_pii_scrubbing_and_safe_log_fields(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """#22: 11-digit fnr & unsanitized upstream codes/correlation IDs never leak."""
    # 1. aksjonaer._parse_error + user_message
    rf_resp = httpx.Response(
        400,
        json={
            "kode": f"FEIL {SECRET_FNR}",
            "melding": f"Ugyldig aksjonær {SECRET_FNR}",
            "korrelasjonsid": f"corr-{SECRET_FNR}",
            "spesifisering": [
                {
                    "kode": SECRET_FNR,
                    "melding": f"Avvist fødselsnummer {SECRET_FNR}",
                    "sti": f"/aksjonaer/{SECRET_FNR}",
                    "angittVerdi": SECRET_FNR,
                }
            ],
        },
    )
    rf_err = aksjonaer._parse_error(rf_resp)
    assert SECRET_FNR not in rf_err.message
    assert SECRET_FNR not in rf_err.user_message()
    assert rf_err.code is None
    assert rf_err.correlation_id is not None and SECRET_FNR not in rf_err.correlation_id

    # 2. amelding/types._parse_error
    am_resp = httpx.Response(
        400,
        json={
            "kode": f"bad code {SECRET_FNR}",
            "melding": f"Avvist ansatt {SECRET_FNR}",
            "korrelasjonsid": f"raw-corr-{SECRET_FNR}",
        },
    )
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.amelding"):
        am_err = amelding_types._parse_error(
            am_resp, method="POST", endpoint_template="/innsending"
        )
    assert SECRET_FNR not in am_err.message
    assert am_err.code is None
    assert SECRET_FNR not in caplog.text
    assert "raw-corr" not in caplog.text

    # 3. skattekort._parse_and_log_error
    caplog.clear()
    sk_resp = httpx.Response(
        400,
        headers={"X-Correlation-Id": f"not-uuid-{SECRET_FNR}"},
        json={"feilkode": f"bad {SECRET_FNR}", "feilmelding": f"Feil for {SECRET_FNR}"},
    )
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.skattekort"):
        sk_err = skattekort._parse_and_log_error(
            sk_resp, method="POST", endpoint_template="/bestillSkattekort"
        )
    assert SECRET_FNR not in sk_err.message
    assert sk_err.code is None
    assert SECRET_FNR not in caplog.text
    assert "not-uuid" not in caplog.text

    # 4. client.validate_async_status
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            json={"status": "failed", "feilmelding": f"Avvist skattyter {SECRET_FNR}"},
        )
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=transport))
    cli = _make_skatt_client()
    status = await cli.validate_async_status(job_id="job-1", id_porten_token="idp-tok")
    assert status.status == "failed"
    assert status.error is not None
    assert SECRET_FNR not in status.error
    assert "[fnr]" in status.error


@pytest.mark.anyio
async def test_66_response_orgnr_verification_and_opplysningspliktig_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#66: Enforce response orgnr == requested orgnr across all 4 Skatteetaten clients."""
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")

    # 1. skattekort single-employer mismatch must raise (not bypass on len == 1).
    wrong_sk_payload = {
        "status": "FORESPOERSEL_OK",
        "arbeidsgiver": [
            {
                "arbeidsgiveridentifikator": {"organisasjonsnummer": OTHER_ORGNR},
                "arbeidstaker": [
                    {
                        "arbeidstakeridentifikator": SECRET_FNR,
                        "resultatForSkattekort": "ikkeSkattekort",
                    }
                ],
            }
        ],
    }
    with pytest.raises(skattekort.SkatteetatenSkattekortError) as sk_exc:
        skattekort._parse_cards(wrong_sk_payload, default_year=2026, orgnr=ORGNR)
    assert sk_exc.value.status_code == 502

    # 2. amelding A07 rejects bad opplysningspliktig via safe_orgnr_segment AND mismatched response.
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        await amelding.fetch_a07_reconciliation(
            "tok",
            opplysningspliktig="../910000004",
            year=2026,
            month_from=1,
            month_to=2,
            settings=cfg,
        )
    a07_wrong_body = {
        "mottatt": {
            "opplysningspliktig": {"norskIdentifikator": OTHER_ORGNR},
            "oppgave": {"oppsummerteVirksomheter": {"inntekt": []}},
        }
    }
    with pytest.raises(amelding.SkatteetatenAmeldingError) as a07_exc:
        a07_parser._parse_a07_report(a07_wrong_body, reference="ord-1", expected_orgnr=ORGNR)
    assert a07_exc.value.status_code == 502
    with pytest.raises(amelding.SkatteetatenAmeldingError) as a07_det_exc:
        a07_parser.parse_a07_detailed_json(a07_wrong_body, reference="ord-1", expected_orgnr=ORGNR)
    assert a07_det_exc.value.status_code == 502

    # 3. mva_lookup/register.py rejects wrong organisasjonsnummer.
    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as reg_exc:
        mva_lookup.parse_register_response(
            ORGNR, {"organisasjonsnummer": OTHER_ORGNR, "registrertIMvaregisteret": True}
        )
    assert reg_exc.value.status_code == 502

    # 4. mva_lookup/status.py rejects top-level and entry-level wrong organisasjonsnummer.
    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as st_exc:
        mva_lookup.parse_submission_status_response(
            ORGNR, 2026, {"organisasjonsnummer": OTHER_ORGNR, "terminer": []}
        )
    assert st_exc.value.status_code == 502
    with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as st_entry_exc:
        mva_lookup.parse_submission_status_response(
            ORGNR, 2026, [{"organisasjonsnummer": OTHER_ORGNR, "termin": 1, "status": "levert"}]
        )
    assert st_entry_exc.value.status_code == 502


@pytest.mark.anyio
@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
async def test_68_aksjonaer_submit_underskjema_rejects_3xx_redirects(
    monkeypatch: pytest.MonkeyPatch, status_code: int
) -> None:
    """#68: submit_underskjema (with follow_redirects=False) must reject 3xx responses."""
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(status_code, headers={"Location": "https://evil.example/"})
    )
    monkeypatch.setattr(aksjonaer, "_client", lambda: httpx.AsyncClient(transport=transport))
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as exc:
        await aksjonaer.submit_underskjema(
            "tok",
            year=2025,
            hovedskjema_id="hid-1",
            xml="<underskjema/>",
            idempotency_key="idem-1",
            settings=cfg,
        )
    assert exc.value.status_code == status_code


@pytest.mark.anyio
async def test_89_skatteetaten_non_ascii_digits_and_wrapped_base64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#89 (skatteetaten): Guard .isdigit() with .isascii() and accept line-wrapped base64."""
    assert mva_lookup_common._parse_int("²") is None
    assert skattekort._parse_int("²") is None

    # Line-wrapped RFC 2045 base64 XML decodes cleanly in _extract_async_xml.
    inner_xml = (
        b"<skattemeldingOgNaeringsspesifikasjonResponse><ok/>"
        b"</skattemeldingOgNaeringsspesifikasjonResponse>"
    )
    raw_b64 = base64.b64encode(inner_xml).decode("ascii")
    wrapped_b64 = "\r\n".join(raw_b64[i : i + 20] for i in range(0, len(raw_b64), 20))
    assert skatt_client._extract_async_xml({"resultatXml": wrapped_b64}) == inner_xml

    # Retry-After: "²" (raw Latin-1 byte 0xb2) in validate_async_start does not crash.
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            202, headers=[(b"retry-after", b"\xb2")], json={"jobbId": "j-1"}
        )
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=transport))
    cli = _make_skatt_client()
    job = await cli.validate_async_start(
        inntektsaar=2025, identifier=ORGNR, payload=b"<x/>", id_porten_token="idp"
    )
    assert job.job_id == "j-1"
    assert job.poll_after_seconds is None


@pytest.mark.anyio
async def test_91_deep_json_recursion_error_and_nan_infinity_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#91: Deeply nested JSON and NaN/Infinity never crash with RecursionError or coerce to 0."""
    with pytest.raises(ValueError):
        parse_json_decimal(b'{"a": NaN}')
    with pytest.raises(ValueError):
        parse_json_decimal(b'{"a": Infinity}')

    # parse_error_payload must survive deeply nested JSON without RecursionError.
    parsed_err = parse_error_payload(
        httpx.Response(500, content=DEEP_JSON), default_message="fallback"
    )
    assert parsed_err.message == "fallback"

    # a07_parser.parse_a07_file rejects NaN/Infinity JSON and deeply nested JSON.
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        a07_parser.parse_a07_file(b'{"mottatt": {"x": NaN}}')
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        a07_parser.parse_a07_file(b'{"mottatt": {"x": Infinity}}')
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        a07_parser.parse_a07_file(b"{" + b'"a":[' * 1500 + b"]" * 1500 + b"}")

    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    deep_transport = httpx.MockTransport(lambda _req: httpx.Response(200, content=DEEP_JSON))
    make_deep = lambda: httpx.AsyncClient(transport=deep_transport)  # noqa: E731
    monkeypatch.setattr(amelding, "_client", make_deep)
    monkeypatch.setattr(skattekort, "_client", make_deep)
    monkeypatch.setattr(aksjonaer, "_client", make_deep)
    monkeypatch.setattr(skatt_client, "_client", make_deep)

    with pytest.raises(amelding.SkatteetatenAmeldingError):
        await amelding.submit_amelding(
            "tok",
            periode="2026-01",
            opplysningspliktig=ORGNR,
            json_payload={},
            idempotency_key="k1",
            settings=cfg,
        )
    with pytest.raises(skattekort.SkatteetatenSkattekortError):
        await skattekort.order_skattekort(
            "tok", orgnr=ORGNR, year=2026, fnrs=[SECRET_FNR], settings=cfg
        )
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError):
        await aksjonaer.submit_hovedskjema(
            "tok", year=2025, xml="<x/>", idempotency_key="k1", settings=cfg
        )

    cli = _make_skatt_client()
    with pytest.raises(skatt_client.SkatteetatenError):
        await cli.validate_async_status(job_id="job-deep", id_porten_token="idp")


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be", "utf-8-sig"])
def test_99_parse_a07_file_accepts_utf16_and_utf8_bom_xml(encoding: str) -> None:
    """#99: parse_a07_file dispatches UTF-16 LE/BE BOM XML (and UTF-8 BOM via removeprefix)."""
    xml_text = (
        "<mottatt>"
        f"<opplysningspliktig><norskIdentifikator>{ORGNR}</norskIdentifikator></opplysningspliktig>"
        "<oppgave><oppsummerteVirksomheter>"
        "<inntekt><beloep>25000</beloep><loennsinntekt><beskrivelse>fastloenn</beskrivelse></loennsinntekt></inntekt>"
        "</oppsummerteVirksomheter></oppgave>"
        "</mottatt>"
    )
    if encoding == "utf-16-le":
        raw = b"\xff\xfe" + xml_text.encode("utf-16-le")
    elif encoding == "utf-16-be":
        raw = b"\xfe\xff" + xml_text.encode("utf-16-be")
    else:
        raw = xml_text.encode("utf-8-sig")

    report = a07_parser.parse_a07_file(raw, reference="ref-utf16")
    assert report.opplysningspliktig_orgnr == ORGNR
    assert report.sum_gross == Decimal("25000.00")
