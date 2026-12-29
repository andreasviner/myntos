"""Regression tests for pass-4 audit of be-aarsregnskap-arsoppgjor."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import prior_import
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap._loaders import _load_fixed_asset_summary
from myntos.aarsregnskap.compute import (
    DraftInput,
    LedgerAccountBalance,
    ShareholderSummary,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.core.clock import utc_now
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetDepreciation,
)
from myntos.domain.anlegg.rules import ACCOUNTING_METHOD_LINEAR_MONTHLY, Saldogruppe
from myntos.domain.identity.models import Organization
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    Transaction,
)
from myntos.integrations.aarsregnskap import AarsregnskapClient
from myntos.integrations.altinn.instances import Instance, InstanceRef
from tests.conftest import register, write
from tests.test_aarsregnskap_api import (
    _create_closed_as,
    _enable_brreg_env,
    _stub_brreg_altinn,
)


@pytest.mark.asyncio
async def test_note4_fixed_assets_excludes_linear_monthly_tax_depreciation_in_collective_group(
    tmp_path: Path,
) -> None:
    """Note 4 must not double-count tax depreciation for linear_monthly assets in collective saldi.

    Verifies BOTH:
    - Year 1 (2025): mixed collective Saldogruppe D (1 saldo machine + 1 linear_monthly car on
      same account, plus a standalone linear_monthly office asset in Saldogruppe A) with annual
      AVSKR tax rows and monthly FixedAssetAccountingEvent rows.
    - Year 2 (2026): gross opening cost still reconstructs from tax saldo_year.opening +
      prior_tax_dep while accumulated depreciation counts ONLY GL-booked depreciation.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import myntos.db.models  # noqa: F401
    from myntos.db.base import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'note4.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with sessions() as db:
            org = Organization(slug="anlegg-test-org", name="Anlegg Test Org")
            db.add(org)
            await db.flush()
            co = Company(
                organization_id=org.id,
                orgnr="910000004",
                name="Note4 Anlegg AS",
                organisation_form="AS",
            )
            db.add(co)
            await db.flush()
            db.add_all(
                [
                    FinancialYear(
                        company_id=co.id,
                        year=2025,
                        start_date=date(2025, 1, 1),
                        end_date=date(2025, 12, 31),
                    ),
                    FinancialYear(
                        company_id=co.id,
                        year=2026,
                        start_date=date(2026, 1, 1),
                        end_date=date(2026, 12, 31),
                    ),
                    Account(
                        company_id=co.id,
                        account_number="1200",
                        description="Maskiner",
                        account_type=AccountType.EIENDEL,
                    ),
                    Account(
                        company_id=co.id,
                        account_number="1280",
                        description="Kontormaskiner",
                        account_type=AccountType.EIENDEL,
                    ),
                ]
            )
            journal = Journal(
                company_id=co.id,
                journal_id="AVSKR",
                description="Avskrivning",
                journal_type="A",
            )
            db.add(journal)
            await db.flush()

            # 1) Saldo-method machine in Saldogruppe D (100k on 1200): 20k in 2025, 16k in 2026.
            saldo_machine = FixedAsset(
                company_id=co.id,
                description="Saldo-maskin",
                saldogruppe=Saldogruppe.D.value,
                account_number="1200",
                acquired_on=date(2025, 1, 1),
                cost=Decimal("100000.00"),
            )
            # 2) linear_monthly machine sharing Saldogruppe D & account 1200 (100k, 25k/yr linear)
            linear_d = FixedAsset(
                company_id=co.id,
                description="Lineær maskin",
                saldogruppe=Saldogruppe.D.value,
                account_number="1200",
                acquired_on=date(2025, 1, 1),
                cost=Decimal("100000.00"),
                accounting_depreciation_method=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                useful_life_months=48,
            )
            # 3) Standalone linear_monthly asset in Saldogruppe A (100k on 1280, 25k/yr linear)
            linear_a = FixedAsset(
                company_id=co.id,
                description="Lineær PC",
                saldogruppe=Saldogruppe.A.value,
                account_number="1280",
                acquired_on=date(2025, 1, 1),
                cost=Decimal("100000.00"),
                accounting_depreciation_method=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                useful_life_months=48,
            )
            db.add_all([saldo_machine, linear_d, linear_a])
            await db.flush()

            tx25 = Transaction(
                journal_id=journal.id,
                transaction_id="AVSKR-2025-1",
                financial_year=2025,
                period=12,
                transaction_date=date(2025, 12, 31),
                gl_posting_date=date(2025, 12, 31),
                description="Avskrivning 2025",
                posted_at=utc_now(),
            )
            tx26 = Transaction(
                journal_id=journal.id,
                transaction_id="AVSKR-2026-1",
                financial_year=2026,
                period=12,
                transaction_date=date(2026, 12, 31),
                gl_posting_date=date(2026, 12, 31),
                description="Avskrivning 2026",
                posted_at=utc_now(),
            )
            db.add_all([tx25, tx26])
            await db.flush()

            # Full tax FixedAssetDepreciation rows (as written by avskrivning.post):
            # - 2025: group D has 200k basis -> 40k tax dep (20k saldo + 20k linear);
            #         group A has 100k basis -> 30k tax dep (0k GL, 30k linear).
            # - 2026: group D has 160k basis -> 32k tax dep (16k saldo + 16k linear);
            #         group A has 70k basis -> 21k tax dep (0k GL, 21k linear).
            db.add_all(
                [
                    FixedAssetDepreciation(
                        company_id=co.id,
                        year=2025,
                        transaction_pk=tx25.id,
                        saldo_key="d",
                        saldogruppe=Saldogruppe.D.value,
                        account_number="1200",
                        kind=anlegg_saldo.DEPRECIATION,
                        amount=Decimal("40000.00"),
                    ),
                    FixedAssetDepreciation(
                        company_id=co.id,
                        year=2025,
                        transaction_pk=tx25.id,
                        saldo_key="a",
                        saldogruppe=Saldogruppe.A.value,
                        account_number="1280",
                        kind=anlegg_saldo.DEPRECIATION,
                        amount=Decimal("30000.00"),
                    ),
                    FixedAssetDepreciation(
                        company_id=co.id,
                        year=2026,
                        transaction_pk=tx26.id,
                        saldo_key="d",
                        saldogruppe=Saldogruppe.D.value,
                        account_number="1200",
                        kind=anlegg_saldo.DEPRECIATION,
                        amount=Decimal("32000.00"),
                    ),
                    FixedAssetDepreciation(
                        company_id=co.id,
                        year=2026,
                        transaction_pk=tx26.id,
                        saldo_key="a",
                        saldogruppe=Saldogruppe.A.value,
                        account_number="1280",
                        kind=anlegg_saldo.DEPRECIATION,
                        amount=Decimal("21000.00"),
                    ),
                    # Monthly accounting depreciation events (25k/yr per linear asset).
                    FixedAssetAccountingEvent(
                        company_id=co.id,
                        asset_id=linear_d.id,
                        event_type=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                        event_date=date(2025, 12, 31),
                        period_year=2025,
                        period_month=12,
                        amount=Decimal("25000.00"),
                        expense_account_number="6010",
                        asset_account_number="1200",
                        transaction_pk=tx25.id,
                    ),
                    FixedAssetAccountingEvent(
                        company_id=co.id,
                        asset_id=linear_a.id,
                        event_type=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                        event_date=date(2025, 12, 31),
                        period_year=2025,
                        period_month=12,
                        amount=Decimal("25000.00"),
                        expense_account_number="6010",
                        asset_account_number="1280",
                        transaction_pk=tx25.id,
                    ),
                    FixedAssetAccountingEvent(
                        company_id=co.id,
                        asset_id=linear_d.id,
                        event_type=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                        event_date=date(2026, 12, 31),
                        period_year=2026,
                        period_month=12,
                        amount=Decimal("25000.00"),
                        expense_account_number="6010",
                        asset_account_number="1200",
                        transaction_pk=tx26.id,
                    ),
                    FixedAssetAccountingEvent(
                        company_id=co.id,
                        asset_id=linear_a.id,
                        event_type=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                        event_date=date(2026, 12, 31),
                        period_year=2026,
                        period_month=12,
                        amount=Decimal("25000.00"),
                        expense_account_number="6010",
                        asset_account_number="1280",
                        transaction_pk=tx26.id,
                    ),
                ]
            )
            await db.commit()

            # Year 1 (2025): total cost 300k; GL dep = 20k (saldo D) + 25k + 25k = 70k;
            # carrying value = 230k (NOT 180k from double-counting 20k+30k tax dep).
            s25 = await _load_fixed_asset_summary(db, co, 2025)
            assert s25.tangible_opening_cost == 0
            assert s25.tangible_additions == 300000
            assert s25.tangible_closing_cost == 300000
            assert s25.tangible_year_depreciation == 70000
            assert s25.tangible_accumulated_depreciation == 70000
            assert s25.tangible_carrying_value == 230000

            # Year 2 (2026): opening cost reconstructs to 300k; GL dep = 16k + 25k + 25k = 66k;
            # accumulated GL dep = 70k + 66k = 136k; carrying value = 164k.
            s26 = await _load_fixed_asset_summary(db, co, 2026)
            assert s26.tangible_opening_cost == 300000
            assert s26.tangible_additions == 0
            assert s26.tangible_closing_cost == 300000
            assert s26.tangible_year_depreciation == 66000
            assert s26.tangible_accumulated_depreciation == 136000
            assert s26.tangible_carrying_value == 164000
    finally:
        await engine.dispose()


