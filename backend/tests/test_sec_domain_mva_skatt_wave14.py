"""Wave 14 behavioral tests for domain/mva and integrations/skatteetaten.

Covers `#431` findings:
- integrations/skatteetaten: #128, #129, #157
- domain/mva: #13, #14, #15, #55, #70, #102, #103, #104, #105, #106, #107, #108, #109, #151, #152
(domain/skatt_ekstra Wave 14 tests live in ``test_sec_domain_skatt_ekstra_wave14.py``.)
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from myntos.core.config import Settings
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import LineInput
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    ROUNDING_ACCOUNT,
    SETTLEMENT_JOURNAL_ID,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    DimensionValue,
    Journal,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    adjustments,
    altinn_import,
    elsewhere,
    etterfakturering,
    naering,
    reconciliation,
    registration,
    settlement,
    tilbakegaaende,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import (
    FiledLinesWouldMoveError,
    InvalidAdjustmentError,
    InvalidPeriodError,
    MeldingNotBuildableError,
)
from myntos.domain.mva.melding import MELDING_NAMESPACE, Spesifikasjonslinje
from myntos.domain.mva.models import FilingStatus, MvaFiling, MvaFilingElsewhere
from myntos.domain.mva.naering import InvalidNaeringSetupError
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.mva.tilbakegaaende import RetroactiveItemInput
from myntos.domain.timer.models import Project, ProjectRebillExpense, TimeEntry
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.skatteetaten import amelding, mva_lookup
from myntos.integrations.skatteetaten._common import ResponseTooLargeError
from myntos.integrations.skatteetaten.amelding.a07_parser import _parse_a07_months
from myntos.integrations.skatteetaten.amelding.pdf_parser import _parse_pdf_amount
from myntos.integrations.skatteetaten.mva import MvaError, MvaMeldingClient
from myntos.integrations.skatteetaten.mva_lookup import (
    FiledMvaLine,
    FiledMvaReturn,
    SkatteetatenMvaLookupError,
)
from myntos.storage.local import LocalDocumentStorage

MVA_XSD = (
    Path(__file__).parent
    / "fixtures"
    / "mva"
    / "no.skatteetaten.fastsetting.avgift.mva.skattemeldingformerverdiavgift.v1.0.xsd"
)
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
ORGNR = "910000004"
CUST_ORGNR = "910000012"
SUPP_ORGNR = "987654325"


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
    organisation_form: str = "AS",
    vat_period_type: str = "toMaaneder",
    vat_category: str = "alminnelig",
) -> tuple[Company, User]:
    user = User(email=f"u-{uuid.uuid4().hex[:8]}@example.no", full_name="Test Bruker")
    org = Organization(slug=f"org-{uuid.uuid4().hex[:8]}", name="Test Org")
    db.add_all([user, org])
    await db.flush()
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=orgnr,
        name="Test AS",
        first_financial_year=first_year,
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        vat_registered=vat_registered,
        in_foretaksregisteret=organisation_form == "AS",
        organisation_form=organisation_form,
        bank_account="12345678903",
    )
    company.vat_period_type = vat_period_type
    company.vat_category = vat_category
    if vat_registered and vat_registered_from is not None:
        company.vat_registered_from = vat_registered_from
    await db.flush()
    return company, user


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
    elsewhere_voucher_pk: int | None = None,
) -> MvaFiling:
    filing = MvaFiling(
        company_id=company.id,
        year=year,
        period_type=period_type,
        period_index=period_index,
        category=category,
        status=status,
        reference=f"ref-{uuid.uuid4().hex[:10]}",
        melding_xml="<mvaMeldingDto/>",
        content_hash=uuid.uuid4().hex,
        fastsatt_merverdiavgift=fastsatt,
        lines="[]",
        validation_status="gyldig",
        validation_xml="<ok/>",
        settlement_transaction_pk=settlement_transaction_pk,
    )
    db.add(filing)
    await db.flush()
    if status is FilingStatus.ANNET_PROGRAM:
        db.add(
            MvaFilingElsewhere(
                filing_id=filing.id,
                filed_on=date(year, 3, 15),
                voucher_pk=elsewhere_voucher_pk,
            )
        )
        await db.flush()
    return filing


async def _post_manual_tx(
    db: AsyncSession,
    company: Company,
    *,
    journal_id: str,
    tx_date: date,
    voucher_type: str = "manual",
    description: str = "Testbilag",
    lines: list[tuple[str, Decimal, Decimal, str | None, Decimal | None, Decimal | None]],
    post: bool = True,
) -> Transaction:
    """Create a manual Transaction with (acct, debit, credit, tax_code, debit_tax, credit_tax)."""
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
        transaction_id=f"{journal_id}-{uuid.uuid4().hex[:6]}",
        voucher_type=voucher_type,
        description=description,
        transaction_date=tx_date,
        gl_posting_date=tx_date,
        system_entry_date=tx_date,
        financial_year=tx_date.year,
        period=tx_date.month,
    )
    for idx, (acct_no, dr, cr, tcode, dr_tax, cr_tax) in enumerate(lines, start=1):
        if acct_no not in accounts:
            acct = Account(
                company_id=company.id,
                account_number=acct_no,
                description=f"Konto {acct_no}",
                account_type="gjeld",
            )
            db.add(acct)
            await db.flush()
            accounts[acct_no] = acct
        tax_obj = tax_codes[tcode] if tcode is not None else None
        tx_rate: Decimal | None = None
        if tax_obj is not None:
            tx_rate = posting.rate_on(tax_obj, tx_date)
        tx.lines.append(
            TransactionLine(
                record_id=str(idx),
                account_id=accounts[acct_no].id,
                description=description,
                debit=dr,
                credit=cr,
                tax_code_id=tax_obj.id if tax_obj is not None else None,
                tax_rate=tx_rate,
                debit_tax_amount=(
                    dr_tax if dr_tax is not None else (ZERO if tax_obj is not None else None)
                ),
                credit_tax_amount=(
                    cr_tax if cr_tax is not None else (ZERO if tax_obj is not None else None)
                ),
                tax_base=dr
                if dr > ZERO and tcode is not None
                else cr
                if tcode is not None
                else None,
            )
        )
    if post:
        posting.post(tx)
    db.add(tx)
    await db.flush()
    return tx


def _sql_capture(db: AsyncSession) -> list[str]:
    statements: list[str] = []
    bind = db.bind
    assert isinstance(bind, AsyncEngine)

    @event.listens_for(bind.sync_engine, "before_cursor_execute")
    def _capture(
        _conn: Any, _cursor: Any, statement: str, _params: Any, _ctx: Any, _many: bool
    ) -> None:
        statements.append(statement)

    return statements


def _count_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


# ===========================================================================
# 1. integrations/skatteetaten (#128, #129, #157)
# ===========================================================================


def test_128_a07_rejected_replacement_does_not_wipe_accepted_original() -> None:
    """#128: Rejected replacement M2 must not erase accepted original M1 via replaced_ids."""
    innsendinger = [
        {
            "kalendermaaned": "2026-01",
            "meldingsId": "M1",
            "status": "godkjent",
            "mottattAvgiftOgTrekkTotalt": {
                "sumForskuddstrekk": "-15000.00",
                "sumArbeidsgiveravgift": "7050.00",
            },
        },
        {
            "kalendermaaned": "2026-01",
            "meldingsId": "M2",
            "erstatterMeldingsId": "M1",
            "status": "avvist",
            "mottattAvgiftOgTrekkTotalt": {
                "sumForskuddstrekk": "-99999.00",
                "sumArbeidsgiveravgift": "0.00",
            },
        },
    ]
    payload: dict[str, Any] = {"opplysningspliktig": {"innsendinger": innsendinger}}
    months = _parse_a07_months(payload)
    assert len(months) == 1
    assert months[0].forskuddstrekk == Decimal("15000.00")
    assert months[0].aga == Decimal("7050.00")

    # Accepted replacement M3 DOES supersede M1 cleanly.
    innsendinger.append(
        {
            "kalendermaaned": "2026-01",
            "meldingsId": "M3",
            "erstatterMeldingsId": "M1",
            "status": "godkjent",
            "mottattAvgiftOgTrekkTotalt": {
                "sumForskuddstrekk": "-18000.00",
                "sumArbeidsgiveravgift": "8460.00",
            },
        }
    )
    months_replaced = _parse_a07_months(payload)
    assert len(months_replaced) == 1
    assert months_replaced[0].forskuddstrekk == Decimal("18000.00")
    assert months_replaced[0].aga == Decimal("8460.00")


