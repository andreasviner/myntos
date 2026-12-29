"""Regression tests for be-ledger-core deep audit (pass 8).

Covers:
1. ``company_register.refresh_company_from_register`` and
   ``company_register.store_register_snapshot`` enforce non-test, orgnr-present,
   and ``unit.orgnr == company.orgnr`` parity under ``Company FOR UPDATE`` so
   concurrent ``orgnr`` edits during Brønnøysund HTTP I/O (or direct calls on
   test/private companies) cannot overwrite statutory company flags or poison
   ``CompanyRegisterSnapshot`` with another entity's data.
2. ``2385`` (``CREDIT_CARD_ACCOUNT``) cannot be mapped onto a company bank
   account via ``bank_accounts.add_bank_account`` / ``update_bank_account`` (nor
   flipped to ``is_bank_account=True``), and even if a legacy chart already has
   ``2385.is_bank_account=True``, ``recording._resolve_payment_account``,
   ``settlements.record_supplier_invoice_payment``,
   ``settlements.record_liability_payout``, and ``summary.summarise`` refuse
   using ``2385`` as a ``BANK`` payment account and never double-count credit
   card debt into ``cash_position`` / ``total_in`` / ``total_out``.
3. ``bilag.service.link_prepared_attachment``, ``attach_document``, and
   ``remove_attachment`` reject closed companies with 404
   ``CompanyNotFoundError`` and cross-tenant vouchers with 404
   ``VoucherNotFoundError`` (failing fast before storage I/O in
   ``attach_document`` so no orphan blobs are written).
4. ``dokumentarkiv.service.validate_upload`` / ``sniff_archive_content_type``
   refuses macro-enabled Office documents (OOXML ``vbaProject.bin``,
   ``vbaData.xml``, ``xl/macrosheets/``, ActiveX, and ODF ``Basic/`` /
   ``Scripts/``) while continuing to accept clean ``.docx``, ``.xlsx``,
   ``.pptx``, ``.odt``, and ``.ods`` files.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import UnsupportedDocumentError
from myntos.domain.bilag.models import Attachment
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger import kontoplan, parties, posting
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    PAYABLES_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
)
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    CompanyOrgnrRequiredError,
    InvalidAccountNumberError,
    InvalidBankAccountError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.errors import (
    TestCompanyForbiddenError as _TestCompanyForbiddenError,
)
from myntos.domain.ledger.models import (
    Company,
    CompanyRegisterSnapshot,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import (
    CompositePart,
    PaymentMethod,
    allocation,
    bank_accounts,
    companies,
    company_register,
    recording,
    settlements,
    summary,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.integrations.brreg import RegisteredUnit
from myntos.storage.local import LocalDocumentStorage

ORGNR_A = "910000004"
ORGNR_B = "987654325"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


async def _setup_org_and_user(
    db: AsyncSession, suffix: str = "default"
) -> tuple[Organization, User]:
    user = User(
        email=f"pass8-{suffix}@example.com",
        full_name=f"Pass8 Tester {suffix}",
        password_hash="x",
    )
    org = Organization(slug=f"pass8-{suffix}", name=f"Pass8 Org {suffix}")
    db.add_all([user, org])
    await db.flush()
    return org, user


def _make_unit(orgnr: str, *, vat_registered: bool = True, city: str = "Oslo") -> RegisteredUnit:
    return RegisteredUnit(
        orgnr=orgnr,
        name="Brreg Test AS",
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Storgata 1",
        postal_code="0155",
        city=city,
        registered_in_vat_register=vat_registered,
        registered_in_foretaksregisteret=True,
        bankrupt=False,
        under_liquidation=False,
    )


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. company_register: test/private/orgnr-mismatch guards
# ---------------------------------------------------------------------------


async def test_refresh_company_from_register_rejects_test_private_and_orgnr_mismatch(
    db: AsyncSession,
) -> None:
    org, user = await _setup_org_and_user(db)
    test_co = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        first_financial_year=2026,
        is_test=True,
    )
    private_co = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        name="Privatperson Pass8",
        address_line="Storgata 2",
        first_financial_year=2026,
        is_private=True,
    )
    real_co = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_A,
        name="Ekte AS",
        first_financial_year=2026,
    )
    await db.flush()

    assert test_co.orgnr is not None
    with pytest.raises(_TestCompanyForbiddenError):
        await company_register.refresh_company_from_register(
            db, company=test_co, unit=_make_unit(test_co.orgnr)
        )

    with pytest.raises(CompanyOrgnrRequiredError):
        await company_register.refresh_company_from_register(
            db, company=private_co, unit=_make_unit(ORGNR_A)
        )
    assert private_co.vat_registered is False
    assert private_co.in_foretaksregisteret is False

    # Simulate a concurrent orgnr edit while Brreg I/O was in flight.
    with pytest.raises(CompanyOrgnrLockedError):
        await company_register.refresh_company_from_register(
            db, company=real_co, unit=_make_unit(ORGNR_B, vat_registered=True, city="Bergen")
        )
    assert real_co.vat_registered is False
    assert real_co.city is None

    # Matching orgnr (even with whitespace grouping) succeeds cleanly.
    changed = await company_register.refresh_company_from_register(
        db, company=real_co, unit=_make_unit("910 000 004", vat_registered=True, city="Trondheim")
    )
    assert "vat_registered" in changed
    assert real_co.vat_registered is True
    assert real_co.city == "Trondheim"


async def test_store_register_snapshot_rejects_mismatched_unit_orgnr(db: AsyncSession) -> None:
    org, user = await _setup_org_and_user(db)
    company = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_A,
        name="Snapshot AS",
        first_financial_year=2026,
    )
    await db.flush()

    # Concurrent orgnr edit moved company to ORGNR_B while caller still holds ORGNR_A's Brreg JSON.
    await db.execute(update(Company).where(Company.id == company.id).values(orgnr=ORGNR_B))
    await db.flush()

    bad_units: tuple[dict[str, object], ...] = (
        {"orgnr": ORGNR_A, "name": "Old Company AS"},
        {"orgnr": "", "name": "Empty Orgnr AS"},
        {"orgnr": 910000004, "name": "Numeric Orgnr AS"},
    )
    for bad_unit in bad_units:
        with pytest.raises(CompanyOrgnrLockedError):
            await company_register.store_register_snapshot(
                db, company=company, unit=bad_unit, roles=[{"role": "DAGL"}]
            )

    existing = await db.scalar(
        select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == company.id)
    )
    assert existing is None

    # Matching unit orgnr persists cleanly.
    snap = await company_register.store_register_snapshot(
        db, company=company, unit={"orgnr": ORGNR_B, "name": "New Company AS"}, roles=[]
    )
    assert snap.orgnr == ORGNR_B


# ---------------------------------------------------------------------------
# 2. CREDIT_CARD_ACCOUNT (2385) bank-account separation & summary accounting
# ---------------------------------------------------------------------------


async def test_bank_accounts_reject_credit_card_gl_account(db: AsyncSession) -> None:
    org, user = await _setup_org_and_user(db)
    company = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_A,
        name="Kort Bank AS",
        first_financial_year=2026,
    )
    cc_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=CREDIT_CARD_ACCOUNT
    )
    assert cc_account.is_bank_account is False

    with pytest.raises(InvalidBankAccountError):
        await bank_accounts.add_bank_account(
            db,
            company=company,
            account="15062033158",
            account_kind=BankAccountKind.NORSK_BANK.value,
            ledger_account_number=CREDIT_CARD_ACCOUNT,
        )

    valid = await bank_accounts.add_bank_account(
        db,
        company=company,
        account="15062033158",
        account_kind=BankAccountKind.NORSK_BANK.value,
    )
    with pytest.raises(InvalidBankAccountError):
        await bank_accounts.update_bank_account(
            db,
            company=company,
            bank_account_pk=valid.id,
            ledger_account_number=CREDIT_CARD_ACCOUNT,
        )

    await db.refresh(cc_account)
    assert cc_account.is_bank_account is False


async def test_credit_card_account_blocked_on_bank_overrides_and_never_double_counted_in_summary(
    db: AsyncSession,
) -> None:
    org, user = await _setup_org_and_user(db)
    company = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_A,
        name="Legacy 2385 AS",
        first_financial_year=2026,
    )
    cc_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=CREDIT_CARD_ACCOUNT
    )
    # Simulate a legacy database where 2385 was previously flagged is_bank_account=True.
    cc_account.is_bank_account = True
    await db.flush()

    # BANK + explicit 2385 override must still be rejected across every payment poster.
    with pytest.raises(InvalidAccountNumberError):
        await recording.record_cash_flow(
            db,
            company=company,
            type_code="kontorrekvisita",
            occurred_on=date(2026, 3, 10),
            gross_amount=Decimal("250.00"),
            description="Kontorrekvisita",
            payment_method=PaymentMethod.BANK,
            payment_account_number=CREDIT_CARD_ACCOUNT,
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAccountNumberError):
        await recording.record_composite(
            db,
            company=company,
            occurred_on=date(2026, 3, 11),
            description="Sammensatt",
            parts=[
                CompositePart(type_code="kontorrekvisita", gross_amount=Decimal("100.00")),
                CompositePart(type_code="datakostnad", gross_amount=Decimal("200.00")),
            ],
            payment_method=PaymentMethod.BANK,
            payment_account_number=CREDIT_CARD_ACCOUNT,
            created_by_user_id=user.id,
        )

    supplier = await parties.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name="Leverandør AS",
    )
    purchase_journal = await allocation.purchase_journal(db, company)
    accounts = await allocation._accounts_by_number(db, company)
    purchase_tx = Transaction(
        journal_id=purchase_journal.id,
        transaction_id="2026-0001",
        financial_year=2026,
        period=3,
        transaction_date=date(2026, 3, 1),
        gl_posting_date=date(2026, 3, 1),
        description="Leverandørfaktura 2385",
        created_by_user_id=user.id,
    )
    purchase_tx.lines = allocation._numbered(
        [
            TransactionLine(
                account=accounts["4000"],
                party_id=supplier.id,
                description="Varekjøp",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                account=accounts[PAYABLES_ACCOUNT],
                party_id=supplier.id,
                description="Leverandørgjeld",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
        ]
    )
    posting.post(purchase_tx)
    db.add(purchase_tx)
    await db.flush()

    supplier_inv = SupplierInvoice(
        company_id=company.id,
        party_id=supplier.id,
        transaction_pk=purchase_tx.id,
        invoice_number="LEV-2385",
        invoice_date=date(2026, 3, 1),
        due_date=date(2026, 3, 15),
        gross_amount=Decimal("500.00"),
        nok_net_total=Decimal("500.00"),
        nok_vat_total=Decimal("0.00"),
        nok_gross_total=Decimal("500.00"),
        currency="NOK",
        description="Leverandørfaktura 2385",
        created_by_user_id=user.id,
    )
    db.add(supplier_inv)
    await db.flush()

    with pytest.raises(InvalidAccountNumberError):
        await settlements.record_supplier_invoice_payment(
            db,
            company=company,
            supplier_invoice_pk=supplier_inv.id,
            party_pk=supplier.id,
            occurred_on=date(2026, 3, 12),
            amount=Decimal("500.00"),
            description="Betaling leverandør",
            payment_method=PaymentMethod.BANK,
            payment_account_number=CREDIT_CARD_ACCOUNT,
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAccountNumberError):
        await settlements.record_liability_payout(
            db,
            company=company,
            debit_account_number=SALARY_PAYABLE_ACCOUNT,
            occurred_on=date(2026, 3, 13),
            amount=Decimal("1000.00"),
            description="Lønnsutbetaling",
            payment_account_number=CREDIT_CARD_ACCOUNT,
            created_by_user_id=user.id,
        )

    # Legitimate KREDITTKORT purchase posts onto 2385 and must NOT leak into
    # cash_position or total_out.
    await recording.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=date(2026, 3, 1),
        gross_amount=Decimal("1000.00"),
        description="Innbetaling bank",
        payment_method=PaymentMethod.BANK,
        created_by_user_id=user.id,
    )
    await recording.record_cash_flow(
        db,
        company=company,
        type_code="kontorrekvisita",
        occurred_on=date(2026, 3, 14),
        gross_amount=Decimal("300.00"),
        description="Kortkjøp",
        payment_method=PaymentMethod.KREDITTKORT,
        created_by_user_id=user.id,
    )
    # Legitimate KREDITTKORT supplier payment still works too.
    await settlements.record_supplier_invoice_payment(
        db,
        company=company,
        supplier_invoice_pk=supplier_inv.id,
        party_pk=supplier.id,
        occurred_on=date(2026, 3, 15),
        amount=Decimal("200.00"),
        description="Delbetaling med kort",
        payment_method=PaymentMethod.KREDITTKORT,
        created_by_user_id=user.id,
    )

    overview = await summary.summarise(db, company=company, financial_year=2026)
    assert overview.total_in == Decimal("1000.00")
    assert overview.total_out == Decimal("0.00")
    assert overview.cash_position == Decimal("1000.00")
    assert overview.credit_card_balance == Decimal("500.00")
    # Sanity-check BANK_ACCOUNT and PAYABLES_ACCOUNT constants remain untouched.
    assert BANK_ACCOUNT == "1920"
    assert PAYABLES_ACCOUNT == "2400"


# ---------------------------------------------------------------------------
# 3. bilag.service: closed-company and cross-tenant voucher guards
# ---------------------------------------------------------------------------


async def test_bilag_attach_link_and_remove_guard_closed_company_and_cross_tenant_voucher(
    db: AsyncSession, tmp_path: Path
) -> None:
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()
    storage = LocalDocumentStorage(storage_dir)
    org, user = await _setup_org_and_user(db)
    company_a = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_A,
        name="Selskap A AS",
        first_financial_year=2026,
    )
    company_b = await companies.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=ORGNR_B,
        name="Selskap B AS",
        first_financial_year=2026,
    )
    tx_a = await recording.record_cash_flow(
        db,
        company=company_a,
        type_code="kontorrekvisita",
        occurred_on=date(2026, 4, 1),
        gross_amount=Decimal("100.00"),
        description="Bilag A",
        created_by_user_id=user.id,
    )
    tx_b = await recording.record_cash_flow(
        db,
        company=company_b,
        type_code="kontorrekvisita",
        occurred_on=date(2026, 4, 1),
        gross_amount=Decimal("200.00"),
        description="Bilag B",
        created_by_user_id=user.id,
    )
    await db.flush()

    # Cross-tenant voucher must fail fast BEFORE uploading any blob to storage.
    with pytest.raises(VoucherNotFoundError):
        await bilag_service.attach_document(
            db,
            storage,
            company=company_a,
            transaction=tx_b,
            content=PDF_BYTES,
            filename="feil-selskap.pdf",
            uploaded_by_user_id=user.id,
        )
    assert list(storage_dir.rglob("*")) == []

    # Same guard holds when calling link_prepared_attachment directly.
    prepared = await bilag_service.prepare_attachment(
        storage, content=PDF_BYTES, filename="direkte.pdf"
    )
    with pytest.raises(VoucherNotFoundError):
        await bilag_service.link_prepared_attachment(
            db,
            company=company_a,
            transaction=tx_b,
            prepared=prepared,
            uploaded_by_user_id=user.id,
        )
    assert (
        await db.scalar(select(Attachment.id).where(Attachment.storage_key == prepared.storage_key))
        is None
    )

    # Normal attach on company A's own voucher succeeds.
    attached = await bilag_service.link_prepared_attachment(
        db,
        company=company_a,
        transaction=tx_a,
        prepared=prepared,
        uploaded_by_user_id=user.id,
    )
    assert attached.company_id == company_a.id
    assert attached.transaction_pk == tx_a.id

    # Close company A in the DB while keeping the stale in-memory Company object.
    await db.execute(update(Company).where(Company.id == company_a.id).values(closed_at=utc_now()))
    await db.flush()

    # Post-I/O link_prepared_attachment refuses closed company.
    prepared2 = await bilag_service.prepare_attachment(
        storage, content=PDF_BYTES, filename="etter-stenging.pdf"
    )
    with pytest.raises(CompanyNotFoundError):
        await bilag_service.link_prepared_attachment(
            db,
            company=company_a,
            transaction=tx_a,
            prepared=prepared2,
            uploaded_by_user_id=user.id,
        )

    # remove_attachment refuses closed company and preserves removed_at as None.
    with pytest.raises(CompanyNotFoundError):
        await bilag_service.remove_attachment(
            db,
            company=company_a,
            attachment_id=attached.id,
            removed_by_user_id=user.id,
            reason="Skal feile på slettet selskap",
        )
    await db.refresh(attached)
    assert attached.removed_at is None

    # attach_document with an already-closed Company object fails fast without writing to storage.
    files_before = set(storage_dir.rglob("*"))
    await db.refresh(company_a)
    with pytest.raises(CompanyNotFoundError):
        await bilag_service.attach_document(
            db,
            storage,
            company=company_a,
            transaction=tx_a,
            content=PDF_BYTES,
            filename="allerede-stengt.pdf",
            uploaded_by_user_id=user.id,
        )
    assert set(storage_dir.rglob("*")) == files_before


# ---------------------------------------------------------------------------
# 4. dokumentarkiv: reject macro-enabled Office & OpenDocument archives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "members"),
    [
        (
            "docm_vba",
            {
                "[Content_Types].xml": b"<Types/>",
                "word/document.xml": b"<w:document/>",
                "word/vbaProject.bin": b"VBA",
            },
        ),
        (
            "xlsm_vba_backslash_upper",
            {
                "[Content_Types].xml": b"<Types/>",
                "xl/workbook.xml": b"<workbook/>",
                "XL\\VBAPROJECT.BIN": b"VBA",
            },
        ),
        (
            "pptm_vbadata",
            {
                "[Content_Types].xml": b"<Types/>",
                "ppt/presentation.xml": b"<p:presentation/>",
                "ppt/vbaData.xml": b"<vbaData/>",
            },
        ),
        (
            "xlm_macrosheet",
            {
                "[Content_Types].xml": b"<Types/>",
                "xl/workbook.xml": b"<workbook/>",
                "xl/macrosheets/sheet1.xml": b"<macrosheet/>",
            },
        ),
        (
            "ooxml_activex",
            {
                "[Content_Types].xml": b"<Types/>",
                "word/document.xml": b"<w:document/>",
                "word/activeX/activeX1.xml": b"<ax/>",
            },
        ),
        (
            "polyglot_docm_with_odf_mimetype",
            {
                "[Content_Types].xml": b"<Types/>",
                "word/document.xml": b"<w:document/>",
                "word/vbaProject.bin": b"VBA",
                "mimetype": dokumentarkiv_service.ODT_CONTENT_TYPE.encode("ascii"),
            },
        ),
        (
            "odt_basic_macro",
            {
                "mimetype": dokumentarkiv_service.ODT_CONTENT_TYPE.encode("ascii"),
                "content.xml": b"<office:document-content/>",
                "Basic/Standard/Module1.xml": b"<script/>",
            },
        ),
        (
            "ods_scripts_macro",
            {
                "mimetype": dokumentarkiv_service.ODS_CONTENT_TYPE.encode("ascii"),
                "content.xml": b"<office:document-content/>",
                "Scripts/python/payload.py": b"print('hi')",
            },
        ),
    ],
)
def test_dokumentarkiv_rejects_macro_enabled_office_archives(
    label: str, members: dict[str, bytes]
) -> None:
    raw = _zip_bytes(members)
    assert dokumentarkiv_service.sniff_archive_content_type(raw) is None, label
    with pytest.raises(UnsupportedDocumentError):
        dokumentarkiv_service.validate_upload(raw)


@pytest.mark.parametrize(
    ("members", "expected_mime"),
    [
        (
            {"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"},
            dokumentarkiv_service.DOCX_CONTENT_TYPE,
        ),
        (
            {"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<workbook/>"},
            dokumentarkiv_service.XLSX_CONTENT_TYPE,
        ),
        (
            {"[Content_Types].xml": b"<Types/>", "ppt/presentation.xml": b"<p:presentation/>"},
            dokumentarkiv_service.PPTX_CONTENT_TYPE,
        ),
        (
            {
                "mimetype": dokumentarkiv_service.ODT_CONTENT_TYPE.encode("ascii"),
                "content.xml": b"<office:document-content/>",
                "Configurations2/accelerator/current.xml": b"<accel/>",
            },
            dokumentarkiv_service.ODT_CONTENT_TYPE,
        ),
        (
            {
                "mimetype": dokumentarkiv_service.ODS_CONTENT_TYPE.encode("ascii"),
                "content.xml": b"<office:document-content/>",
            },
            dokumentarkiv_service.ODS_CONTENT_TYPE,
        ),
    ],
)
def test_dokumentarkiv_still_accepts_clean_office_and_odf_archives(
    members: dict[str, bytes], expected_mime: str
) -> None:
    raw = _zip_bytes(members)
    assert dokumentarkiv_service.validate_upload(raw) == expected_mime
