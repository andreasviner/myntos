"""Regression tests for be-ledger-core deep audit (pass 1).

Covers:
1. Huge-exponent / non-finite / tiny-rate Decimal guards in ``allocation.py``
   (``_check_gross``, ``resolve_explicit_vat``), ``posting.py``
   (``validate_debit_credit_line``, ``_check_amount``, ``compute_tax``,
   ``split_gross``, ``_validate_line_tax``), and ``settlements.py``.
2. Trailing-zero whole-øre decimals (``"100.000"``) in manual vouchers posting
   cleanly after ``/kontroll`` marks them postable (no 500 ``PostingError``).
3. Cross-month manual voucher correction of a locked-month original returning
   HTTP 409 ``period_locked`` instead of 422 ``invalid_manual_voucher``.
4. Voucher numbering (``_next_voucher_number``) matching ``(journal_id,
   transaction_id)`` uniqueness across financial years, ``_journal`` savepoint
   retry on ``IntegrityError``, and descending multi-year batch manual vouchers.
5. Missing VAT accounts (2700/2710) raising ``ChartIncompleteError`` instead of
   raw ``KeyError`` in cash-flow allocation and manual vouchers.
6. Draft-voucher reversal refusal (``VoucherNotFoundError`` instead of 500),
   whitespace-only bilag search, unposted draft reversals ignored in listings,
   and safe non-numeric ``record_id`` sorting.
7. ``bilag/derived.py`` Pillow format allowlist, ``pi_heif`` option hardening,
   and oversized input guard; orphan blob cleanup in ``bilag/service.py``
   (``attach_document``) and ``POST /dokumentarkiv`` on post-flush failure.
8. ``create_company`` financial-year bounds and ``EntryContextInput.ki_overrides``
   cardinality cap.
"""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag import context as bilag_context
from myntos.domain.bilag import derived
from myntos.domain.bilag import service as bilag_service
from myntos.domain.dokumentarkiv import service as doc_service
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import posting, vouchers
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_ID,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InvalidAmountError,
    InvalidFirstFinancialYearError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import allocation, settlements
from myntos.domain.ledger.service.views import _record_id_sort_key, describe
from myntos.domain.manuelt_bilag import service as manual_service
from myntos.domain.manuelt_bilag.views import _ledger_lines
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write