@pytest.mark.asyncio
async def test_129_mva_lookup_melding_rejects_mismatched_orgnr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#129: fetch_filed_mva_melding refuses XML or JSON belonging to a different orgnr."""
    wrong_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode><periode><toMaaneder>januar-februar</toMaaneder></periode><aar>2026</aar></skattleggingsperiode>
    <fastsattMerverdiavgift>1000</fastsattMerverdiavgift>
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>999999999</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()

    wrong_json = json.dumps(
        {
            "skattepliktig": {"organisasjonsnummer": "999999999"},
            "meldingskategori": "alminnelig",
            "skattegrunnlagOgBeregnetSkatt": {
                "skattleggingsperiode": {
                    "periode": {"toMaaneder": "januar-februar"},
                    "aar": "2026",
                },
                "fastsattMerverdiavgift": "1000",
            },
        }
    ).encode()

    settings = Settings(skatteetaten_api_base_url="https://skatt.example.test")
    for body, ctype in ((wrong_xml, "application/xml"), (wrong_json, "application/json")):
        transport = httpx.MockTransport(
            lambda _req, b=body, ct=ctype: httpx.Response(
                200, content=b, headers={"Content-Type": ct}
            )
        )
        monkeypatch.setattr(
            mva_lookup, "_client", lambda t=transport: httpx.AsyncClient(transport=t)
        )
        with pytest.raises(SkatteetatenMvaLookupError, match="annet organisasjonsnummer"):
            await mva_lookup.fetch_filed_mva_melding(
                "tok",
                orgnr=ORGNR,
                year=2026,
                termin=1,
                period_type="toMaaneder",
                settings=settings,
            )


