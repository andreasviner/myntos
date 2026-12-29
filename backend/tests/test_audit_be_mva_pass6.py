"""Pass 6 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- PostgreSQL ``INT4`` bounds guards (``1 <= id <= 2_147_483_647``) on all MVA
  primary-key lookups (``service.get_filing``, ``mva_helpers.lock_company_and_mva_filing``,
  ``elsewhere._settlement_voucher``, ``adjustments.reverse_*``,
  ``tilbakegaaende.reverse_retroactive_claim``, ``etterfakturering.execute_etterfaktura``)
  so out-of-range IDs fail fast with 404 before querying ``INTEGER`` columns
- ``registration._list_etterfakturering_state``: pure export invoices (``3120``)
  still count toward the 50 000 kr threshold (mval § 2-1) while never being
  offered as dead-end etterfakturering candidates, and mixed domestic/export
  invoices estimate 25 % VAT strictly on domestic lines (matching
  ``etterfakturering.preview_etterfaktura``)
- ``altinn_import.sync_mva_from_altinn``: refuses/ignores a ``FiledMvaReturn``
  whose ``year``, ``termin``, or ``orgnr`` mismatches the queried term
- ``frister`` (``service.for_companies`` & ``mva_deadlines``): never emits
  ``omvendtAvgiftsplikt`` MVA deadlines for private individuals without an orgnr
- ``mva_filing.submit_filing``: re-checks ``locked.status == VALIDERT`` under
  ``FOR UPDATE`` before recovering a stale pending Altinn instance marker
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import mva_filing, mva_helpers
from myntos.core.config import Settings
from myntos.domain.altinn import dialoger
from myntos.domain.faktura.errors import InvoiceNotFoundError
from myntos.domain.frister import mva_deadlines
from myntos.domain.frister import service as frister_service
from myntos.domain.frister.rules import Kind
from myntos.domain.ledger.errors import VoucherNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.mva import (
    adjustments,
    altinn_import,
    elsewhere,
    etterfakturering,
    naering,
    service,
    tilbakegaaende,
)
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import (
    AdjustmentNotFoundError,
    FilingNotFoundError,
    FilingNotSubmittableError,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.integrations.skatteetaten import mva_lookup
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _add_filing,
    _make_company,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

_HUGE_ID = 2_147_483_648
_BAD_IDS = (0, -5, _HUGE_ID, 99_999_999_999)


# --- 1. PostgreSQL INT4 primary-key bounds guards (404 before SQL) ---------------


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_id", _BAD_IDS)
async def test_mva_domain_pk_lookups_reject_out_of_int32_range_before_sql(
    db: AsyncSession,
    tmp_path: Path,
    bad_id: int,
) -> None:
    """Every MVA PK lookup rejects IDs outside PostgreSQL INT4 cleanly with 404 errors."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2026, 1, 1),
        first_year=2026,
    )
    storage = LocalDocumentStorage(tmp_path)

    with pytest.raises(FilingNotFoundError):
        await service.get_filing(db, company, bad_id)

    with pytest.raises(FilingNotFoundError):
        await mva_helpers.lock_company_and_mva_filing(db, company, bad_id)

    with pytest.raises(VoucherNotFoundError):
        await elsewhere._settlement_voucher(db, company, bad_id)

    with pytest.raises(AdjustmentNotFoundError):
        await adjustments.reverse_adjustment(
            db, company=company, voucher_pk=bad_id, created_by_user_id=None
        )

    with pytest.raises(AdjustmentNotFoundError):
        await adjustments.reverse_code6_reclassification(
            db, company=company, voucher_pk=bad_id, created_by_user_id=None
        )

    with pytest.raises(AdjustmentNotFoundError):
        await adjustments.reverse_term_transfer(
            db, company=company, voucher_pk=bad_id, created_by_user_id=None
        )

    with pytest.raises(AdjustmentNotFoundError):
        await tilbakegaaende.reverse_retroactive_claim(
            db, company=company, voucher_pk=bad_id, created_by_user_id=None
        )

    with pytest.raises(InvoiceNotFoundError):
        await etterfakturering.execute_etterfaktura(
            db,
            storage,
            company=company,
            document_pk=bad_id,
            today=date(2026, 5, 10),
        )