ORGNR = "910000004"
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Title (Test) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
async def session_factory(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


def _setup_company(client: TestClient, *, year: int = 2026) -> dict[str, Any]:
    session = register(client, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Test Revisjon AS",
            "first_financial_year": year,
            "organisation_form": "AS",
            "vat_registered": True,
            "in_foretaksregisteret": True,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- 1. Huge-exponent & non-finite Decimal bounds ----------------------------


@pytest.mark.parametrize(
    "bad_amount",
    [
        Decimal("1e1000"),
        Decimal("1e26"),
        Decimal("1e16"),
        Decimal("0e1000"),
        Decimal("0e-1000"),
        Decimal("1e-1000"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_check_gross_rejects_huge_exponent_and_non_finite(bad_amount: Decimal) -> None:
    with pytest.raises(InvalidAmountError):
        allocation._check_gross(bad_amount)


@pytest.mark.parametrize(
    "bad_vat",
    [
        Decimal("1e1000"),
        Decimal("1e26"),
        Decimal("1e16"),
        Decimal("0e1000"),
        Decimal("1e-1000"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ],
)
def test_resolve_explicit_vat_rejects_huge_exponent_and_non_finite(bad_vat: Decimal) -> None:
    seed = TAX_CODES_BY_CODE["1"]
    with pytest.raises(InvalidAmountError):
        allocation.resolve_explicit_vat(
            Decimal("1000.00"),
            Decimal("0.25"),
            tax_code="1",
            seed=seed,
            vat_amount=bad_vat,
        )


def test_resolve_explicit_vat_rejects_huge_gross_and_tiny_rate_overflow() -> None:
    seed = TAX_CODES_BY_CODE["1"]
    with pytest.raises(InvalidAmountError):
        allocation.resolve_explicit_vat(
            Decimal("1e1000"),
            Decimal("0.25"),
            tax_code="1",
            seed=seed,
            vat_amount=Decimal("200.00"),
        )
    with pytest.raises(InvalidAmountError):
        allocation.resolve_explicit_vat(
            Decimal("100000000000000.00"),
            Decimal("0.000001"),
            tax_code="1",
            seed=seed,
            vat_amount=Decimal("100000000000.00"),
        )


@pytest.mark.parametrize(
    "bad_value",
    [
        Decimal("1e1000"),
        Decimal("1e26"),
        Decimal("1e16"),
        Decimal("0e1000"),
        Decimal("0e-1000"),
        Decimal("1e-1000"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_posting_validate_debit_credit_line_bounds_exponents(bad_value: Decimal) -> None:
    problem_debit = posting.validate_debit_credit_line(bad_value, Decimal("0.00"))
    assert problem_debit is not None
    problem_credit = posting.validate_debit_credit_line(Decimal("0.00"), bad_value)
    assert problem_credit is not None


def test_posting_compute_tax_and_split_gross_reject_nan_and_huge_decimals() -> None:
    for bad in (Decimal("1e1000"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(posting.PostingError):
            posting.compute_tax(bad, Decimal("0.25"))
        with pytest.raises(posting.PostingError):
            posting.split_gross(bad, Decimal("0.25"))
        with pytest.raises(posting.PostingError):
            posting.compute_tax(Decimal("100.00"), bad)
        with pytest.raises(posting.PostingError):
            posting.split_gross(Decimal("100.00"), bad)


def test_cashflow_and_manual_voucher_apis_reject_huge_exponent_with_422(
    client: TestClient,
) -> None:
    cid = _setup_company(client)["id"]

    # Cashflow with huge gross_amount -> 422, not 500.
    cf_huge_gross = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-03-10",
            "gross_amount": "1e1000",
            "description": "Enormt beløp",
        },
    )
    assert cf_huge_gross.status_code == 422, cf_huge_gross.text

    # Cashflow with huge explicit vat_amount -> 422, not 500.
    cf_huge_vat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-03-10",
            "gross_amount": "1000.00",
            "vat_amount": "1e1000",
            "description": "Enorm mva",
        },
    )
    assert cf_huge_vat.status_code == 422, cf_huge_vat.text

    # Manual voucher review and post with huge debit/credit -> clean finding/422, not 500.
    huge_manual_payload = {
        "occurred_on": "2026-03-10",
        "description": "Test stort beløp",
        "explanation": "Tester at enorme eksponenter avvises ryddig uten 500-feil.",
        "lines": [
            {"account_number": "6800", "debit": "1e1000", "credit": "0.00"},
            {"account_number": "1920", "debit": "0.00", "credit": "1e1000"},
        ],
    }
    review = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/kontroll",
        json=huge_manual_payload,
    )
    assert review.status_code == 200, review.text
    assert review.json()["postable"] is False
    assert any(f["code"] == "ugyldig_belop" for f in review.json()["findings"])

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json=huge_manual_payload,
    )
    assert posted.status_code == 422, posted.text
    assert posted.json()["code"] == "invalid_manual_voucher"


# --- 2. Trailing-zero whole-øre decimals in manual vouchers ------------------


def test_manual_voucher_accepts_trailing_zero_whole_ore_consistently(client: TestClient) -> None:
    """``100.000`` passes /kontroll and must also post cleanly without PostingError 500."""
    cid = _setup_company(client)["id"]
    payload = {
        "occurred_on": "2026-04-01",
        "description": "Ompostering tre desimaler",
        "explanation": "Ompostering med tre desimaler der tredje siffer er null.",
        "lines": [
            {"account_number": "6800", "debit": "100.000", "credit": "0.000"},
            {"account_number": "6300", "debit": "0.000", "credit": "100.000"},
        ],
    }
    review = write(client, "POST", f"/api/v1/companies/{cid}/manuelt-bilag/kontroll", json=payload)
    assert review.status_code == 200, review.text
    assert review.json()["postable"] is True

    posted = write(client, "POST", f"/api/v1/companies/{cid}/manuelt-bilag", json=payload)
    assert posted.status_code == 201, posted.text
    assert Decimal(posted.json()["total"]) == Decimal("100.00")


# --- 3. Cross-month manual correction of a locked-month original -------------


def test_manual_voucher_correction_of_locked_original_into_open_month_returns_409(
    client: TestClient,
) -> None:
    cid = _setup_company(client)["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2026-01-15",
            "description": "Januar-ompostering",
            "explanation": "Opprinnelig ompostering ført i januar før periodelås.",
            "lines": [
                {"account_number": "6800", "debit": "250.00", "credit": "0.00"},
                {"account_number": "6300", "debit": "0.00", "credit": "250.00"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    voucher_id = created.json()["id"]

    # Lock January; February stays open.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 1},
    )
    assert lock.status_code == 200, lock.text

    # Correcting January's voucher with a replacement dated in open February must
    # return 409 period_locked (naming 2026-01), never 422 invalid_manual_voucher.
    corrected = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/manuelt-bilag/{voucher_id}",
        json={
            "occurred_on": "2026-02-10",
            "description": "Rettet ompostering",
            "explanation": "Forsøk på å rette låst januar-bilag med erstatning i februar.",
            "lines": [
                {"account_number": "6800", "debit": "300.00", "credit": "0.00"},
                {"account_number": "6300", "debit": "0.00", "credit": "300.00"},
            ],
        },
    )
    assert corrected.status_code == 409, corrected.text
    assert corrected.json()["code"] == "period_locked"
    assert "2026-01" in corrected.json()["detail"]


# --- 4. Descending multi-year batch & voucher numbering & journal race -------


def test_manual_voucher_batch_descending_years_posts_atomically(client: TestClient) -> None:
    cid = _setup_company(client, year=2025)["id"]
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/batch",
        json={
            "vouchers": [
                {
                    "occurred_on": "2026-02-01",
                    "description": "Bilag 2026 først",
                    "explanation": "Første bilag i batch er datert i 2026.",
                    "lines": [
                        {"account_number": "6800", "debit": "100.00", "credit": "0.00"},
                        {"account_number": "6300", "debit": "0.00", "credit": "100.00"},
                    ],
                },
                {
                    "occurred_on": "2025-12-15",
                    "description": "Bilag 2025 etterpå",
                    "explanation": "Andre bilag i batch er datert i 2025 (synkende år).",
                    "lines": [
                        {"account_number": "6800", "debit": "200.00", "credit": "0.00"},
                        {"account_number": "6300", "debit": "0.00", "credit": "200.00"},
                    ],
                },
            ]
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["count"] == 2
    assert body["vouchers"][0]["voucher_no"] == "2026-0001"
    assert body["vouchers"][1]["voucher_no"] == "2025-0001"


async def _seed_org_user(db: AsyncSession, slug: str) -> tuple[Organization, User]:
    org = Organization(slug=slug, name=f"Org {slug}")
    db.add(org)
    await db.flush()
    user = User(email=f"{slug}@example.no", full_name=f"User {slug}", password_hash="x")
    db.add(user)
    await db.flush()
    return org, user


async def test_next_voucher_number_avoids_cross_year_prefix_collision(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "num-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Num AS",
            first_financial_year=2025,
        )
        journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert journal is not None
        # Simulate an edge-case voucher carrying "2026-0001" with financial_year=2025.
        db.add(
            Transaction(
                journal_id=journal.id,
                transaction_id="2026-0001",
                financial_year=2025,
                period=12,
                transaction_date=date(2025, 12, 31),
                gl_posting_date=date(2025, 12, 31),
                description="Kryssårsprefiks",
            )
        )
        await db.flush()

        next_no = await allocation._next_voucher_number(db, journal.id, 2026)
        assert next_no == "2026-0002"


async def test_manual_journal_retries_on_concurrent_integrity_error(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "race-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Race AS",
            first_financial_year=2026,
        )
        # Pre-insert MANUELT journal, then force the first SELECT to return None
        # so _journal hits the IntegrityError savepoint recovery path.
        existing = Journal(
            company_id=company.id,
            journal_id="MANUELT",
            description="Manuelle bilag",
            journal_type="diverse",
        )
        db.add(existing)
        await db.flush()

        real_scalar = db.scalar
        calls = 0

        async def _flaky_scalar(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == 1:
                return None
            return await real_scalar(*args, **kwargs)

        monkeypatch.setattr(db, "scalar", _flaky_scalar)
        recovered = await manual_service._journal(db, company)
        assert recovered.id == existing.id


# --- 5. Missing VAT accounts -> ChartIncompleteError, not raw KeyError -------


async def test_missing_vat_account_raises_chart_incomplete_error(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "chart-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Chart AS",
            first_financial_year=2026,
            vat_registered=True,
        )
        accounts = await allocation._accounts_by_number(db, company)
        accounts_without_2710 = {k: v for k, v in accounts.items() if k != INPUT_VAT_ACCOUNT}
        accounts_without_2700 = {k: v for k, v in accounts.items() if k != OUTPUT_VAT_ACCOUNT}

        tax_in = await db.scalar(
            select(TaxCode).where(TaxCode.company_id == company.id, TaxCode.code == "1")
        )
        assert tax_in is not None

        with pytest.raises(ChartIncompleteError, match=INPUT_VAT_ACCOUNT):
            manual_service._split(
                index=1,
                line=manual_service.LineInput(account_number="6800", debit=Decimal("125.00")),
                account=accounts["6800"],
                party=None,
                text="Test",
                tax=tax_in,
                rate=Decimal("0.25"),
                accounts=accounts_without_2710,
            )

        tax_out = await db.scalar(
            select(TaxCode).where(TaxCode.company_id == company.id, TaxCode.code == "3")
        )
        assert tax_out is not None
        with pytest.raises(ChartIncompleteError, match=OUTPUT_VAT_ACCOUNT):
            manual_service._split(
                index=1,
                line=manual_service.LineInput(account_number="3000", credit=Decimal("125.00")),
                account=accounts["3000"],
                party=None,
                text="Test",
                tax=tax_out,
                rate=Decimal("0.25"),
                accounts=accounts_without_2700,
            )


# --- 6. Settlements non-finite / huge FX & overpayment bounds ----------------


async def test_settlements_reject_non_finite_and_huge_fx_and_overpayment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "settle-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Settle AS",
            first_financial_year=2026,
        )
        for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("1e1000")):
            with pytest.raises(InvalidAmountError):
                await settlements.record_invoice_payment(
                    db,
                    company=company,
                    document_pk=1,
                    party_pk=None,
                    occurred_on=date(2026, 3, 1),
                    amount=Decimal("100.00"),
                    description="Test",
                    overpayment_nok=bad,
                )
            with pytest.raises(InvalidAmountError):
                await settlements.record_invoice_payment(
                    db,
                    company=company,
                    document_pk=1,
                    party_pk=None,
                    occurred_on=date(2026, 3, 1),
                    amount=Decimal("100.00"),
                    description="Test",
                    fx_gain_loss_nok=bad,
                )
            with pytest.raises(InvalidAmountError):
                await settlements.record_credit_note_refund(
                    db,
                    company=company,
                    credit_note_pk=1,
                    party_pk=None,
                    occurred_on=date(2026, 3, 1),
                    paid_nok=Decimal("100.00"),
                    description="Test",
                    fx_gain_loss_nok=bad,
                )


# --- 7. Draft reversal refusal, non-numeric record_id, whitespace search -----


async def test_reverse_cash_flow_refuses_unposted_draft_with_not_found(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "draft-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Draft AS",
            first_financial_year=2026,
        )
        journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert journal is not None
        draft = Transaction(
            journal_id=journal.id,
            transaction_id="2026-9999",
            financial_year=2026,
            period=3,
            transaction_date=date(2026, 3, 1),
            gl_posting_date=date(2026, 3, 1),
            description="Upublisert utkast",
            posted_at=None,
        )
        db.add(draft)
        await db.flush()

        with pytest.raises(VoucherNotFoundError):
            await ledger_service.reverse_cash_flow(
                db, company=company, voucher_pk=draft.id, created_by_user_id=user.id
            )


def test_non_numeric_record_id_sorting_does_not_crash() -> None:
    acc_bank = Account(account_number="1920", description="Bank")
    acc_cost = Account(account_number="6800", description="Kontor")
    tx = Transaction(
        id=1,
        transaction_id="2026-0001",
        financial_year=2026,
        period=3,
        transaction_date=date(2026, 3, 1),
        gl_posting_date=date(2026, 3, 1),
        description="Test",
        voucher_type="sammensatt",
    )
    tx.lines = [
        TransactionLine(
            record_id="L-2",
            account=acc_cost,
            description="Linje B",
            debit=Decimal("50.00"),
            credit=Decimal("0.00"),
            entry_type="kontorrekvisita",
        ),
        TransactionLine(
            record_id="10",
            account=acc_bank,
            description="Bank",
            debit=Decimal("0.00"),
            credit=Decimal("50.00"),
        ),
        TransactionLine(
            record_id="2",
            account=acc_cost,
            description="Linje A",
            debit=Decimal("0.00"),
            credit=Decimal("0.00"),
        ),
    ]
    ordered = sorted(tx.lines, key=_record_id_sort_key)
    assert [ln.record_id for ln in ordered] == ["2", "10", "L-2"]
    assert [ln.record_id for ln in _ledger_lines(tx)] == ["2", "10", "L-2"]
    view = describe(tx)
    assert view is not None
    assert len(view.parts) == 1


def test_bilag_list_ignores_whitespace_only_search(client: TestClient) -> None:
    cid = _setup_company(client)["id"]
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-03-10",
            "gross_amount": "1250.00",
            "description": "Konsulenttjenester",
        },
    )
    assert posted.status_code == 201, posted.text

    res = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "sok": "   "})
    assert res.status_code == 200, res.text
    assert res.json()["total_count"] == 1


async def test_vouchers_hide_reversed_ignores_unposted_draft_reversal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "unposted-rev")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Unposted Rev AS",
            first_financial_year=2026,
        )
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("200.00"),
            description="Kjøp",
            created_by_user_id=user.id,
        )
        # Attach an unposted draft reversal row; it must not hide or mark ``tx`` reversed.
        db.add(
            Transaction(
                journal_id=tx.journal_id,
                transaction_id="2026-9998",
                financial_year=2026,
                period=3,
                transaction_date=date(2026, 3, 10),
                gl_posting_date=date(2026, 3, 10),
                description="Utkast reversering",
                reverses_transaction_pk=tx.id,
                posted_at=None,
            )
        )
        await db.flush()

        page = await vouchers.list_vouchers(db, company=company, year=2026, hide_reversed=True)
        assert page.total_count == 1
        assert page.vouchers[0].id == tx.id
        assert page.vouchers[0].reversed_by_id is None

        single = await vouchers.get_voucher(db, company=company, voucher_pk=tx.id)
        assert single.reversed_by_id is None