@pytest.mark.asyncio
async def test_157_bounded_response_reads_and_pdf_amount_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#157: _parse_pdf_amount handles 125,000.50 and HTTP clients cap oversized payloads."""
    assert _parse_pdf_amount("125,000.50") == Decimal("125000.50")
    assert _parse_pdf_amount("125,000") == Decimal("125000.00")
    assert _parse_pdf_amount("125.000,50") == Decimal("125000.50")
    assert _parse_pdf_amount("-1,234.56") == Decimal("-1234.56")

    # Streamed oversized response (without Content-Length) is rejected by bounded helper.
    class _ChunkStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(5):
                yield b"x" * 1024

    monkeypatch.setattr("myntos.integrations.skatteetaten.mva._MAX_VALIDATION_RESPONSE_BYTES", 2048)
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200, stream=_ChunkStream(), headers={"Content-Type": "text/xml"}
        )
    )
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "myntos.integrations.skatteetaten.mva.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=transport),
    )
    mva_client = MvaMeldingClient(
        validation_base_url="https://example.test", app=cast(AppInstanceClient, object())
    )
    with pytest.raises(MvaError, match="exceeded 2048 bytes"):
        await mva_client.validate(b"<mvaMeldingDto/>", id_porten_token="tok")

    # Oversized Content-Length rejected in amelding submit_amelding.
    monkeypatch.setattr(
        "myntos.integrations.skatteetaten.amelding.client._MAX_AMELDING_RESPONSE_BYTES", 512
    )
    cl_transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, content=b"{}" * 400, headers={"Content-Length": "800"})
    )
    monkeypatch.setattr(amelding, "_client", lambda: httpx.AsyncClient(transport=cl_transport))
    with pytest.raises(amelding.SkatteetatenAmeldingError, match="for stort"):
        await amelding.submit_amelding(
            "tok",
            periode="2026-01",
            opplysningspliktig=ORGNR,
            json_payload={"a": 1},
            idempotency_key="idem-1",
            settings=Settings(skatteetaten_api_base_url="https://skatt.example.test"),
        )

    # ResponseTooLargeError carries limit + status_code cleanly.
    err = ResponseTooLargeError(1024, status_code=200)
    assert err.max_bytes == 1024 and err.status_code == 200


# ===========================================================================
# 2. domain/mva (#13, #14, #15, #55, #70, #102-#109, #151, #152)
# ===========================================================================


@pytest.mark.asyncio
async def test_13_omvendt_isolated_and_activate_registration_guards(db: AsyncSession) -> None:
    """#13: OMVENDT_AVGIFTSPLIKT never mixes with ALMINNELIG; activate_vat_registration guards."""
    company, _ = await _make_company(db, vat_registered=False)
    # File an OMVENDT_AVGIFTSPLIKT return for 2026 Q1 before VAT registration.
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        status=FilingStatus.SENDT,
    )

    # Even with single-næring (is_split=False), ALMINNELIG closing_filings ignores OMVENDT.
    setup = await naering.load(db, company)
    closed_alm = await mva_service.closing_filings(db, company, setup.main, setup, [2026])
    assert closed_alm == {}

    # Activating VAT registration with ALMINNELIG succeeds cleanly despite the OMVENDT filing.
    await registration.activate_vat_registration(
        db,
        company=company,
        vat_registered_from=date(2026, 3, 1),
        vat_period_type="toMaaneder",
        vat_category="alminnelig",
    )
    assert company.vat_registered is True

    # Once an ALMINNELIG filing exists in 2026, activate_vat_registration blocks period changes.
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=2,
        category=Meldingskategori.ALMINNELIG.value,
        status=FilingStatus.SENDT,
    )
    with pytest.raises((InvalidPeriodError, FiledLinesWouldMoveError)):
        await registration.activate_vat_registration(
            db,
            company=company,
            vat_registered_from=date(2026, 3, 1),
            vat_period_type="aar",
            vat_category="alminnelig",
        )