def test_mva_api_endpoints_return_404_for_int32_overflow_ids(client: TestClient) -> None:
    """HTTP MVA routes return 404 (never 500) for IDs exceeding PostgreSQL INT4."""
    session = register(client, "audit-mva-p6-int32@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Int32 Grense AS",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "first_financial_year": 2025,
            "vat_registered": True,
            "vat_registered_from": "2025-01-01",
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    assert client.get(f"/api/v1/companies/{cid}/mva/innsendinger/{_HUGE_ID}").status_code == 404
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/spesifikasjoner/{_HUGE_ID}/reversering",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/terminflytting/{_HUGE_ID}/reversering",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/omsetning-kode6/{_HUGE_ID}/reversering",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/registrering/tilbakegaaende/{_HUGE_ID}/reversering",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
            json={"document_id": _HUGE_ID, "tax_code": "3"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/termin/annet-program",
            json={
                "aar": 2025,
                "termin": 1,
                "filed_on": "2025-04-01",
                "voucher_id": _HUGE_ID,
            },
        ).status_code
        == 404
    )


# --- 2. Export (3120) invoices in threshold vs etterfakturering candidates -------


def test_export_3120_counts_toward_threshold_but_not_etterfakturering_vat(
    client: TestClient,
) -> None:
    """Pure 3120 exports skip etterfakturering; mixed invoices estimate VAT on domestic only."""
    today = date(2026, 6, 15)
    session = register(client, "audit-mva-p6-export@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000020",
            "name": "Eksport Handel AS",
            "address_line": "Brygga 4",
            "postal_code": "5003",
            "city": "Bergen",
            "first_financial_year": 2026,
            "vat_registered": False,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"name": "Driftskonto", "account": "12345678903", "is_primary": True},
    )
    assert bank.status_code == 201, bank.text

    def _issue_invoice(lines: list[dict[str, Any]], *, buyer_country: str = "NO") -> int:
        draft = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json={
                "buyer_name": "Kunde AB" if buyer_country != "NO" else "Norsk Kunde AS",
                "buyer_orgnr": None if buyer_country != "NO" else "910000039",
                "buyer_address_line": "Storgata 5",
                "buyer_postal_code": "11122" if buyer_country != "NO" else "0150",
                "buyer_city": "Stockholm" if buyer_country != "NO" else "Oslo",
                "buyer_country": buyer_country,
                "buyer_is_business": True,
                "issue_date": today.isoformat(),
                "delivery_date": today.isoformat(),
                "delivery_place": "Bergen",
                "due_date": (today + timedelta(days=14)).isoformat(),
                "lines": lines,
            },
        )
        assert draft.status_code == 201, draft.text
        doc_id = draft.json()["id"]
        issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
        assert issued.status_code == 201, issued.text
        return int(doc_id)

    # 1) Pure export invoice on 3120 (60 000 kr): crosses 50 000 kr threshold under mval § 2-1.
    pure_export_id = _issue_invoice(
        [
            {
                "description": "Eksport av programvare",
                "quantity": "1",
                "unit_price": "60000.00",
                "tax_code": "0",
                "income_account_number": "3120",
            }
        ],
        buyer_country="SE",
    )

    ov_before = client.get(
        f"/api/v1/companies/{cid}/mva/registrering", params={"dato": today.isoformat()}
    )
    assert ov_before.status_code == 200, ov_before.text
    before_json = ov_before.json()
    assert Decimal(before_json["rolling_12m_turnover"]) == Decimal("60000.00")
    assert before_json["status"] == "passert"
    # Pure 3120 export carries 0 % VAT (code 52) and must NOT appear as an etterfakturering task.
    assert [c["document_id"] for c in before_json["etterfakturering_candidates"]] == []

    # 2) Mixed domestic (35 000 kr) + export 3120 (25 000 kr) invoice.
    mixed_id = _issue_invoice(
        [
            {
                "description": "Norsk rådgivning",
                "quantity": "1",
                "unit_price": "35000.00",
                "tax_code": "0",
                "income_account_number": "3100",
            },
            {
                "description": "Eksporttjeneste",
                "quantity": "1",
                "unit_price": "25000.00",
                "tax_code": "0",
                "income_account_number": "3120",
            },
        ]
    )

    # Activate VAT registration and check candidate list + preview parity.
    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": today.isoformat()},
    )
    assert act.status_code == 200, act.text
    reg_ov = client.get(
        f"/api/v1/companies/{cid}/mva/registrering", params={"dato": today.isoformat()}
    )
    assert reg_ov.status_code == 200, reg_ov.text
    cands = {c["document_id"]: c for c in reg_ov.json()["etterfakturering_candidates"]}
    assert pure_export_id not in cands
    assert mixed_id in cands
    assert Decimal(cands[mixed_id]["estimated_vat_25"]) == Decimal("8750.00")

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer/forhandsvis",
        json={"document_id": mixed_id, "tax_code": "3", "issue_date": today.isoformat()},
    )
    assert prev.status_code == 200, prev.text
    prev_json = prev.json()
    assert prev_json["can_proceed"] is True
    assert Decimal(prev_json["new_vat_total"]) == Decimal("8750.00")
    assert Decimal(cands[mixed_id]["estimated_vat_25"]) == Decimal(prev_json["new_vat_total"])