# --- 8. Bilag derived.py hardening & orphan R2 blob cleanup ------------------


def test_derived_render_refuses_unlisted_pillow_formats_like_bmp() -> None:
    bmp_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 20, 30)).save(bmp_buf, format="BMP")
    with pytest.raises(UnidentifiedImageError):
        derived.render("reading", bmp_buf.getvalue())


async def test_derived_isolated_rejects_empty_and_oversized_input_before_spawn() -> None:
    with pytest.raises(derived.DerivationError):
        await derived.reading_copy(b"")
    with pytest.raises(derived.DerivationError):
        await derived._isolated("reading", b"x" * (derived._MAX_STDIN_IMAGE_BYTES + 1))


async def test_attach_document_cleans_up_orphan_blob_on_db_flush_failure(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalDocumentStorage(tmp_path / "bilag")
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "orphan-test")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Orphan AS",
            first_financial_year=2026,
        )
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("100.00"),
            description="Test",
            created_by_user_id=user.id,
        )
        await db.commit()

        async def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise IntegrityError("INSERT", {}, Exception("simulated flush failure"))

        monkeypatch.setattr(bilag_service, "link_prepared_attachment", _boom)

        with pytest.raises(IntegrityError):
            await bilag_service.attach_document(
                db,
                storage,
                company=company,
                transaction=tx,
                content=PDF_BYTES,
                filename="kvittering.pdf",
                uploaded_by_user_id=user.id,
            )

    stored_files = list((tmp_path / "bilag").rglob("*.pdf"))
    assert stored_files == []


