"""Tier 4 #48: Deterministic MVA reconciliation and deviation detection.

Verifies all four check families (ledger vs melding, unsettled prior terms &
2740 balance, prior-period pattern deviations across year boundaries, and
exempt sales / unbooked Mottatt inbox bills), zero LLM dependency (KI off),
permissions, agent key read access, invalid periods, and sibling isolation.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from tests.conftest import agent_header, join_company, register, write
from tests.test_cashflow_api import ORGNR, OTHER_ORGNR, THIS_YEAR, record


@pytest.fixture
async def sessions(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _create_vat_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str = ORGNR,
    first_year: int = THIS_YEAR,
) -> int:
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "MVA Test AS",
            "first_financial_year": first_year,
            "vat_registered": True,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def _setup_vat_company(client: TestClient, *, first_year: int = THIS_YEAR) -> tuple[int, int]:
    session = register(client, "mva-check@example.no", full_name="Mva Sjekker")
    org_id = int(session["memberships"][0]["organization_id"])
    return _create_vat_company(client, org_id, first_year=first_year), org_id


def _book(
    client: TestClient,
    company_id: int,
    *,
    type_code: str,
    gross_amount: str,
    occurred_on: str,
    description: str,
    tax_code: str | None = None,
) -> dict[str, Any]:
    res = record(
        client,
        company_id,
        type_code=type_code,
        gross_amount=gross_amount,
        occurred_on=occurred_on,
        description=description,
        tax_code=tax_code,
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


async def _insert_uncoded_voucher(
    sessions: async_sessionmaker[AsyncSession],
    company_id: int,
    *,
    voucher_no: str,
    posted_on: date,
    description: str,
    lines: list[tuple[str, Decimal, Decimal]],
) -> None:
    """Insert a posted voucher directly (as an imported SAF-T uncoded VAT posting)."""
    async with sessions() as db:
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == company_id, Journal.journal_id == "DIV")
        )
        if journal is None:
            journal = Journal(
                company_id=company_id,
                journal_id="DIV",
                description="Diverse",
                journal_type="diverse",
            )
            db.add(journal)
            await db.flush()
        accounts = {
            a.account_number: a
            for a in (
                await db.scalars(select(Account).where(Account.company_id == company_id))
            ).all()
        }
        tx = Transaction(
            journal_id=journal.id,
            transaction_id=voucher_no,
            financial_year=posted_on.year,
            period=posted_on.month,
            transaction_date=posted_on,
            gl_posting_date=posted_on,
            description=description,
            posted_at=utc_now(),
        )
        db.add(tx)
        await db.flush()
        for idx, (acct_no, debit, credit) in enumerate(lines, start=1):
            db.add(
                TransactionLine(
                    transaction_pk=tx.id,
                    record_id=f"{voucher_no}-{idx}",
                    account_id=accounts[acct_no].id,
                    description=description,
                    debit=debit,
                    credit=credit,
                )
            )
        await db.commit()


def test_clean_term_with_ki_off_returns_zero_findings(client: TestClient) -> None:
    company_id, _ = _setup_vat_company(client)
    # Turn KI explicitly off: MVA reconciliation has zero LLM dependency.
    off = write(client, "PATCH", f"/api/v1/companies/{company_id}", json={"ki_enabled": False})
    assert off.status_code == 200, off.text

    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        occurred_on=f"{THIS_YEAR}-01-15",
        description="Konsulenthonorar",
    )
    _book(
        client,
        company_id,
        type_code="varekjop",
        gross_amount="2500.00",
        occurred_on=f"{THIS_YEAR}-01-20",
        description="Innkjøp varer",
    )

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert Decimal(body["utgaaende_konto"]) == Decimal("2500.00")
    assert Decimal(body["utgaaende_melding"]) == Decimal("2500.00")
    assert Decimal(body["inngaaende_konto"]) == Decimal("500.00")
    assert Decimal(body["inngaaende_melding"]) == Decimal("500.00")
    assert Decimal(body["differanse"]) == Decimal("0.00")
    assert Decimal(body["oppgjorskonto_saldo"]) == Decimal("0.00")
    assert body["sammenlignet_med_terminer"] == 0
    assert body["funn"] == []


@pytest.mark.anyio
async def test_ledger_vs_melding_flags_uncoded_direct_postings_on_2700_and_2711(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    company_id, _ = _setup_vat_company(client)
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        occurred_on=f"{THIS_YEAR}-01-10",
        description="Salg med kode 3",
    )
    # Direct uncoded posting to 2700 (e.g. imported without VAT code).
    await _insert_uncoded_voucher(
        sessions,
        company_id,
        voucher_no=f"{THIS_YEAR}-9001",
        posted_on=date(THIS_YEAR, 1, 18),
        description="Direkte mva ut uten kode",
        lines=[
            ("1920", Decimal("400.00"), Decimal("0.00")),
            ("2700", Decimal("0.00"), Decimal("400.00")),
        ],
    )

    # Also add custom SAF-T 2711 input VAT account and post directly without VAT code.
    added_2711 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json={"number": "2711", "description": "Inngående mva høy sats"},
    )
    assert added_2711.status_code == 201, added_2711.text
    await _insert_uncoded_voucher(
        sessions,
        company_id,
        voucher_no=f"{THIS_YEAR}-9002",
        posted_on=date(THIS_YEAR, 1, 22),
        description="Direkte mva inn på 2711 uten kode",
        lines=[
            ("2711", Decimal("250.00"), Decimal("0.00")),
            ("1920", Decimal("0.00"), Decimal("250.00")),
        ],
    )

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert Decimal(body["utgaaende_konto"]) == Decimal("2900.00")
    assert Decimal(body["utgaaende_melding"]) == Decimal("2500.00")
    assert Decimal(body["inngaaende_konto"]) == Decimal("250.00")
    assert Decimal(body["inngaaende_melding"]) == Decimal("0.00")
    assert Decimal(body["differanse"]) == Decimal("150.00")

    by_code = {item["kode"]: item for item in body["funn"]}
    assert "avvik_utgaaende_konto" in by_code
    assert by_code["avvik_utgaaende_konto"]["alvor"] == "advarsel"
    assert Decimal(by_code["avvik_utgaaende_konto"]["belop"]) == Decimal("400.00")
    assert f"{THIS_YEAR}-9001" in by_code["avvik_utgaaende_konto"]["referanse"]

    assert "avvik_inngaaende_konto" in by_code
    assert by_code["avvik_inngaaende_konto"]["alvor"] == "advarsel"
    assert Decimal(by_code["avvik_inngaaende_konto"]["belop"]) == Decimal("250.00")
    assert f"{THIS_YEAR}-9002" in by_code["avvik_inngaaende_konto"]["referanse"]
    async with sessions() as db:
        assert await db.get(Company, company_id) is not None


@pytest.mark.anyio
async def test_unsettled_prior_terms_and_open_2740_balance_are_flagged(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    prior_year = THIS_YEAR - 1
    company_id, _ = _setup_vat_company(client, first_year=prior_year)

    # Active books in term 1 of prior_year (ended long ago), never filed,
    # plus an open balance sitting on 2740 Oppgjørskonto mva.
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        occurred_on=f"{prior_year}-01-15",
        description="Salg termin 1",
    )
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        occurred_on=f"{prior_year}-03-15",
        description="Salg termin 2",
    )
    open_2740 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": f"{prior_year}-02-28",
            "description": "Åpen saldo 2740",
            "explanation": "Avsetning fra tidligere oppgjør",
            "lines": [
                {"account_number": "1920", "debit": "3000.00", "credit": "0.00"},
                {"account_number": "2740", "debit": "0.00", "credit": "3000.00"},
            ],
        },
    )
    assert open_2740.status_code == 201, open_2740.text

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": prior_year, "termin": 2},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert Decimal(body["oppgjorskonto_saldo"]) == Decimal("3000.00")
    by_code = {item["kode"]: item for item in body["funn"]}
    assert "uoppgjorte_tidligere_terminer" in by_code
    assert by_code["uoppgjorte_tidligere_terminer"]["alvor"] == "advarsel"
    assert "aapen_oppgjorskonto" in by_code
    assert by_code["aapen_oppgjorskonto"]["alvor"] == "advarsel"
    assert Decimal(by_code["aapen_oppgjorskonto"]["belop"]) == Decimal("3000.00")

    # Once term 1 is marked filed and 2740 is cleared, both warnings disappear.
    async with sessions() as db:
        db.add(
            MvaFiling(
                company_id=company_id,
                year=prior_year,
                period_type="toMaaneder",
                period_index=1,
                category="alminnelig",
                status=FilingStatus.MOTTATT.value,
                reference="ref-t1",
                melding_xml="<mva/>",
                content_hash="1" * 64,
                fastsatt_merverdiavgift=Decimal("2500.00"),
                lines=[
                    {
                        "mva_kode": "3",
                        "spesifikasjon": None,
                        "grunnlag": "10000",
                        "sats": "25",
                        "merverdiavgift": "2500",
                    }
                ],
                validation_status="gyldig",
                validation_xml="<ok/>",
            )
        )
        await db.commit()

    clear_2740 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": f"{prior_year}-04-05",
            "description": "Betalt oppgjørskonto",
            "explanation": "Betaling til Skatteetaten",
            "lines": [
                {"account_number": "2740", "debit": "3000.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "3000.00"},
            ],
        },
    )
    assert clear_2740.status_code == 201, clear_2740.text

    cleared = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": prior_year, "termin": 2},
    ).json()
    codes_after = {item["kode"] for item in cleared["funn"]}
    assert "uoppgjorte_tidligere_terminer" not in codes_after
    assert "aapen_oppgjorskonto" not in codes_after


def test_prior_period_deviations_flag_large_swings_refund_flip_and_dropped_code_across_year(
    client: TestClient,
) -> None:
    prior_year = THIS_YEAR - 1
    company_id, _ = _setup_vat_company(client, first_year=prior_year)

    # Two prior terms in the previous year (T5 Sep-Oct and T6 Nov-Dec):
    # each with 100 000 kr sales (code 3, 25 000 mva) and 10 000 kr purchase
    # (code 1, 2 500 mva) -> net payable 22 500 kr per term.
    for month, label in ((9, "termin 5"), (11, "termin 6")):
        _book(
            client,
            company_id,
            type_code="salg_hoy_sats",
            gross_amount="125000.00",
            occurred_on=f"{prior_year}-{month:02d}-15",
            description=f"Salg {label}",
        )
        _book(
            client,
            company_id,
            type_code="varekjop",
            gross_amount="12500.00",
            occurred_on=f"{prior_year}-{month:02d}-20",
            description=f"Innkjøp {label}",
        )

    # Current term 1 of THIS_YEAR (Jan-Feb): zero sales (code 3 drops to 0!) and
    # large purchase (100 000 kr gross -> 20 000 kr input VAT refund).
    _book(
        client,
        company_id,
        type_code="varekjop",
        gross_amount="100000.00",
        occurred_on=f"{THIS_YEAR}-01-18",
        description="Stort varekjøp termin 1",
    )

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sammenlignet_med_terminer"] == 2
    by_code = {item["kode"]: item for item in body["funn"]}
    assert "avvik_omsetning" in by_code
    assert by_code["avvik_omsetning"]["alvor"] == "advarsel"
    assert "de siste 2 terminene" in by_code["avvik_omsetning"]["forklaring"]
    assert "avvik_netto_mva" in by_code
    assert by_code["avvik_netto_mva"]["alvor"] == "advarsel"
    assert "mva_til_gode_uvanlig" in by_code
    assert by_code["mva_til_gode_uvanlig"]["alvor"] == "advarsel"
    assert "de siste 2 terminene" in by_code["mva_til_gode_uvanlig"]["forklaring"]
    assert Decimal(by_code["mva_til_gode_uvanlig"]["belop"]) == Decimal("-20000.00")
    assert "mva_kode_borte" in by_code
    assert by_code["mva_kode_borte"]["alvor"] == "info"
    assert by_code["mva_kode_borte"]["referanse"] == "Kode 3"


def test_single_prior_term_skips_noisy_swing_and_uses_singular_grammar(
    client: TestClient,
) -> None:
    """With only 1 prior term (e.g. a tiny start-up period), percentage swing
    warnings are suppressed and singular Norwegian/English grammar is used on
    refund-flip findings (never «de siste 1 terminene»).
    """
    prior_year = THIS_YEAR - 1
    company_id, _ = _setup_vat_company(client, first_year=prior_year)

    # Single small prior term in T6 of prior_year: 5 000 kr gross (4 000 kr basis, 1 000 kr VAT).
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="5000.00",
        occurred_on=f"{prior_year}-11-15",
        description="Første lille salg",
    )

    # Current term 1: big purchase flipping to VAT refund + large sales jump.
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="62500.00",
        occurred_on=f"{THIS_YEAR}-01-10",
        description="Salg termin 1",
    )
    _book(
        client,
        company_id,
        type_code="varekjop",
        gross_amount="125000.00",
        occurred_on=f"{THIS_YEAR}-01-20",
        description="Stort innkjøp termin 1",
    )

    res_nb = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert res_nb.status_code == 200, res_nb.text
    body_nb = res_nb.json()
    assert body_nb["sammenlignet_med_terminer"] == 1
    by_code_nb = {item["kode"]: item for item in body_nb["funn"]}
    # Noisy percentage swings are skipped with < 2 prior terms.
    assert "avvik_omsetning" not in by_code_nb
    assert "avvik_netto_mva" not in by_code_nb
    # Refund flip still fires, with proper singular grammar (never "de siste 1 terminene").
    assert "mva_til_gode_uvanlig" in by_code_nb
    assert "den forrige terminen" in by_code_nb["mva_til_gode_uvanlig"]["forklaring"]
    assert "1 terminene" not in by_code_nb["mva_til_gode_uvanlig"]["forklaring"]

    res_en = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
        headers={"Accept-Language": "en"},
    )
    assert res_en.status_code == 200, res_en.text
    by_code_en = {item["kode"]: item for item in res_en.json()["funn"]}
    assert "avvik_omsetning" not in by_code_en
    assert "mva_til_gode_uvanlig" in by_code_en
    assert "the previous period" in by_code_en["mva_til_gode_uvanlig"]["forklaring"]
    assert "1 periods" not in by_code_en["mva_til_gode_uvanlig"]["forklaring"]


@pytest.mark.anyio
async def test_exempt_sales_and_unbooked_mottatt_bills_are_flagged_and_scoped(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    company_id, org_id = _setup_vat_company(client)
    sibling_id = _create_vat_company(client, org_id, orgnr=OTHER_ORGNR)

    # Sales line with exempt code 5 on a VAT-registered company.
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        tax_code="5",
        gross_amount="15000.00",
        occurred_on=f"{THIS_YEAR}-01-12",
        description="Eksportsalg",
    )

    # Seed Mottatt inbox:
    # - 1 unbooked EHF in term 1 -> flagged
    # - 1 unbooked email attachment in term 1 -> flagged
    # - 1 booked EHF in term 1 -> ignored
    # - 1 unbooked EHF in term 2 (outside term 1) -> ignored
    # - 1 unbooked EHF in term 1 for SIBLING company -> must NOT leak!
    async with sessions() as db:
        db.add_all(
            [
                PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-in-term-ny",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-101",
                    issue_date=date(THIS_YEAR, 2, 10),
                    currency="NOK",
                    net_amount=Decimal("4000.00"),
                    vat_amount=Decimal("1000.00"),
                    gross_amount=Decimal("5000.00"),
                    seller_name="Leverandør AS",
                    seller_peppol_id="0192:999999999",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="a" * 64,
                    status=IncomingStatus.NY,
                    received_at=datetime(THIS_YEAR, 2, 11, 10, 0, tzinfo=UTC),
                ),
                PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-in-term-booked",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-102",
                    issue_date=date(THIS_YEAR, 2, 12),
                    currency="NOK",
                    net_amount=Decimal("2000.00"),
                    vat_amount=Decimal("500.00"),
                    gross_amount=Decimal("2500.00"),
                    seller_name="Leverandør AS",
                    seller_peppol_id="0192:999999999",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="b" * 64,
                    status=IncomingStatus.BOKFORT,
                    received_at=datetime(THIS_YEAR, 2, 12, 10, 0, tzinfo=UTC),
                ),
                PeppolIncomingDocument(
                    company_id=company_id,
                    transmission_id="tx-other-term-ny",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="INV-103",
                    issue_date=date(THIS_YEAR, 4, 10),
                    currency="NOK",
                    net_amount=Decimal("2000.00"),
                    vat_amount=Decimal("500.00"),
                    gross_amount=Decimal("2500.00"),
                    seller_name="Leverandør AS",
                    seller_peppol_id="0192:999999999",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="c" * 64,
                    status=IncomingStatus.NY,
                    received_at=datetime(THIS_YEAR, 4, 10, 10, 0, tzinfo=UTC),
                ),
                PeppolIncomingDocument(
                    company_id=sibling_id,
                    transmission_id="tx-sibling-ny",
                    document_type=IncomingDocumentType.FAKTURA,
                    invoice_number="SIB-999",
                    issue_date=date(THIS_YEAR, 1, 20),
                    currency="NOK",
                    net_amount=Decimal("8000.00"),
                    vat_amount=Decimal("2000.00"),
                    gross_amount=Decimal("10000.00"),
                    seller_name="Hemmelig Leverandør AS",
                    seller_peppol_id="0192:888888888",
                    ehf_xml="<Invoice/>",
                    ehf_sha256="d" * 64,
                    status=IncomingStatus.NY,
                    received_at=datetime(THIS_YEAR, 1, 20, 10, 0, tzinfo=UTC),
                ),
                IncomingMailDocument(
                    company_id=company_id,
                    message_id="msg-1",
                    attachment_index=0,
                    sender_email="faktura@leverandor.no",
                    envelope_from="faktura@leverandor.no",
                    recipient_address="selskap@myntos.no",
                    subject="Faktura februar",
                    filename="faktura-feb.pdf",
                    content_type="application/pdf",
                    byte_size=1234,
                    sha256="e" * 64,
                    storage_key="mail/test/faktura-feb.pdf",
                    status=MailDocumentStatus.NY,
                    received_at=datetime(THIS_YEAR, 2, 15, 12, 0, tzinfo=UTC),
                ),
            ]
        )
        await db.commit()

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    by_code = {item["kode"]: item for item in body["funn"]}
    assert "fritatt_eller_unntatt_salg" in by_code
    assert by_code["fritatt_eller_unntatt_salg"]["alvor"] == "info"
    assert Decimal(by_code["fritatt_eller_unntatt_salg"]["belop"]) == Decimal("15000.00")

    assert "ubokforte_innkommende_fakturaer" in by_code
    unbooked = by_code["ubokforte_innkommende_fakturaer"]
    assert unbooked["alvor"] == "advarsel"
    assert "2 ubokførte" in unbooked["tittel"]
    assert Decimal(unbooked["belop"]) == Decimal("5000.00")
    assert "INV-101" in unbooked["referanse"]
    assert "faktura-feb.pdf" in unbooked["referanse"]
    assert "SIB-999" not in (unbooked["referanse"] or "")
    assert "INV-102" not in (unbooked["referanse"] or "")
    assert "INV-103" not in (unbooked["referanse"] or "")


def test_mva_avstemming_permissions_agent_key_and_invalid_period(client: TestClient) -> None:
    company_id, _ = _setup_vat_company(client)

    # Read-only agent key succeeds.
    headers = agent_header(client, company_id, scopes=("read",))
    by_key = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
        headers=headers,
    )
    assert by_key.status_code == 200, by_key.text

    # Invalid termin for toMaaneder (termin 7 does not exist) returns 422.
    bad = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 7},
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "invalid_period"

    # Viewer role has ledger:read and can read avstemming.
    join_company(client, company_id, email="leser-mva@example.no", role="viewer", full_name="Leser")
    viewer_res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert viewer_res.status_code == 200, viewer_res.text


def test_avstemming_does_not_flag_pre_registration_terms_as_unsettled(client: TestClient) -> None:
    """Non-VAT postings booked before ``vat_registered_from`` must not cause earlier
    pre-registration terms to be flagged as ``uoppgjorte_tidligere_terminer``."""
    prior_year = THIS_YEAR - 1
    company_id, _ = _setup_vat_company(client, first_year=prior_year)
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}",
        json={"vat_registered_from": f"{prior_year}-10-13"},
    )
    assert updated.status_code == 200, updated.text

    # Non-VAT booking in August (4. termin, before registration) and VAT sale in
    # October (5. termin).
    _book(
        client,
        company_id,
        type_code="kontorrekvisita",
        gross_amount="1000.00",
        occurred_on=f"{prior_year}-08-25",
        description="Utgift før mva-registrering",
        tax_code="0",
    )
    _book(
        client,
        company_id,
        type_code="salg_hoy_sats",
        gross_amount="12500.00",
        occurred_on=f"{prior_year}-10-20",
        description="Salg i 5. termin",
    )

    res = client.get(
        f"/api/v1/companies/{company_id}/mva/avstemming",
        params={"aar": prior_year, "termin": 5},
    )
    assert res.status_code == 200, res.text
    codes = {item["kode"] for item in res.json()["funn"]}
    assert "uoppgjorte_tidligere_terminer" not in codes


@pytest.mark.anyio
async def test_uncoded_vat_vouchers_select_distinct_is_postgresql_valid_and_ordered(
    client: TestClient,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """PostgreSQL rejects SELECT DISTINCT when ORDER BY columns omit the SELECT list."""
    from sqlalchemy.dialects import postgresql

    company_id, _ = _setup_vat_company(client)
    # Two uncoded vouchers on different dates, with two 2710 lines on the earlier
    # voucher so SELECT DISTINCT genuinely deduplicates while sorting chronologically.
    await _insert_uncoded_voucher(
        sessions,
        company_id,
        voucher_no=f"{THIS_YEAR}-9102",
        posted_on=date(THIS_YEAR, 4, 20),
        description="Senere direkte mva-føring",
        lines=[
            ("2710", Decimal("150.00"), Decimal("0.00")),
            ("1920", Decimal("0.00"), Decimal("150.00")),
        ],
    )
    await _insert_uncoded_voucher(
        sessions,
        company_id,
        voucher_no=f"{THIS_YEAR}-9101",
        posted_on=date(THIS_YEAR, 3, 10),
        description="Tidligere direkte mva-føring med to linjer",
        lines=[
            ("2710", Decimal("100.00"), Decimal("0.00")),
            ("2710", Decimal("50.00"), Decimal("0.00")),
            ("1920", Decimal("0.00"), Decimal("150.00")),
        ],
    )

    executed_sql: list[str] = []

    def _capture_sql(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _params: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        if "SELECT DISTINCT" in statement.upper() and "ORDER BY" in statement.upper():
            executed_sql.append(statement)

    from myntos.domain.mva import reconciliation as mva_rec
    from myntos.domain.mva.periods import PeriodType, Termin

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        bind = db.get_bind()
        sa.event.listen(bind, "before_cursor_execute", _capture_sql)
        try:
            found = await mva_rec._uncoded_vat_vouchers(
                db,
                company,
                Termin(PeriodType.TO_MAANEDER, THIS_YEAR, 2),
                mva_rec.INPUT_VAT_ACCOUNTS,
            )
        finally:
            sa.event.remove(bind, "before_cursor_execute", _capture_sql)

    assert found == [f"{THIS_YEAR}-9101", f"{THIS_YEAR}-9102"]
    assert len(executed_sql) == 1
    sql = executed_sql[0]
    select_part = sql.split("FROM", 1)[0]
    order_part = sql.split("ORDER BY", 1)[1]
    for expr in (part.strip() for part in order_part.split(",")):
        assert expr in select_part, f"ORDER BY expr {expr!r} missing from SELECT DISTINCT: {sql}"

    # Sanity check PostgreSQL compilation accepts the exact query shape too.
    pg_dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    pg_sql = str(
        select(Transaction.id, Transaction.transaction_id, Transaction.gl_posting_date)
        .distinct()
        .order_by(Transaction.gl_posting_date, Transaction.id)
        .compile(dialect=pg_dialect)
    )
    assert "gl_transaction.gl_posting_date" in pg_sql.split("FROM", 1)[0]