@pytest.mark.asyncio
async def test_14_settlement_subtracts_unlinked_7740_and_isolates_omvendt(
    db: AsyncSession,
) -> None:
    """#14: Unlinked manual settlement 7740 rounding is subtracted; OMVENDT vouchers isolated."""
    company, user = await _make_company(db, vat_registered=True)
    # Taxed sale with øre rounding: 1000.00 net + 250.40 VAT -> rounds to 250.00 (0.40 on 7740).
    await _post_manual_tx(
        db,
        company,
        journal_id="SALG",
        tx_date=date(2026, 1, 15),
        lines=[
            ("1500", Decimal("1250.40"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("1000.00"), "3", ZERO, Decimal("250.40")),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("250.40"), None, None, None),
        ],
    )
    # Unlinked manual settlement already settled 250.40 off 2700 with 0.40 rounding on 7740!
    await _post_manual_tx(
        db,
        company,
        journal_id=SETTLEMENT_JOURNAL_ID,
        tx_date=date(2026, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("250.40"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("250.00"), None, None, None),
            (ROUNDING_ACCOUNT, ZERO, Decimal("0.40"), None, None, None),
        ],
    )
    # Also post an OMVENDT settlement in the same period to confirm isolation.
    omv_tx = await _post_manual_tx(
        db,
        company,
        journal_id=SETTLEMENT_JOURNAL_ID,
        tx_date=date(2026, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("50.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("50.00"), None, None, None),
        ],
    )
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="treMaaneder",
        period_index=1,
        category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        settlement_transaction_pk=omv_tx.id,
    )

    alm_filing = await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        category=Meldingskategori.ALMINNELIG.value,
        fastsatt=Decimal("250.00"),
    )
    # Unlinked settlement already cleared 2700 and booked 7740 -> nothing left to settle!
    res = await settlement.post_settlement_for_filing(
        db, company=company, filing=alm_filing, created_by_user_id=user.id
    )
    assert res is None


@pytest.mark.asyncio
async def test_15_103_152_altinn_import_xml_compare_history_and_missing_orgnr(
    db: AsyncSession,
) -> None:
    """#15, #103, #152: missing orgnr, reverse-charge/grunnlag check, and historical schedule."""
    # #152: XML missing <organisasjonsnummer> is rejected when expected_orgnr is supplied.
    xml_no_orgnr = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode><periode><toMaaneder>januar-februar</toMaaneder></periode><aar>2026</aar></skattleggingsperiode>
    <fastsattMerverdiavgift>0</fastsattMerverdiavgift>
  </skattegrunnlagOgBeregnetSkatt>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()
    with pytest.raises(MeldingNotBuildableError, match="mangler organisasjonsnummer"):
        altinn_import.parse_mva_melding_xml(xml_no_orgnr, expected_orgnr=ORGNR)

    # #15: compare_return_with_ledger distinguishes code 86 output vs deduction and checks grunnlag.
    termin = Termin(PeriodType.TO_MAANEDER, 2026, 1)
    filed = FiledMvaReturn(
        orgnr=ORGNR,
        year=2026,
        termin=1,
        period_type="toMaaneder",
        period_label="januar-februar",
        category="alminnelig",
        fastsatt_merverdiavgift=Decimal("0.00"),
        filed_on=None,
        reference=None,
        lines=(
            FiledMvaLine(
                mva_kode="86",
                spesifikasjon=None,
                grunnlag=Decimal("10000.00"),
                sats=Decimal("25"),
                merverdiavgift=Decimal("2500.00"),
                merknad=None,
            ),
            FiledMvaLine(
                mva_kode="86",
                spesifikasjon=None,
                grunnlag=None,
                sats=None,
                merverdiavgift=Decimal("-2500.00"),
                merknad=None,
            ),
        ),
    )
    from myntos.domain.mva.melding import Melding

    ledger_mismatch_grunnlag = Melding(
        termin=termin,
        category=Meldingskategori.ALMINNELIG,
        orgnr=ORGNR,
        lines=(
            Spesifikasjonslinje(
                mva_kode="86",
                grunnlag=Decimal("12000.00"),  # grunnlag differs despite same VAT!
                sats=Decimal("0.25"),
                merverdiavgift=Decimal("2500.00"),
            ),
            Spesifikasjonslinje(
                mva_kode="86",
                grunnlag=None,
                sats=None,
                merverdiavgift=Decimal("-2500.00"),
            ),
        ),
        booked_output_vat=Decimal("2500.00"),
        booked_input_vat=Decimal("2500.00"),
    )
    cmp_res = altinn_import.compare_return_with_ledger(filed, ledger_mismatch_grunnlag)
    assert len(cmp_res.lines) == 2  # output & deduction lines stay distinct
    assert cmp_res.agrees is False  # grunnlag mismatch caught!

    # #103: Historical year XML uses effective_naering_for_year (2025 was 2-month, now yearly).
    company, user = await _make_company(
        db, first_year=2025, vat_registered=True, vat_period_type="aar"
    )
    await _add_filing(
        db,
        company,
        year=2025,
        period_type="toMaaneder",
        period_index=1,
        status=FilingStatus.ANNET_PROGRAM,
    )
    xml_2025_t2 = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode><periode><skattleggingsperiodeToMaaneder>mars-april</skattleggingsperiodeToMaaneder></periode><aar>2025</aar></skattleggingsperiode>
    <fastsattMerverdiavgift>0</fastsattMerverdiavgift>
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()
    res = await altinn_import.import_mva_xml(
        db, company=company, raw_bytes=xml_2025_t2, dry_run=True, user_id=user.id
    )
    assert res.filed_return.period_type == "toMaaneder" and res.filed_return.termin == 2


