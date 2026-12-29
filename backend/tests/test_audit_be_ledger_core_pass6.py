"""Regression tests for be-ledger-core deep audit (pass 6).

Covers:
1. Caller-supplied unknown ``payment_account_number`` raises 404
   ``AccountNotFoundError`` (not 500 ``ChartIncompleteError``), and non-bank
   ``payment_method`` with a custom ``payment_account_number`` fails early with
   422 ``InvalidAccountNumberError`` across ``record_cash_flow``,
   ``record_composite``, ``record_supplier_invoice_payment``, and
   ``record_liability_payout``, while missing system default accounts still
   raise ``ChartIncompleteError``.
2. ``bank_accounts._resolve_or_provision_gl_account`` rejects ``1900``
   (``CASH_ACCOUNT``) with 422 ``InvalidBankAccountError`` (matching
   ``update_bank_account_gl_mapping``), and ``update_bank_account`` keeps an
   external account's provisioned 196x GL account when ``ledger_account_number``
   is passed as ``None`` (and provisions 196x when converting a ``norsk_bank``
   explicitly mapped to ``"1920"`` into an external kind).
3. ``POST /manuelt-bilag/batch`` pre-opens missing valid future financial years
   inside the savepoint in ascending order BEFORE ``Journal(MANUELT) FOR UPDATE``
   is acquired, rolling back newly opened years atomically on validation failure;
   and ``manuelt_bilag.guards._lock_voucher_years`` locks distinct
   ``original.financial_year`` rows ``FOR SHARE`` in ascending order.
4. NUL-byte (``\\x00``) protection before PostgreSQL binds across
   ``views.list_cash_flows`` (search), ``allocation._resolve_tax_code``,
   ``vouchers.list_vouchers`` (journal, account_number, search),
   ``companies.create_company`` / ``update_company_profile``,
   ``lookups.write_voucher_explanation``, ``manuelt_bilag.service._plan``
   (tax_code, account_number), and ``GET /regnskap/hovedbok`` (+ ``/pdf``,
   ``/csv``) ``konto`` filter.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import lookups, parties, vouchers
from myntos.domain.ledger.chart import BANK_ACCOUNT, CASH_ACCOUNT
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    ChartIncompleteError,
    InvalidAccountNumberError,
    InvalidBankAccountError,
    UnknownTaxCodeError,
)
from myntos.domain.ledger.models import (
    Account,
    FinancialYear,
    PartyType,
)
from myntos.domain.ledger.service import (
    CompositePart,
    PaymentMethod,
    allocation,
    bank_accounts,
    companies,
    financial_years,
    recording,
    settlements,
    views,
)
from myntos.domain.manuelt_bilag import guards as manual_guards
from myntos.domain.manuelt_bilag import service as manual_service
from myntos.domain.manuelt_bilag.views import LineInput, VoucherInput
from tests.conftest import register, write

ORGNR = "910000004"


@pytest.fixture
async def session_factory(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_org_user(db: AsyncSession, suffix: str) -> tuple[Organization, User]:
    org = Organization(slug=f"pass6-{suffix}", name=f"Pass6 Org {suffix}")
    db.add(org)
    await db.flush()
    user = User(
        email=f"pass6-{suffix}@example.no",
        full_name=f"Pass6 Bruker {suffix}",
        password_hash="x",
    )
    db.add(user)
    await db.flush()
    return org, user


def _create_api_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Pass6 Test AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    user = register(client, email=email, full_name="Pass6 Eier")
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": user["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": vat_registered,
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# ---------------------------------------------------------------------------
# 1. Caller-supplied unknown payment_account_number -> 404 (not 500)
# ---------------------------------------------------------------------------


def test_cashflow_and_composite_unknown_payment_account_returns_404_not_500(
    client: TestClient,
) -> None:
    co = _create_api_company(client, email="pass6-pay-acct@example.no")
    cid = co["id"]

    # Ordinary cashflow: unknown payment_account_number -> 404 account_not_found.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-03-01",
            "gross_amount": "250.00",
            "description": "Ukjent betalingskonto",
            "payment_method": "bank",
            "payment_account_number": "9999",
        },
    )
    assert r1.status_code == 404, r1.text
    assert r1.json()["code"] == "account_not_found"

    # Non-bank payment_method with unknown payment_account_number -> 422, not 500.
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-03-01",
            "gross_amount": "250.00",
            "description": "Kontant med egen betalingskonto",
            "payment_method": "kontant",
            "payment_account_number": "9999",
        },
    )
    assert r2.status_code == 422, r2.text
    assert r2.json()["code"] == "invalid_account_number"

    # Composite cashflow: unknown payment_account_number -> 404 account_not_found.
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": "2026-03-02",
            "description": "Sammensatt ukjent konto",
            "payment_method": "bank",
            "payment_account_number": "9999",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "100.00"},
                {"type_code": "kontorrekvisita", "gross_amount": "150.00"},
            ],
        },
    )
    assert r3.status_code == 404, r3.text
    assert r3.json()["code"] == "account_not_found"


async def test_settlements_and_recording_distinguish_missing_custom_vs_system_payment_account(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pay-acct-domain")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Pay Acct AS",
            first_financial_year=2026,
        )
        sup = await parties.create_party(
            db, company=company, party_type=PartyType.LEVERANDOR, name="Leverandør AS"
        )

        # Custom unknown payment_account_number -> AccountNotFoundError (404).
        with pytest.raises(AccountNotFoundError, match="9999"):
            await settlements.record_supplier_invoice_payment(
                db,
                company=company,
                supplier_invoice_pk=999999,
                party_pk=sup.id,
                occurred_on=date(2026, 3, 10),
                amount=Decimal("500.00"),
                description="Betaling med ukjent konto",
                payment_account_number="9999",
            )

        with pytest.raises(AccountNotFoundError, match="9999"):
            await settlements.record_liability_payout(
                db,
                company=company,
                debit_account_number="2930",
                occurred_on=date(2026, 3, 10),
                amount=Decimal("500.00"),
                description="Utbetaling med ukjent konto",
                payment_account_number="9999",
            )

        with pytest.raises(InvalidAccountNumberError):
            await recording.record_composite(
                db,
                company=company,
                occurred_on=date(2026, 3, 10),
                description="Kontant med ukjent betalingskonto",
                parts=[
                    CompositePart(type_code="varekjop", gross_amount=Decimal("100.00")),
                    CompositePart(type_code="kontorrekvisita", gross_amount=Decimal("50.00")),
                ],
                payment_method=PaymentMethod.KONTANT,
                payment_account_number="9999",
            )

        # Deleting the default system 1920 account still raises ChartIncompleteError.
        acc_1920 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == BANK_ACCOUNT
            )
        )
        assert acc_1920 is not None
        await db.delete(acc_1920)
        await db.flush()

        with pytest.raises(ChartIncompleteError, match=BANK_ACCOUNT):
            await recording.record_cash_flow(
                db,
                company=company,
                type_code="varekjop",
                occurred_on=date(2026, 3, 11),
                gross_amount=Decimal("100.00"),
                description="Mangler 1920",
            )


# ---------------------------------------------------------------------------
# 2. bank_accounts: refuse 1900 CASH_ACCOUNT & preserve external 196x GL
# ---------------------------------------------------------------------------


def test_bank_accounts_refuse_1900_cash_account_via_api(client: TestClient) -> None:
    co = _create_api_company(client, email="pass6-bank-1900@example.no")
    cid = co["id"]
    primary_id = co["bank_accounts"][0]["id"]

    # Adding a bank account mapped to 1900 (Kontanter) is refused with 422.
    add_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "12345678903",
            "account_kind": "norsk_bank",
            "label": "Feil kassekonto",
            "ledger_account_number": CASH_ACCOUNT,
        },
    )
    assert add_resp.status_code == 422, add_resp.text
    assert add_resp.json()["code"] == "invalid_bank_account"

    # Updating an existing bank account to 1900 is also refused with 422.
    patch_resp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{primary_id}",
        json={"ledger_account_number": CASH_ACCOUNT},
    )
    assert patch_resp.status_code == 422, patch_resp.text
    assert patch_resp.json()["code"] == "invalid_bank_account"


async def test_update_bank_account_external_preserves_196x_and_provisions_from_explicit_1920(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "bank-196x-preserve")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Megler Preserve AS",
            first_financial_year=2026,
            bank_account="15062033158",
        )
        # First broker auto-provisions 1960.
        broker1 = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="Nordnet",
        )
        assert broker1.ledger_account_number == "1960"
        assert broker1.account == "1960"

        # Second broker auto-provisions 1961.
        broker2 = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="Pareto",
        )
        assert broker2.ledger_account_number == "1961"
        assert broker2.account == "1961"

        # Sending ledger_account_number=None on an existing broker keeps 1961
        # (never silently resets to None/1920 or collides with 1960 on account="").
        updated_broker2 = await bank_accounts.update_bank_account(
            db,
            company=company,
            bank_account_pk=broker2.id,
            account="",
            label="Pareto ASK",
            ledger_account_number=None,
        )
        assert updated_broker2.ledger_account_number == "1961"
        assert updated_broker2.account == "1961"

        # Norwegian account explicitly mapped to "1920" converted to aksjemegler
        # (with ledger_account_number omitted) provisions 1962 cleanly.
        second_no = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="12345678903",
            account_kind=BankAccountKind.NORSK_BANK.value,
            label="Driftskonto 2",
            ledger_account_number=BANK_ACCOUNT,
        )
        assert second_no.ledger_account_number == BANK_ACCOUNT

        converted = await bank_accounts.update_bank_account(
            db,
            company=company,
            bank_account_pk=second_no.id,
            account="",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="DNB Markets",
        )
        assert converted.ledger_account_number == "1962"
        assert converted.account == "1962"

        # Rejecting 1900 directly in the domain too.
        with pytest.raises(InvalidBankAccountError):
            await bank_accounts.update_bank_account(
                db,
                company=company,
                bank_account_pk=converted.id,
                ledger_account_number=CASH_ACCOUNT,
            )

        # Clearing ledger_account_number=None on a norsk_bank still resets to None (default 1920).
        third_no = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="15062033166",
            account_kind=BankAccountKind.NORSK_BANK.value,
            label="Sparekonto",
            ledger_account_number="1921",
        )
        assert third_no.ledger_account_number == "1921"
        reset_no = await bank_accounts.update_bank_account(
            db,
            company=company,
            bank_account_pk=third_no.id,
            ledger_account_number=None,
        )
        assert reset_no.ledger_account_number is None


# ---------------------------------------------------------------------------
# 3. Manual voucher batch multi-year lock order & savepoint rollback
# ---------------------------------------------------------------------------


def test_manual_voucher_batch_preopens_future_year_before_journal_lock_and_rolls_back(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    co = _create_api_company(client, email="pass6-batch-lock@example.no")
    cid = co["id"]

    # Record the order of ensure_financial_year vs _next_voucher_number (which
    # acquires Journal(MANUELT) FOR UPDATE) across an ascending multi-year batch
    # spanning existing 2026 and unopened 2027.
    events: list[tuple[str, int]] = []
    orig_ensure = financial_years.ensure_financial_year
    orig_next_no = allocation._next_voucher_number

    async def tracked_ensure(
        db: AsyncSession,
        company: Any,
        year: int,
        *,
        on: date | None = None,
        lock: bool = False,
    ) -> FinancialYear:
        events.append(("fy", year))
        return await orig_ensure(db, company, year, on=on, lock=lock)

    async def tracked_next_no(db: AsyncSession, journal_id: int, year: int) -> str:
        events.append(("journal", year))
        return await orig_next_no(db, journal_id, year)

    monkeypatch.setattr("myntos.domain.ledger.service.ensure_financial_year", tracked_ensure)
    monkeypatch.setattr("myntos.domain.ledger.service._next_voucher_number", tracked_next_no)

    # First: failing batch (voucher 1 unbalanced) must roll back BOTH voucher 0
    # AND the pre-opened 2027 financial year cleanly.
    bad_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": "2026-12-31",
                    "description": "Gyldig 2026-bilag",
                    "explanation": "Avsetning ved årsslutt 2026",
                    "lines": [
                        {"account_number": "6800", "debit": "100.00"},
                        {"account_number": "2050", "credit": "100.00"},
                    ],
                },
                {
                    "occurred_on": "2027-01-05",
                    "description": "Ubalansert 2027-bilag",
                    "explanation": "Skal feile og rulle tilbake alt",
                    "lines": [
                        {"account_number": "6800", "debit": "100.00"},
                        {"account_number": "2050", "credit": "50.00"},
                    ],
                },
            ]
        },
    )
    assert bad_resp.status_code == 422, bad_resp.text
    assert bad_resp.json()["failed_index"] == 1

    # Verify FY 2027 was rolled back and not orphaned by the failed batch.
    regnskap_resp = client.get(f"/api/v1/companies/{cid}/regnskap")
    assert regnskap_resp.status_code == 200
    assert [y["year"] for y in regnskap_resp.json()["years"]] == [2026]

    # Now: valid ascending [2026, 2027] batch must open/lock 2027 BEFORE the
    # first Journal(MANUELT) lock occurs!
    events.clear()
    ok_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": "2026-12-31",
                    "description": "Gyldig 2026-bilag",
                    "explanation": "Avsetning ved årsslutt 2026",
                    "lines": [
                        {"account_number": "6800", "debit": "100.00"},
                        {"account_number": "2050", "credit": "100.00"},
                    ],
                },
                {
                    "occurred_on": "2027-01-05",
                    "description": "Gyldig 2027-bilag",
                    "explanation": "Reversering av avsetning i 2027",
                    "lines": [
                        {"account_number": "2050", "debit": "100.00"},
                        {"account_number": "6800", "credit": "100.00"},
                    ],
                },
            ]
        },
    )
    assert ok_resp.status_code == 201, ok_resp.text
    assert ok_resp.json()["count"] == 2

    first_journal_idx = next(i for i, (kind, _) in enumerate(events) if kind == "journal")
    fy_years_before_journal = [yr for kind, yr in events[:first_journal_idx] if kind == "fy"]
    assert 2027 in fy_years_before_journal


async def test_lock_voucher_years_locks_distinct_financial_year_in_ascending_order(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "lock-voucher-years")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Lock Years AS",
            first_financial_year=2025,
        )
        await financial_years.ensure_financial_year(db, company, 2026)

        calls: list[tuple[int, date | None, bool]] = []
        orig_ensure = financial_years.ensure_financial_year

        async def spy_ensure(
            session: AsyncSession,
            co: Any,
            year: int,
            *,
            on: date | None = None,
            lock: bool = False,
        ) -> FinancialYear:
            calls.append((year, on, lock))
            return await orig_ensure(session, co, year, on=on, lock=lock)

        monkeypatch.setattr("myntos.domain.ledger.service.ensure_financial_year", spy_ensure)

        locked = await manual_guards._lock_voucher_years(
            db,
            company,
            {date(2026, 2, 15)},
            extra_years={2025},
        )
        assert sorted(locked) == [2025, 2026]
        assert calls == [
            (2025, None, True),
            (2026, date(2026, 2, 15), False),
        ]


# ---------------------------------------------------------------------------
# 4. NUL-byte (\x00) guards across query & write paths
# ---------------------------------------------------------------------------


async def test_nul_bytes_guarded_in_views_allocation_vouchers_companies_lookups_and_manual(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "nul-guards")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Nul\x00 Selskap AS",
            first_financial_year=2026,
            address_line="Storgata\x00 1",
            postal_code="01\x0050",
            city="Os\x00lo",
            organisation_form="A\x00S",
            vat_registered=True,
        )
        assert company.name == "Nul Selskap AS"
        assert company.address_line == "Storgata 1"
        assert company.postal_code == "0150"
        assert company.city == "Oslo"
        assert company.organisation_form == "AS"

        updated_co = await companies.update_company_profile(
            db,
            company=company,
            name="Oppdatert\x00 AS",
            address_line="Ny\x00 vei 2",
            postal_code="02\x0050",
            city="Ber\x00gen",
            email="post\x00@example.no",
            invoice_bcc_email="bcc\x00@example.no",
            organisation_form="A\x00S",
        )
        assert updated_co.name == "Oppdatert AS"
        assert updated_co.address_line == "Ny vei 2"
        assert updated_co.postal_code == "0250"
        assert updated_co.city == "Bergen"
        assert updated_co.email == "post@example.no"
        assert updated_co.invoice_bcc_email == "bcc@example.no"

        tx = await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 4, 1),
            gross_amount=Decimal("250.00"),
            description="Varekjøp fra leverandør",
            created_by_user_id=user.id,
        )

        # lookups.write_voucher_explanation strips NUL bytes defensively.
        await lookups.write_voucher_explanation(db, company, tx, "Begrunnelse\x00 med nul")
        expl = await db.scalar(
            select(VoucherExplanation).where(VoucherExplanation.transaction_pk == tx.id)
        )
        assert expl is not None
        assert expl.text == "Begrunnelse med nul"

        # allocation._resolve_tax_code rejects NUL without touching the DB.
        with pytest.raises(UnknownTaxCodeError) as exc_info:
            await allocation._resolve_tax_code(db, company, "1\x00")
        assert "\x00" not in str(exc_info.value)

        # views.list_cash_flows sanitizes NUL in search (matches cleaned term, no PG crash).
        found_cf = await views.list_cash_flows(db, company=company, search="Vare\x00kjøp")
        assert [row.id for row in found_cf] == [tx.id]
        all_cf = await views.list_cash_flows(db, company=company, search="\x00   ")
        assert [row.id for row in all_cf] == [tx.id]

        # vouchers.list_vouchers guards NUL in search, journal, and account_number.
        page_search = await vouchers.list_vouchers(
            db, company=company, year=2026, search="Vare\x00kjøp"
        )
        assert [v.id for v in page_search.vouchers] == [tx.id]

        page_bad_journal = await vouchers.list_vouchers(
            db, company=company, year=2026, journal="KONTANT\x00"
        )
        assert page_bad_journal.total_count == 0
        assert page_bad_journal.vouchers == []

        with pytest.raises(AccountNotFoundError) as acc_err:
            await vouchers.list_vouchers(db, company=company, year=2026, account_number="1920\x00")
        assert "\x00" not in str(acc_err.value)

        # manuelt_bilag._plan guards NUL in tax_code and account_number without PG errors.
        rev = await manual_service.review(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(2026, 4, 2),
                description="Test NUL i kode",
                explanation="Gyldig begrunnelse for test av nul-tegn",
                lines=[
                    LineInput(
                        account_number="6800\x00",
                        debit=Decimal("100.00"),
                        tax_code="1\x00",
                    ),
                    LineInput(account_number="2050", credit=Decimal("100.00")),
                ],
            ),
            today=date(2026, 4, 2),
        )
        assert not rev.postable
        finding_codes = {f.code for f in rev.findings}
        assert "ukjent_konto" in finding_codes
        assert "ugyldig_mva_kode" in finding_codes
        assert all("\x00" not in f.message for f in rev.findings)


def test_regnskap_hovedbok_endpoints_reject_nul_konto_with_404(client: TestClient) -> None:
    co = _create_api_company(client, email="pass6-regnskap-nul@example.no")
    cid = co["id"]

    for suffix in ("", "/pdf", "/csv"):
        resp = client.get(
            f"/api/v1/companies/{cid}/regnskap/hovedbok{suffix}",
            params={"konto": "1920\x00"},
        )
        assert resp.status_code == 404, f"{suffix}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "account_not_found"
        assert "\x00" not in resp.json()["detail"]