# --- 3. Altinn sync ignores mismatched year/termin/orgnr FiledMvaReturn ----------


@pytest.mark.asyncio
async def test_sync_mva_from_altinn_ignores_mismatched_year_termin_or_orgnr_return(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A FiledMvaReturn for a different year, termin, or orgnr must not be attached to idx."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _cfg: False)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _cfg: True)
    monkeypatch.setattr(dialoger, "is_dialogporten_available", lambda _cfg: False)

    async def _fake_fetch_melding(
        _token: str,
        *,
        orgnr: str,
        year: int,
        termin: int,
        period_type: str,
        category: str = "alminnelig",
        settings: Settings | None = None,
    ) -> mva_lookup.FiledMvaReturn | None:
        if termin == 1:
            # Wrong termin (returns termin=2 when asked for termin=1)
            return mva_lookup.FiledMvaReturn(
                orgnr=orgnr,
                year=year,
                termin=2,
                period_type=period_type,
                period_label="2. termin 2025 (mars-april)",
                category=category,
                fastsatt_merverdiavgift=Decimal("5000.00"),
                filed_on=date(2025, 6, 1),
                reference="ref-wrong-termin",
                lines=(),
            )
        if termin == 2:
            # Wrong year (2024 instead of 2025)
            return mva_lookup.FiledMvaReturn(
                orgnr=orgnr,
                year=2024,
                termin=2,
                period_type=period_type,
                period_label="2. termin 2024 (mars-april)",
                category=category,
                fastsatt_merverdiavgift=Decimal("7000.00"),
                filed_on=date(2024, 6, 1),
                reference="ref-wrong-year",
                lines=(),
            )
        if termin == 3:
            # Wrong orgnr
            return mva_lookup.FiledMvaReturn(
                orgnr="999999999",
                year=year,
                termin=3,
                period_type=period_type,
                period_label="3. termin 2025 (mai-juni)",
                category=category,
                fastsatt_merverdiavgift=Decimal("9000.00"),
                filed_on=date(2025, 8, 15),
                reference="ref-wrong-orgnr",
                lines=(),
            )
        return None

    monkeypatch.setattr(mva_lookup, "fetch_filed_mva_melding", _fake_fetch_melding)

    async def _fake_token(_db: AsyncSession, _comp: Company, _scope: str) -> str:
        return "fake-token"

    result = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2025,
        dry_run=True,
        today=date(2025, 9, 15),
        settings=Settings(database_url="sqlite+aiosqlite:///:memory:"),
        token_fetcher=_fake_token,
    )
    by_term = {row.termin: row for row in result.terms}
    for bad_term in (1, 2, 3):
        assert by_term[bad_term].altinn_status is None
        assert by_term[bad_term].altinn_amount is None
        assert by_term[bad_term].action == "ikke_levert"
    assert result.ready_to_mark_count == 0