def test_nsp_prior_import_rejects_current_and_future_year() -> None:
    """Næringsspesifikasjon has only one year; doc_year >= for_year must be refused."""

    def _nsp_for(doc_year: int) -> bytes:
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f"<naeringsspesifikasjon>"
            f"<inntektsaar>{doc_year}</inntektsaar>"
            f"<resultatregnskap><driftsinntekt><salgsinntekt><inntekt>"
            f"<type><resultatregnskapsforekomst>3000</resultatregnskapsforekomst></type>"
            f"<beloep><beloep><beloep>100000</beloep></beloep></beloep>"
            f"</inntekt></salgsinntekt></driftsinntekt></resultatregnskap>"
            f"</naeringsspesifikasjon>"
        ).encode()

    for bad_year in (2025, 2026):
        with pytest.raises(InvalidAarsregnskapDataError, match=str(bad_year)):
            prior_import.parse_prior_year_uploads([("nsp.xml", _nsp_for(bad_year))], for_year=2025)

    # Prior year (2024) succeeds cleanly.
    parsed = prior_import.parse_prior_year_uploads([("nsp.xml", _nsp_for(2024))], for_year=2025)
    assert parsed.source == "naeringsspesifikasjon_xml"
    assert parsed.source_year == 2024
    assert parsed.prior_year_overrides["salgsinntekt"] == 100000


