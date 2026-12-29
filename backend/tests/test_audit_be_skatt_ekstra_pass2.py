"""Pass 2 audit regression tests for ``be-skatt-ekstra``."""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.skatt_ekstra import _auth_guards
from myntos.api.v1.skatt_ekstra.schemas import (
    AssetScopeTagRequest,
    CreateCustomsDeclarationRequest,
    CreateLineQuantityRequest,
    FishingSettlementRequest,
    ProportionalVatRequest,
    ReverseCustomsDeclarationRequest,
    UpsertLiquidationRequest,
)
from myntos.core.clock import utc_now
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.identity.access import Permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentKeyStoppedError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationRole,
    UserSession,
)
from myntos.domain.ledger.dimensions import DimensionNotFoundError
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import Company
from myntos.domain.skatt_ekstra import avvikling, fiskeri, mva_ekstra
from myntos.domain.skatt_ekstra._common import MAX_PG_INT32
from myntos.domain.skatt_ekstra.errors import (
    CustomsDeclarationNotFoundError,
    FixedAssetScopeNotFoundError,
    InvalidCustomsDeclarationError,
    InvalidFishingSettlementError,
    InvalidFixedAssetScopeError,
    InvalidLineQuantityError,
    InvalidLiquidationDataError,
    InvalidMigrationDataError,
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.migrering import bilag_zip
from myntos.domain.skatt_ekstra.regneark_import import expenses, sales_invoices
from myntos.domain.skatt_ekstra.toll import altinn as toll_altinn
from myntos.domain.skatt_ekstra.toll import booking as toll_booking
from myntos.domain.skatt_ekstra.toll import crud as toll_crud
from myntos.domain.skatt_ekstra.toll import csv_zip as toll_csv_zip
from myntos.domain.skatt_ekstra.toll import imports as toll_imports
from myntos.domain.skatt_ekstra.toll.types import AltinnCustomsStatus
from myntos.integrations import norgesbank
from myntos.integrations.altinn import correspondence
from myntos.integrations.altinn import tokens as altinn_tokens
from myntos.saft.models import ImportedDocument
from myntos.storage.local import LocalDocumentStorage
from tests.test_sec_domain_mva_skatt_wave14 import (
    CUST_ORGNR,
    ORGNR,
    SAMPLE_PDF,
    _make_company,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

OVER_INT32 = MAX_PG_INT32 + 1


@pytest.mark.asyncio
async def test_post_io_auth_guard_rejects_closed_company_revoked_session_key_role_orgnr(
    db: AsyncSession,
) -> None:
    """verify_company_after_io rejects closed company, revoked session/key, role drop, orgnr."""
    company, user = await _make_company(db, vat_registered=True)
    membership = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company.id,
            CompanyMembership.user_id == user.id,
        )
    )
    assert membership is not None

    session = UserSession(
        user_id=user.id,
        token_hash="a" * 64,
        expires_at=utc_now() + timedelta(hours=1),
    )
    db.add(session)
    await db.flush()

    # Baseline succeeds.
    fresh = await _auth_guards.verify_company_after_io(
        db,
        company_id=company.id,
        membership_id=membership.id,
        user_id=user.id,
        session_id=session.id,
        agent_key_id=None,
        permission=Permission.LEDGER_WRITE,
        lock=True,
        expected_orgnr=ORGNR,
    )
    assert fresh.id == company.id

    # Orgnr changed mid-I/O -> CompanyOrgnrLockedError.
    with pytest.raises(CompanyOrgnrLockedError, match="organisasjonsnummeret ble endret"):
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=session.id,
            agent_key_id=None,
            expected_orgnr=CUST_ORGNR,
        )

    # Revoked human session -> 401.
    session.revoked_at = utc_now()
    await db.flush()
    with pytest.raises(HTTPException) as exc_info:
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=session.id,
            agent_key_id=None,
        )
    assert exc_info.value.status_code == 401
    session.revoked_at = None

    # Demoted role -> PermissionDeniedError.
    membership.role = OrganizationRole.VIEWER
    await db.flush()
    with pytest.raises(PermissionDeniedError):
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=session.id,
            agent_key_id=None,
            permission=Permission.LEDGER_WRITE,
        )
    membership.role = OrganizationRole.OWNER

    # Revoked agent key -> AgentKeyStoppedError.
    company.agent_access_enabled = True
    now = utc_now()
    key = AgentKey(
        company_id=company.id,
        user_id=user.id,
        name="Test agent",
        connection_key_hash="b" * 64,
        connection_key_expires_at=now + timedelta(hours=1),
        created_at=now,
        expires_at=now + timedelta(days=30),
        scopes=AgentKeyScope.WRITE.value,
        revoked_at=now,
    )
    db.add(key)
    await db.flush()
    with pytest.raises(AgentKeyStoppedError):
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=None,
            agent_key_id=key.id,
        )

    # Closed company -> CompanyNotFoundError.
    company.closed_at = utc_now()
    await db.flush()
    with pytest.raises(CompanyNotFoundError):
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=session.id,
            agent_key_id=None,
        )
    company.closed_at = None

    # Deactivated user -> AccountDisabledError.
    user.is_active = False
    await db.flush()
    with pytest.raises(AccountDisabledError):
        await _auth_guards.verify_company_after_io(
            db,
            company_id=company.id,
            membership_id=membership.id,
            user_id=user.id,
            session_id=session.id,
            agent_key_id=None,
        )