# --- 4. Frister never emits MVA deadlines for private individuals without orgnr --


@pytest.mark.asyncio
async def test_frister_never_emits_omvendt_mva_deadlines_without_orgnr(
    db: AsyncSession,
) -> None:
    """A private individual (orgnr=None) must never get omvendtAvgiftsplikt MVA deadlines."""
    company, _ = await _make_company(
        db,
        vat_registered=False,
        vat_registered_from=None,
        first_year=2026,
    )
    company.orgnr = None
    company.vat_category = Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
    company.vat_period_type = PeriodType.TRE_MAANEDER.value
    await db.flush()

    today = date(2026, 4, 15)
    result = (await frister_service.for_companies(db, [company], today))[company.id]
    assert [f for f in result.frister if f.kind is Kind.MVA_MELDING] == []
    assert result.unmarked_zero_mva_terms == ()

    # Direct defense-in-depth check on mva_deadlines helper too.
    setup = await naering.load(db, company)
    direct_rows, direct_zero = mva_deadlines._mva_and_zero_terms_from_loaded(
        company,
        today,
        date(2026, 1, 1),
        None,
        setup,
        [],
        [],
        [2025, 2026, 2027],
    )
    assert direct_rows == []
    assert direct_zero == []


# --- 5. submit_filing re-checks VALIDERT status under lock on stale recovery -----


@pytest.mark.asyncio
async def test_submit_filing_stale_recovery_respects_concurrent_status_transition(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a stale-marker filing moved to SENDT before the lock, submit_filing must not clobber."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    filing = await _add_filing(
        db,
        company,
        year=2025,
        period_index=1,
        status=FilingStatus.VALIDERT,
        fastsatt=Decimal("1000.00"),
    )
    filing.altinn_instance_id = "pending:1000"
    await db.commit()

    real_lock = mva_helpers.lock_company_and_mva_filing

    async def _lock_after_concurrent_send(
        session: AsyncSession, comp: Company, fid: int
    ) -> MvaFiling:
        locked = await real_lock(session, comp, fid)
        # Simulate another worker completing submission just before our lock ran.
        locked.status = FilingStatus.SENDT.value
        return locked

    monkeypatch.setattr(mva_filing, "lock_company_and_mva_filing", _lock_after_concurrent_send)

    from myntos.api.deps import CompanyContext
    from myntos.api.v1.mva_schemas import SubmissionPayload
    from myntos.domain.identity.models import CompanyMembership, OrganizationRole

    membership = CompanyMembership(
        company_id=company.id,
        user_id=user.id,
        role=OrganizationRole.OWNER,
    )
    ctx = CompanyContext(company=company, membership=membership)
    payload = SubmissionPayload(fastsatt_merverdiavgift=Decimal("1000.00"), bekreftet=True)

    with pytest.raises(FilingNotSubmittableError):
        await mva_filing.submit_filing(
            filing.id,
            payload,
            ctx,
            user,
            db,
            LocalDocumentStorage(tmp_path),
        )

    reloaded = await db.scalar(
        select(MvaFiling).where(MvaFiling.id == filing.id).execution_options(populate_existing=True)
    )
    assert reloaded is not None
    assert reloaded.status == FilingStatus.SENDT.value
    assert reloaded.error is None
    assert company.orgnr == ORGNR