def test_uttak_invalid_unit_value_does_not_emit_spurious_avvik_fra_norm(
    client: TestClient,
) -> None:
    """Invalid unit_value on a norm product emits only ugyldig_verdi, not avvik_fra_norm."""
    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Norm Gaard ENK",
            "first_financial_year": 2025,
            "organisation_form": "ENK",
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True}
        ).status_code
        == 200
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/uttak/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "product": "ved",
                    "quantity": "2",
                    "unit_value": "-50",
                    "description": "Sekundaved",
                }
            ],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["postable"] is False
    codes = {f["code"] for f in body["findings"]}
    assert "ugyldig_verdi" in codes
    assert "avvik_fra_norm" not in codes

    # Valid deviation still emits avvik_fra_norm cleanly.
    ok_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/uttak/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "product": "ved",
                    "quantity": "2",
                    "unit_value": "500",
                    "description": "Sekundaved",
                }
            ],
        },
    )
    assert ok_res.status_code == 200, ok_res.text
    ok_body = ok_res.json()
    assert ok_body["postable"] is True
    assert "avvik_fra_norm" in {f["code"] for f in ok_body["findings"]}


@pytest.mark.asyncio
async def test_sign_and_submit_clears_current_task_when_fetched_instance_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When get_instance confirms process_ended=True, current_task must be None, not stale."""
    client = AarsregnskapClient("https://brg.apps.tt02.altinn.no/brg/aarsregnskap-vanlig-202406")
    ref = InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555555")

    async def _fake_process_next(
        _ref: InstanceRef, *, token: str, action: str | None = None
    ) -> Instance:
        assert token == "tok"
        assert action == "sign"
        return Instance(ref=ref, current_task="Signering", process_ended=False, data=(), raw={})

    async def _fake_get_instance(_ref: InstanceRef, *, token: str) -> Instance:
        assert token == "tok"
        return Instance(ref=ref, current_task=None, process_ended=True, data=(), raw={})

    monkeypatch.setattr(client._apps, "process_next", _fake_process_next)
    monkeypatch.setattr(client._apps, "get_instance", _fake_get_instance)

    res = await client.sign_and_submit(ref, id_porten_altinn_token="tok")
    assert res.process_ended is True
    assert res.current_task is None


def test_generalforsamling_pdf_shareholder_percent_uses_half_up_rounding() -> None:
    """Shareholder ownership % in generalforsamling PDF must match Note 3 (ROUND_HALF_UP)."""
    company = Company(id=1, name="Avrunding GF AS", orgnr="999888777", organisation_form="AS")
    computed = compute_aarsregnskap(
        company=company,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        year_closed=True,
        current_movements=[
            LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-100000.00")),
            LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("100000.00")),
        ],
        current_cumulative=[
            LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("130000.00")),
            LedgerAccountBalance(
                "2000", "Aksjekapital", AccountType.EGENKAPITAL, Decimal("-30000.00")
            ),
            LedgerAccountBalance(
                "2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-100000.00")
            ),
        ],
        prior_movements=None,
        prior_cumulative=None,
        draft=DraftInput(
            approval_date=date(2026, 4, 1),
            confirming_representative="Kari Nordmann",
        ),
        shareholders=[
            ShareholderSummary(name="Kari Nordmann", shares=1, ownership_percent=Decimal("33.325"))
        ],
        share_count=3,
        par_value=Decimal("10000.00"),
        today=date(2026, 4, 15),
    )
    assert "33,33 %" in computed.notes.aksjekapital_tekst
    gf_pdf = aarsregnskap_pdf.render_generalforsamling_pdf(company, computed)
    assert b"33,33 %" in gf_pdf
    assert b"33,32 %" not in gf_pdf


def test_direct_sign_survives_pre_sign_archive_rollback_without_missing_greenlet(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Best-effort archive rollback before signing expires ORM user; signing must still succeed."""
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
        },
    )
    _stub_brreg_altinn(monkeypatch)

    async def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("transient archive DB failure")

    monkeypatch.setattr(aarsregnskap_service, "archive_document", _boom)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "signer_direkte": True,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "signert"
    assert body["signed_at"] is not None
    assert body["signed_by_name"] is not None