@pytest.mark.asyncio
async def test_bilag_zip_closed_company_mid_r2_upload_cleans_up_blobs_and_sanitizes_meta(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bilag_zip aborts and deletes uploaded blobs if company closes mid-I/O; guards NUL meta."""
    storage = LocalDocumentStorage(tmp_path / "zip-close")
    company, user = await _make_company(db, vat_registered=True)
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("kvittering.pdf", SAMPLE_PDF)
    raw_zip = zip_buf.getvalue()

    # NUL byte in software param is rejected cleanly.
    with pytest.raises(InvalidMigrationDataError, match="ugyldige tegn"):
        await bilag_zip.import_bilag_zip(
            db,
            storage,
            company=company,
            raw_zip=raw_zip,
            software="fiken\x00bad",
            uploaded_by_user_id=user.id,
        )

    # NUL/C0 in export_name is sanitized before storage.
    ok_res = await bilag_zip.import_bilag_zip(
        db,
        storage,
        company=company,
        raw_zip=raw_zip,
        export_name="eksport\x00\x07.zip",
        dry_run=True,
        uploaded_by_user_id=user.id,
    )
    assert "\x00" not in ok_res.export_name
    assert "\x07" not in ok_res.export_name

    # Close company during R2 upload -> Phase 3 raises CompanyNotFoundError & removes R2 blob.
    deleted_keys: list[str] = []
    orig_save = storage.save
    orig_delete = storage.delete

    async def _save_and_close_company(*args: Any, **kwargs: Any) -> str:
        key = await orig_save(*args, **kwargs)
        company.closed_at = utc_now()
        await db.flush()
        return key

    async def _track_delete(key: str) -> None:
        deleted_keys.append(key)
        await orig_delete(key)

    monkeypatch.setattr(storage, "save", _save_and_close_company)
    monkeypatch.setattr(storage, "delete", _track_delete)

    with pytest.raises(CompanyNotFoundError):
        await bilag_zip.import_bilag_zip(
            db,
            storage,
            company=company,
            raw_zip=raw_zip,
            uploaded_by_user_id=user.id,
        )
    assert len(deleted_keys) == 1
    stored_docs = list(
        await db.scalars(select(ImportedDocument).where(ImportedDocument.company_id == company.id))
    )
    assert stored_docs == []


@pytest.mark.asyncio
async def test_toll_imports_and_altinn_reject_mid_io_orgnr_change_and_closed_company(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Toll file import and Altinn pull fail closed if company closes or orgnr changes mid-I/O."""
    company, user = await _make_company(db, vat_registered=True)
    xml_data = (
        f"<Deklarasjonsoversikt><Deklarasjon>"
        f"<Organisasjonsnr>{ORGNR}</Organisasjonsnr>"
        f"<EkspTypeNr>4</EkspTypeNr><EkspDato>2026-02-10</EkspDato>"
        f"<EkspNr>100</EkspNr><Lopenr>1</Lopenr>"
        f"<StatistiskVerdi>10000.00</StatistiskVerdi><Avgift>500.00</Avgift>"
        f"</Deklarasjon></Deklarasjonsoversikt>"
    ).encode()

    async def _orgnr_changed_verify(session: AsyncSession, lock: bool) -> Company:
        company.orgnr = CUST_ORGNR
        await session.flush()
        return company

    with pytest.raises(CompanyOrgnrLockedError, match="organisasjonsnummeret ble endret"):
        await toll_imports.import_declarations(
            db,
            company=company,
            raw_bytes=xml_data,
            created_by_user_id=user.id,
            post_io_verify=_orgnr_changed_verify,
        )

    company.orgnr = ORGNR
    await db.flush()

    # Altinn pull: close company during HTTP I/O -> CompanyNotFoundError in Phase 2.
    monkeypatch.setattr(
        toll_altinn,
        "get_altinn_toll_status",
        lambda *_a, **_kw: _async_val(
            AltinnCustomsStatus(
                available=True,
                status="klar",
                status_message="Klar",
                resource_id=correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
                altinn_inbox_url="https://af.tt02.altinn.no/inbox",
            )
        ),
    )

    class _FakeSysUser:
        external_ref = "ext-ref-1"

    monkeypatch.setattr(
        systemuser_service,
        "approved_for_resource",
        lambda *_a, **_kw: _async_val(_FakeSysUser()),
    )

    class _FakeTokenClient:
        async def get_token(self, **_kw: Any) -> str:
            return "fake-altinn-token"

    monkeypatch.setattr(altinn_tokens, "machine_tokens", _FakeTokenClient)

    async def _list_and_close(*_a: Any, **_kw: Any) -> list[str]:
        company.closed_at = utc_now()
        await db.flush()
        return []

    monkeypatch.setattr(correspondence, "list_correspondences", _list_and_close)
    with pytest.raises(CompanyNotFoundError):
        await toll_altinn.pull_declarations_from_altinn(
            db,
            company=company,
            year=2026,
            dry_run=False,
            created_by_user_id=user.id,
        )


@pytest.mark.asyncio
async def test_regneark_imports_abort_when_company_closes_mid_fx_or_logo_io(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closed company mid-FX/logo fetch aborts expenses and sales_invoices (never swallowed)."""
    # 1) Expenses import with unpaid EUR bill -> closes company during FX lookup.
    company1, user1 = await _make_company(db, vat_registered=True)
    exp_csv = (
        b"dato;leverandor;beskrivelse;belop;valuta;status\n"
        b"2026-02-01;Euro Vendor;Server;100,00;EUR;ubetalt\n"
    )

    class _QuotedRate:
        kroner_per_unit = Decimal("11.50")
        quoted_on = date(2026, 2, 1)

    async def _fx_and_close_exp(*_a: Any, **_kw: Any) -> _QuotedRate:
        company1.closed_at = utc_now()
        await db.flush()
        return _QuotedRate()

    from myntos.domain.skatt_ekstra.regneark_import import _expense_prefetch

    monkeypatch.setattr(_expense_prefetch, "lookup_exchange_rate", _fx_and_close_exp)
    with pytest.raises(CompanyNotFoundError):
        await expenses.import_expenses_spreadsheet(
            db,
            company=company1,
            raw_bytes=exp_csv,
            dry_run=False,
            created_by_user_id=user1.id,
        )

    # 2) Sales invoice import mode="utstedt" -> closes company during FX lookup.
    company2, user2 = await _make_company(db, vat_registered=True)
    storage = LocalDocumentStorage(tmp_path / "sales-close")
    sales_csv = (
        b"fakturanr;kunde;fakturadato;beskrivelse;antall;enhetspris;valuta;mva\n"
        b"F-1;EU Kunde;2026-02-01;Tjeneste;1;100;EUR;52\n"
    )

    async def _fx_and_close_sales(*_a: Any, **_kw: Any) -> norgesbank.Rate:
        company2.closed_at = utc_now()
        await db.flush()
        return norgesbank.Rate(
            currency_code="EUR",
            kroner_per_unit=Decimal("11.50"),
            quoted_on=date(2026, 2, 1),
        )

    monkeypatch.setattr(norgesbank, "rate_for", _fx_and_close_sales)
    with pytest.raises(CompanyNotFoundError):
        await sales_invoices.import_sales_invoices_spreadsheet(
            db,
            storage,
            company=company2,
            raw_bytes=sales_csv,
            mode="utstedt",
            dry_run=False,
            created_by_user_id=user2.id,
        )


@pytest.mark.asyncio
async def test_int32_id_bounds_reject_overflow_cleanly(db: AsyncSession) -> None:
    """Out-of-int32 IDs return clean 404 / empty list instead of PostgreSQL DataError."""
    company, _ = await _make_company(db, vat_registered=True)

    with pytest.raises(FixedAssetScopeNotFoundError):
        await mva_ekstra.get_asset_scope_tag(db, company=company, asset_id=OVER_INT32)
    with pytest.raises(FixedAssetScopeNotFoundError):
        await mva_ekstra.upsert_asset_scope_tag(
            db, company=company, asset_id=0, kommune_number="0301"
        )
    with pytest.raises(CustomsDeclarationNotFoundError):
        await toll_crud.get_declaration(db, company=company, declaration_id=OVER_INT32)
    with pytest.raises(VoucherNotFoundError):
        await fiskeri.record_line_quantity(
            db,
            company=company,
            transaction_pk=OVER_INT32,
            quantity=Decimal("10"),
            unit="kg",
            item_label="Torsk",
        )
    with pytest.raises(DimensionNotFoundError):
        await fiskeri._require_dimension_value(db, company, OVER_INT32)
    assert await fiskeri.list_line_quantities(db, company=company, transaction_pk=OVER_INT32) == []
    assert (
        await fiskeri.list_line_quantities(db, company=company, dimension_value_id=OVER_INT32) == []
    )


@pytest.mark.asyncio
async def test_decimal_overflow_and_huge_exponent_guards(db: AsyncSession) -> None:
    """Huge exponents in proportional VAT and summed toll amounts fail cleanly with 422."""
    company, user = await _make_company(db, vat_registered=True)

    # 1) Huge-exponent vat_rate_percent / zero-with-huge-exponent must never raise decimal.Overflow
    for bad_rate in (Decimal("1e1000000"), Decimal("0e1000000"), Decimal("25e-1000000")):
        with pytest.raises(InvalidProportionalVatError):
            mva_ekstra.compute_proportional_split(
                gross_amount=Decimal("1000.00"),
                vat_rate_percent=bad_rate,
                deductible_percent=Decimal("50"),
            )
    with pytest.raises(InvalidProportionalVatError):
        mva_ekstra.compute_proportional_split(
            gross_amount=Decimal("1000.00"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("0e1000000"),
        )

    # 2) Toll create_declaration & set_vat_basis guard summed costs.total > 10^16
    with pytest.raises(InvalidCustomsDeclarationError):
        await toll_crud.create_declaration(
            db,
            company=company,
            declaration_number="BIG-COSTS-1",
            declaration_date=date(2026, 2, 1),
            supplier_name="Global Co",
            customs_value_nok=Decimal("100.00"),
            import_charges_nok=Decimal("6000000000000000.00"),
            freight_nok=Decimal("6000000000000000.00"),
            vat_basis_nok=Decimal("100.00"),
            mva_code="81",
            created_by_user_id=user.id,
        )

    decl = await toll_crud.create_declaration(
        db,
        company=company,
        declaration_number="BIG-COSTS-2",
        declaration_date=date(2026, 2, 1),
        supplier_name="Global Co",
        customs_value_nok=Decimal("100.00"),
        import_charges_nok=Decimal("0.00"),
        freight_nok=Decimal("9000000000000000.00"),
        vat_basis_nok=Decimal("100.00"),
        mva_code="81",
        created_by_user_id=user.id,
    )
    with pytest.raises(InvalidCustomsDeclarationError):
        await toll_crud.set_vat_basis(
            db,
            company=company,
            declaration_id=decl.id,
            import_charges_nok=Decimal("9000000000000000.00"),
            vat_basis_nok=Decimal("100.00"),
        )

    # 3) XML with summed <vareLinje> exceeding 10^16 records a row error, not a batch crash
    overflow_xml = (
        b"<Deklarasjoner>"
        b"<Deklarasjon>"
        b"<Deklarasjonsnummer>OVER-1</Deklarasjonsnummer>"
        b"<Deklarasjonsdato>2026-02-01</Deklarasjonsdato>"
        b"<Varelinje><StatistiskVerdi>6000000000000000.00</StatistiskVerdi></Varelinje>"
        b"<Varelinje><StatistiskVerdi>6000000000000000.00</StatistiskVerdi></Varelinje>"
        b"</Deklarasjon>"
        b"<Deklarasjon>"
        b"<Deklarasjonsnummer>OK-ROW-1</Deklarasjonsnummer>"
        b"<Deklarasjonsdato>2026-02-01</Deklarasjonsdato>"
        b"<StatistiskVerdi>1000.00</StatistiskVerdi>"
        b"</Deklarasjon>"
        b"</Deklarasjoner>"
    )
    imp = await toll_imports.import_declarations(
        db, company=company, raw_bytes=overflow_xml, created_by_user_id=user.id
    )
    assert imp.error_count == 1
    assert imp.imported_count == 1
    assert imp.rows[1].declaration_number == "OK-ROW-1"


@pytest.mark.asyncio
async def test_nul_bytes_rejected_across_schemas_and_domain_and_toll_zip_errors(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NUL bytes rejected in Pydantic schemas & domain; Deflate64/EOF/NUL CSV return 422."""
    # Pydantic schema NUL & NaN checks
    with pytest.raises(ValidationError):
        CreateCustomsDeclarationRequest(
            declaration_number="D\x001",
            declaration_date=date(2026, 2, 1),
            supplier_name="Test",
            customs_value_nok=Decimal("100"),
            mva_code="81",
        )
    with pytest.raises(ValidationError):
        ReverseCustomsDeclarationRequest(explanation="\x00" * 15)
    with pytest.raises(ValidationError):
        ProportionalVatRequest(
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("100"),
            vat_rate_percent=Decimal("NaN"),
            deductible_percent=Decimal("50"),
        )
    with pytest.raises(ValidationError):
        AssetScopeTagRequest(naering_name="Gård\x00A")
    with pytest.raises(ValidationError):
        UpsertLiquidationRequest(dissolution_decision_date=date(2026, 2, 1), notes="Merknad\x00")
    with pytest.raises(ValidationError):
        FishingSettlementRequest(
            settlement_date=date(2026, 2, 1),
            sales_org_name="Råfisk\x00",
            gross_catch_ex_vat=Decimal("1000"),
        )
    with pytest.raises(ValidationError):
        CreateLineQuantityRequest(
            transaction_pk=1,
            quantity=Decimal("NaN"),
            unit="kg",
            item_label="Torsk",
        )

    company, user = await _make_company(db, vat_registered=True)

    # Domain-level NUL guards (including § 5-12 reversal reason bypass guard)
    with pytest.raises(InvalidCustomsDeclarationError, match="ugyldige tegn"):
        await toll_crud.create_declaration(
            db,
            company=company,
            declaration_number="D-NUL",
            declaration_date=date(2026, 2, 1),
            supplier_name="Lev\x00AS",
            customs_value_nok=Decimal("100"),
            mva_code="81",
        )
    with pytest.raises(InvalidCustomsDeclarationError, match="ugyldige tegn"):
        await toll_booking.reverse_declaration(
            db,
            company=company,
            declaration_id=1,
            explanation="\x00" * 15,
            created_by_user_id=user.id,
        )
    with pytest.raises(InvalidLiquidationDataError, match="ugyldige tegn"):
        await avvikling.upsert_liquidation_case(
            db, company=company, dissolution_decision_date=date(2026, 2, 1), notes="a\x00b"
        )
    with pytest.raises(InvalidFixedAssetScopeError, match="ugyldige tegn"):
        await mva_ekstra.upsert_asset_scope_tag(
            db, company=company, asset_id=1, naering_code="01\x00"
        )
    with pytest.raises(InvalidProportionalVatError, match="ugyldige tegn"):
        await mva_ekstra.preview_proportional_vat(
            db,
            company=company,
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("100"),
            vat_rate_percent=Decimal("25"),
            deductible_percent=Decimal("50"),
            cost_account_number="6300",
            description="Husleie\x00",
        )
    with pytest.raises(InvalidFishingSettlementError, match="ugyldige tegn"):
        await fiskeri.preview_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 2, 1),
            sales_org_name="Lag\x00",
            gross_catch_ex_vat=Decimal("100"),
        )
    with pytest.raises(InvalidLineQuantityError, match="ugyldige tegn"):
        await fiskeri.record_line_quantity(
            db,
            company=company,
            transaction_pk=1,
            quantity=Decimal("5"),
            unit="kg",
            item_label="Fisk\x00",
        )

    # Closed company refused in avvikling.upsert_liquidation_case
    company.closed_at = utc_now()
    await db.flush()
    with pytest.raises(CompanyNotFoundError):
        await avvikling.upsert_liquidation_case(
            db, company=company, dissolution_decision_date=date(2026, 2, 1)
        )
    company.closed_at = None
    await db.flush()

    # Toll CSV with NUL byte -> 422 InvalidMigrationDataError (never raw DB 500)
    with pytest.raises(InvalidMigrationDataError):
        toll_csv_zip._parse_tolletaten_csv(
            b"deklarasjonsnummer;dato;tollverdi\n1;2026-02-01;100\x00\n",
            default_mva_code="81",
        )

    # Toll ZIP with unsupported compression method (NotImplementedError / EOFError) -> 422
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("toll.xml", b"<Deklarasjon/>")

    def _raise_deflate64(self: zipfile.ZipFile, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("compression type 9 (deflate64)")

    monkeypatch.setattr(zipfile.ZipFile, "open", _raise_deflate64)
    with pytest.raises(InvalidCustomsDeclarationError, match="skadet eller ugyldig"):
        toll_csv_zip.extract_customs_files_from_zip(zip_buf.getvalue())


async def _async_val(val: Any) -> Any:
    return val