@pytest.mark.asyncio
async def test_55_107_109_adjustments_fy_lock_order_split_naering_and_uttak(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#55, #107, #109: UTTAK guards, split-næring term transfer, and FY lock order."""
    company, user = await _make_company(db, first_year=2025, vat_registered=True)
    await ledger_service.ensure_financial_year(db, company, 2026)

    # #109a: Tiny UTTAK whose 25 % VAT rounds to 0.00 is rejected.
    with pytest.raises(InvalidAdjustmentError, match="for lite til å inneholde mva"):
        await adjustments.record_adjustment(
            db,
            company=company,
            spesifikasjon=Spesifikasjon.UTTAK,
            occurred_on=date(2026, 2, 1),
            tax_code="3",
            amount=Decimal("0.01"),
            description="Mini uttak",
            created_by_user_id=user.id,
        )

    # #109b: Deactivating UTTAK_INCOME_ACCOUNTS["3"] ("3000") raises InactiveAccountError.
    acct_3000 = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == "3000")
    )
    assert acct_3000 is not None
    acct_3000.is_active = False
    await db.flush()
    with pytest.raises(InactiveAccountError):
        await adjustments.record_adjustment(
            db,
            company=company,
            spesifikasjon=Spesifikasjon.UTTAK,
            occurred_on=date(2026, 2, 1),
            tax_code="3",
            amount=Decimal("1000.00"),
            description="Uttak på inaktiv 3000",
            created_by_user_id=user.id,
        )
    acct_3000.is_active = True
    await db.flush()

    # #107: Split-næring (second=PRIMAERNAERING, period_type=AAR on 3020) uses 2nd schedule.
    await naering.set_second(
        db,
        company,
        period_type="aar",
        valid_from=date(2025, 1, 1),
        account_numbers=["3020"],
    )
    # Same year (2026-01 -> 2026-03) is the SAME annual term for 3020 -> rejected as same termin!
    with pytest.raises(InvalidAdjustmentError, match="samme mva-termin"):
        await adjustments.record_term_transfer(
            db,
            company=company,
            from_date=date(2026, 1, 15),
            to_date=date(2026, 3, 15),
            tax_code="3",
            basis=Decimal("1000.00"),
            description="Samme aarstermin",
            account_number="3020",
            created_by_user_id=user.id,
        )

    # #55: Cross-year transfer (2026-01 -> 2025-12) pre-locks FYs in ascending order (2025, 2026)
    # BEFORE Journal locks.
    lock_events: list[str] = []
    orig_ensure_fy = ledger_service.ensure_financial_year
    orig_journal = adjustments._journal

    async def _spy_fy(s: AsyncSession, c: Company, year: int, **kw: Any) -> Any:
        lock_events.append(f"FY:{year}")
        return await orig_ensure_fy(s, c, year, **kw)

    async def _spy_journal(s: AsyncSession, c: Company) -> Journal:
        lock_events.append("JOURNAL")
        return await orig_journal(s, c)

    monkeypatch.setattr(ledger_service, "ensure_financial_year", _spy_fy)
    monkeypatch.setattr(adjustments, "_journal", _spy_journal)

    await adjustments.record_term_transfer(
        db,
        company=company,
        from_date=date(2026, 1, 10),
        to_date=date(2025, 12, 20),
        tax_code="3",
        basis=Decimal("2000.00"),
        description="Årsskifte terminflytting",
        account_number="3020",
        created_by_user_id=user.id,
    )
    journal_idx = lock_events.index("JOURNAL")
    assert lock_events[:journal_idx] == ["FY:2025", "FY:2026"]