def test_dokumentarkiv_upload_cleans_up_orphan_blob_on_post_flush_failure(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid = _setup_company(client)["id"]

    async def _boom_describe(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated post-flush failure")

    monkeypatch.setattr(doc_service, "describe", _boom_describe)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokumentarkiv",
        files={"file": ("avtale.pdf", PDF_BYTES, "application/pdf")},
        data={"title": "Låneavtale"},
    )
    assert resp.status_code == 500

    stored_files = list((tmp_path / "bilag").rglob("*.pdf"))
    assert stored_files == []
    listed = client.get(f"/api/v1/companies/{cid}/dokumentarkiv")
    assert listed.status_code == 200
    assert listed.json() == []


# --- 9. Company year bounds & EntryContextInput ki_overrides cap -------------


async def test_create_company_rejects_out_of_range_first_financial_year(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "year-bounds")
        for bad_year in (1999, 2101):
            with pytest.raises(InvalidFirstFinancialYearError):
                await ledger_service.create_company(
                    db,
                    organization=org,
                    created_by_user_id=user.id,
                    orgnr=ORGNR,
                    name="Year Bounds AS",
                    first_financial_year=bad_year,
                )


def test_entry_context_input_bounds_ki_overrides_count() -> None:
    too_many = {
        f"field_{i}": bilag_context.FieldOverrideInput(proposed="a", chosen="b") for i in range(61)
    }
    with pytest.raises(ValidationError):
        bilag_context.EntryContextInput(ki_overrides=too_many)