@pytest.mark.asyncio
async def test_70_102_etterfakturering_lock_free_orphan_cleanup_and_timer_preservation(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#70 + #102: Etterfakturering preserves project/dimensions/timer links & cleans on cancel."""
    storage = LocalDocumentStorage(tmp_path / "etterf-blobs")
    company, user = await _make_company(db, vat_registered=False)
    party = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Kunde AS",
        orgnr=CUST_ORGNR,
        address_line="Kundegata 5",
        postal_code="0155",
        city="Oslo",
    )
    project = Project(company_id=company.id, code="P1", name="Prosjekt 1", active=True)
    dim_type = DimensionType(company_id=company.id, code="AVD", description="Avdeling")
    db.add_all([project, dim_type])
    await db.flush()
    dim_val = DimensionValue(dimension_type_id=dim_type.id, value="OSLO", description="Oslo")
    db.add(dim_val)
    await db.flush()

    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=party.id,
        delivery_date=date(2026, 2, 10),
        delivery_place="Oslo",
        due_date=date(2026, 2, 24),
        project_id=project.id,
        dimension_value_ids=[dim_val.id],
        lines=[
            LineInput(
                description="Rådgivning",
                quantity=Decimal("10"),
                unit_price=Decimal("6000"),
                tax_code="0",
            )
        ],
        today=date(2026, 2, 10),
    )
    original = await faktura_service.issue(
        db, storage, company=company, document_pk=draft.id, user_id=user.id, today=date(2026, 2, 10)
    )
    # Link billed TimeEntry & ProjectRebillExpense and archive/deactivate the project!
    te = TimeEntry(
        company_id=company.id,
        project_id=project.id,
        worked_on=date(2026, 2, 5),
        hours=Decimal("10.00"),
        hourly_rate=Decimal("6000.00"),
        activity="Rådgivning",
        invoiced_document_id=original.id,
        invoiced_at=original.issued_at,
    )
    exp = ProjectRebillExpense(
        company_id=company.id,
        project_id=project.id,
        description="Reise",
        cost_amount=Decimal("500.00"),
        invoiced_document_id=original.id,
        invoiced_at=original.issued_at,
    )
    project.active = False
    db.add_all([te, exp])
    company.vat_registered = True
    company.vat_registered_from = date(2026, 2, 1)
    await db.commit()

    # #70: Simulate CancelledError AFTER credit_note archives its PDF -> orphan PDF deleted!
    company_id = company.id
    original_id = original.id
    user_id = user.id
    project_id = project.id
    orig_dim_ids = original.get_dimension_value_ids()
    assert dim_val.id in orig_dim_ids
    files_before = set(_count_files(tmp_path / "etterf-blobs"))
    orig_issue = faktura_service.issue

    async def _cancel_on_replacement(*args: Any, **kwargs: Any) -> SalesDocument:
        raise asyncio.CancelledError("simulated cancel after credit note PDF upload")

    monkeypatch.setattr(etterfakturering, "issue", _cancel_on_replacement)
    with pytest.raises(asyncio.CancelledError):
        await etterfakturering.execute_etterfaktura(
            db,
            storage,
            company=company,
            document_pk=original_id,
            tax_code="3",
            issue_date=date(2026, 2, 15),
            user_id=user_id,
            today=date(2026, 2, 15),
        )
    assert set(_count_files(tmp_path / "etterf-blobs")) == files_before

    # #102: Normal execution preserves project_id, dimension_value_ids, and reassigns timer links!
    monkeypatch.setattr(etterfakturering, "issue", orig_issue)
    reloaded_company = await db.scalar(select(Company).where(Company.id == company_id))
    assert reloaded_company is not None
    result = await etterfakturering.execute_etterfaktura(
        db,
        storage,
        company=reloaded_company,
        document_pk=original_id,
        tax_code="3",
        issue_date=date(2026, 2, 15),
        user_id=user_id,
        today=date(2026, 2, 15),
    )
    assert result.replacement.project_id == project_id
    assert result.replacement.get_dimension_value_ids() == orig_dim_ids
    await db.refresh(te)
    await db.refresh(exp)
    assert te.invoiced_document_id == result.replacement.id
    assert exp.invoiced_document_id == result.replacement.id


@pytest.mark.asyncio
async def test_104_elsewhere_includes_2711_import_input_vat(db: AsyncSession) -> None:
    """#104: elsewhere.proposals sums 2711 import input VAT into Proposal.input."""
    company, _ = await _make_company(db, vat_registered=True)
    # Post an imported manual settlement clearing 2711 -> 2740.
    await _post_manual_tx(
        db,
        company,
        journal_id="IMPORT",
        tx_date=date(2026, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("3000.00"), ZERO, None, None, None),
            (IMPORT_INPUT_VAT_ACCOUNT, ZERO, Decimal("3000.00"), None, None, None),
        ],
    )
    setup = await naering.load(db, company)
    summaries = await mva_service.year_overview(db, company, 2026, naering=setup.main, setup=setup)
    props = await elsewhere.proposals(db, company, summaries, setup)
    assert 1 in props
    assert props[1].input == Decimal("3000.00")


@pytest.mark.asyncio
async def test_105_reconciliation_zero_2740_unsettled_sendt_and_prior_period_type(
    db: AsyncSession,
) -> None:
    """#105: Suppresses 0-kr 2740 warning, ignores unsettled sendt, filters prior period_type."""
    company, _ = await _make_company(db, vat_registered=True)
    # Term 1: ANNET_PROGRAM WITH active 2740 settlement voucher of 4000 kr (not due yet on Mar 15).
    sett_tx = await _post_manual_tx(
        db,
        company,
        journal_id=SETTLEMENT_JOURNAL_ID,
        tx_date=date(2026, 2, 28),
        voucher_type=SETTLEMENT_VOUCHER_TYPE,
        lines=[
            (OUTPUT_VAT_ACCOUNT, Decimal("4000.00"), ZERO, None, None, None),
            (VAT_SETTLEMENT_ACCOUNT, ZERO, Decimal("4000.00"), None, None, None),
        ],
    )
    # Term 1 is immediately paid to Skatteetaten so 2740 balance == 0.00!
    await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 3, 5),
        lines=[
            (VAT_SETTLEMENT_ACCOUNT, Decimal("4000.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("4000.00"), None, None, None),
        ],
    )
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=1,
        status=FilingStatus.ANNET_PROGRAM,
        fastsatt=Decimal("4000.00"),
        elsewhere_voucher_pk=sett_tx.id,
    )
    # Term 2: SENDT WITHOUT settlement voucher (unsettled) must NOT count as expected_open_2740.
    await _add_filing(
        db,
        company,
        year=2026,
        period_type="toMaaneder",
        period_index=2,
        status=FilingStatus.SENDT,
        fastsatt=Decimal("9000.00"),
        settlement_transaction_pk=None,
    )
    # Prior closed filing with mismatched period_type ("aar") must not match toMaaneder prior slot.
    await _add_filing(
        db,
        company,
        year=2025,
        period_type="aar",
        period_index=1,
        status=FilingStatus.SENDT,
        fastsatt=Decimal("777.00"),
    )

    rec = await reconciliation.reconcile_term(
        db, company, year=2026, termin_index=1, today=date(2026, 3, 15)
    )
    assert rec.oppgjorskonto_saldo == ZERO
    # Never emit "åpen saldo på 0 kr"!
    assert all(w.kode != "aapen_oppgjorskonto" for w in rec.funn)


@pytest.mark.asyncio
async def test_106_naering_company_for_update_and_2711_not_assignable(db: AsyncSession) -> None:
    """#106: 2711 is unassignable; set_second & remove_second lock Company FOR UPDATE."""
    company, _ = await _make_company(db, vat_registered=True)
    assert IMPORT_INPUT_VAT_ACCOUNT in naering._NOT_ASSIGNABLE
    with pytest.raises(InvalidNaeringSetupError):
        await naering.set_second(
            db,
            company,
            period_type="aar",
            valid_from=date(2026, 1, 1),
            account_numbers=[IMPORT_INPUT_VAT_ACCOUNT],
        )

    sqls = _sql_capture(db)
    await naering.set_second(
        db, company, period_type="aar", valid_from=date(2026, 1, 1), account_numbers=["3020"]
    )
    await naering.remove_second(db, company)
    # Verify both set_second and remove_second issued a Company lookup (FOR UPDATE on PG).
    company_selects = [s for s in sqls if "FROM company" in s and "company.id" in s]
    assert len(company_selects) >= 2


def test_108_registration_diagnostics_credit_note_reset_and_external_before_clamp() -> None:
    """#108: Credit notes reset crossed_on; external prior turnover is added before clamping."""
    from myntos.domain.mva.registration_diagnostics import (
        ExternalPriorTurnoverState,
        RevenueLineRow,
        compute_turnover_and_crossing,
    )

    ext_zero = ExternalPriorTurnoverState(
        amount=ZERO,
        as_of=None,
        note=None,
        applied_amount=ZERO,
        included=False,
        expired=False,
        disclaimer=None,
    )
    rows = [
        RevenueLineRow(
            transaction_id=1,
            voucher_number="S-1",
            posting_date=date(2026, 1, 10),
            account_number="3100",
            account_name="Salg",
            journal_code="SALG",
            credit=Decimal("60000.00"),
            debit=ZERO,
            tax_code="0",
            standard_tax_code="0",
        ),
        RevenueLineRow(
            transaction_id=2,
            voucher_number="S-2",
            posting_date=date(2026, 1, 20),
            account_number="3100",
            account_name="Salg",
            journal_code="SALG",
            credit=ZERO,
            debit=Decimal("60000.00"),
            tax_code="0",
            standard_tax_code="0",
        ),
        RevenueLineRow(
            transaction_id=3,
            voucher_number="S-3",
            posting_date=date(2026, 2, 15),
            account_number="3100",
            account_name="Salg",
            journal_code="SALG",
            credit=Decimal("60000.00"),
            debit=ZERO,
            tax_code="0",
            standard_tax_code="0",
        ),
    ]
    res = compute_turnover_and_crossing(
        rows, threshold=Decimal("50000.00"), external_state=ext_zero
    )
    assert res.crossed_on == date(2026, 2, 15)
    assert res.crossing_voucher_id == 3

    # External prior turnover (+40,000) + negative booked (-10,000) before clamping -> 30,000.
    ext_40k = ExternalPriorTurnoverState(
        amount=Decimal("40000.00"),
        as_of=date(2026, 1, 1),
        note=None,
        applied_amount=Decimal("40000.00"),
        included=True,
        expired=False,
        disclaimer=None,
    )
    neg_rows = [
        RevenueLineRow(
            transaction_id=4,
            voucher_number="S-4",
            posting_date=date(2026, 2, 1),
            account_number="3100",
            account_name="Salg",
            journal_code="SALG",
            credit=ZERO,
            debit=Decimal("10000.00"),
            tax_code="0",
            standard_tax_code="0",
        )
    ]
    res_ext = compute_turnover_and_crossing(
        neg_rows, threshold=Decimal("50000.00"), external_state=ext_40k
    )
    assert res_ext.total_taxable_turnover_12m == Decimal("30000.00")


@pytest.mark.asyncio
async def test_151_tilbakegaaende_exclusions_match_list_state(db: AsyncSession) -> None:
    """#151: record_retroactive_claim rejects drafts, IB/MVAJ journals, settlements, taxed."""
    company, user = await _make_company(
        db, vat_registered=True, vat_registered_from=date(2026, 3, 1)
    )
    draft_tx = await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 1, 10),
        lines=[
            ("6800", Decimal("1250.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
        post=False,
    )
    ib_tx = await _post_manual_tx(
        db,
        company,
        journal_id=OPENING_JOURNAL_ID,
        tx_date=date(2026, 1, 1),
        lines=[
            ("6800", Decimal("1250.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    taxed_tx = await _post_manual_tx(
        db,
        company,
        journal_id="B",
        tx_date=date(2026, 1, 15),
        lines=[
            ("6800", Decimal("1000.00"), ZERO, "1", Decimal("250.00"), ZERO),
            (INPUT_VAT_ACCOUNT, Decimal("250.00"), ZERO, None, None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    for bad_tx, pattern in (
        (draft_tx, "upostert bilag"),
        (ib_tx, "fra journal"),
        (taxed_tx, "allerede bokført med mva"),
    ):
        with pytest.raises(InvalidAdjustmentError, match=pattern):
            await tilbakegaaende.record_retroactive_claim(
                db,
                company=company,
                occurred_on=date(2026, 3, 15),
                items=[
                    RetroactiveItemInput(
                        source_transaction_id=bad_tx.id,
                        vat_amount=Decimal("250.00"),
                        account_number="6800",
                        tax_code="1",
                        description="Tilbakegående test",
                    )
                ],
                created_by_user_id=user.id,
            )
