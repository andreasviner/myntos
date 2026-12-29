"""Developer sandbox company lifecycle (create, deterministic demo seed, reset, delete)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
from myntos.auth.oauth_models import SandboxCompany
from myntos.core.clock import as_utc, oslo_today, utc_now
from myntos.domain.avtaler.models import PropertyLease
from myntos.domain.bank.payment_models import PaymentBatch
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DocumentSeries,
    DocumentYearSeries,
    InvoiceReminder,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.identity.models import (
    CompanyMembership,
    Organization,
    OrganizationMembership,
    User,
    UserSession,
)
from myntos.domain.lager.models import PurchaseOrder, StockCount, StockMovement
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    PeriodLock,
    PeriodLockEvent,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.ledger.test_company import TEST_BANK_ACCOUNT, next_synthetic_orgnr
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    FeriepengerAdjustment,
    NavRefundClaim,
    PayrollRun,
    PayrollRunBenefitLine,
    PayrollRunDeductionLine,
    PayrollRunLine,
    PayrollVariableLine,
)
from myntos.domain.produkter import service as produkter_service
from myntos.domain.produkter.models import Product
from myntos.storage.base import DocumentStorage
from myntos.storage.keys import KEY_PATTERN, thumbnail_key

from .errors import (
    InvalidSandboxRequestError,
    SandboxLimitError,
    SandboxNotFoundError,
)

MAX_SANDBOX_COMPANIES_PER_USER: Final[int] = 5
SANDBOX_BANK_ACCOUNT: Final[str] = TEST_BANK_ACCOUNT
_MAX_PG_INT32: Final[int] = 2_147_483_647


@dataclass(frozen=True)
class SandboxSummary:
    """View model for one developer sandbox company."""

    company_id: int
    name: str
    orgnr: str | None
    template: str
    agent_access_enabled: bool
    created_at: datetime
    last_reset_at: datetime | None


def _next_synthetic_orgnr(taken: set[str]) -> str:
    """Return a unique, Mod-11-valid synthetic Norwegian orgnr in the 999xxxxxx test range."""
    return next_synthetic_orgnr(taken)


async def _find_user_organization(db: AsyncSession, user: User) -> Organization:
    """Return an organization where ``user`` may create companies (owner/admin)."""
    rows = (
        await db.execute(
            select(Organization, OrganizationMembership)
            .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
            .where(OrganizationMembership.user_id == user.id)
            .order_by(Organization.id)
        )
    ).all()
    for org, membership in rows:
        if isinstance(org, Organization) and has_permission(
            membership.role, Permission.ORGANIZATION_MANAGE
        ):
            return org
    raise PermissionDeniedError("kontoen din mangler tillatelse til å opprette sandkasseselskap")


async def _seed_sandbox_data(db: AsyncSession, *, company: Company, user: User) -> None:
    """Populate deterministic synthetic Norwegian AS demo data in ``company``."""
    company.agent_access_enabled = True
    company.vat_registered = True
    company.vat_registered_from = None
    company.vat_registered_until = None
    company.wound_up_on = None
    today = oslo_today()
    year = today.year

    # Ensure primary synthetic bank account exists.
    existing_bank = await db.scalar(
        select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
    )
    if existing_bank is None:
        db.add(
            CompanyBankAccount(
                company_id=company.id,
                account=SANDBOX_BANK_ACCOUNT,
                is_primary=True,
            )
        )
        await db.flush()

    # 3 synthetic parties (2 customers, 1 supplier)
    c1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Nordlys Konsult AS",
        orgnr="999000029",
        address_line="Storgata 12",
        postal_code="0155",
        city="Oslo",
    )
    c2 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Fjord Design AS",
        orgnr="999000037",
        address_line="Bryggen 8",
        postal_code="5003",
        city="Bergen",
    )
    s1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name="Sky Infrastruktur AS",
        orgnr="999000045",
        address_line="Teknologiveien 4",
        postal_code="7030",
        city="Trondheim",
    )

    # 2 synthetic products
    await produkter_service.create_product(
        db,
        company=company,
        name="Rådgivningstime",
        description="Utvikling og regnskapsrådgivning (sandkasseprodukt)",
        unit="time",
        unit_price=Decimal("1250.00"),
        tax_code="3",
    )
    await produkter_service.create_product(
        db,
        company=company,
        name="Månedlig driftsavtale",
        description="Fast månedlig sky- og driftsavtale (sandkasseprodukt)",
        unit="mnd",
        unit_price=Decimal("8900.00"),
        tax_code="3",
    )

    # 5 sample cash-flow vouchers (dated safely in the current financial year)
    d1 = min(date(year, 1, 15), today)
    d2 = min(date(year, 2, 10), today)
    d3 = min(date(year, 2, 24), today)
    d4 = min(date(year, 3, 5), today)
    d5 = min(date(year, 3, 18), today)

    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="egenkapitalinnskudd",
        occurred_on=d1,
        gross_amount=Decimal("100000.00"),
        description="Innskudd aksjekapital (sandkasse)",
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=d2,
        gross_amount=Decimal("31250.00"),
        description="Rådgivningshonorar - Nordlys Konsult AS",
        party_pk=c1.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="salg_hoy_sats",
        occurred_on=d3,
        gross_amount=Decimal("18750.00"),
        description="Designleveranse - Fjord Design AS",
        party_pk=c2.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="datakostnad",
        occurred_on=d4,
        gross_amount=Decimal("4500.00"),
        description="Skytjenester og serverdrift - Sky Infrastruktur AS",
        party_pk=s1.id,
        created_by_user_id=user.id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="kontorrekvisita",
        occurred_on=d5,
        gross_amount=Decimal("1850.00"),
        description="Kontorutstyr og testverktøy",
        created_by_user_id=user.id,
    )

    # 2 sample sales invoice drafts
    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=c1.id,
        due_date=today + timedelta(days=14),
        note="Sandkassefaktura - kan trygt testes med API/MCP",
        lines=[
            faktura_service.LineInput(
                description="Rådgivningstime - mars",
                quantity=Decimal("10"),
                unit_price=Decimal("1250.00"),
                tax_code="3",
            )
        ],
        today=today,
    )
    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=c2.id,
        due_date=today + timedelta(days=14),
        note="Sandkassefaktura - månedlig driftsavtale",
        lines=[
            faktura_service.LineInput(
                description="Månedlig driftsavtale",
                quantity=Decimal("1"),
                unit_price=Decimal("8900.00"),
                tax_code="3",
            )
        ],
        today=today,
    )
    await db.flush()


async def list_sandbox_companies(db: AsyncSession, user: User) -> list[SandboxSummary]:
    """List all sandbox companies the signed-in user belongs to."""
    rows = (
        await db.execute(
            select(SandboxCompany, Company)
            .join(Company, Company.id == SandboxCompany.company_id)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                CompanyMembership.user_id == user.id,
                Company.closed_at.is_(None),
            )
            .order_by(SandboxCompany.created_at.desc(), SandboxCompany.id.desc())
        )
    ).all()
    return [
        SandboxSummary(
            company_id=company.id,
            name=company.name,
            orgnr=company.orgnr,
            template=sb.template,
            agent_access_enabled=bool(company.agent_access_enabled),
            created_at=as_utc(sb.created_at),
            last_reset_at=as_utc(sb.last_reset_at) if sb.last_reset_at is not None else None,
        )
        for sb, company in rows
    ]


async def create_sandbox_company(
    db: AsyncSession,
    user: User,
    *,
    name: str | None = None,
    template: str = "as_demo",
) -> SandboxSummary:
    """Create a real, isolated synthetic sandbox company pre-seeded with demo accounting data."""
    cleaned_template = template.strip().lower() or "as_demo"
    if cleaned_template != "as_demo":
        raise InvalidSandboxRequestError("støttet sandkassemal er «as_demo»")
    if name is not None and "\x00" in name:
        raise InvalidSandboxRequestError("sandkassenavnet inneholder ugyldige tegn")

    # Lock User -> Organization FOR UPDATE in canonical order (matching
    # erasure.erase_account and closure.py) before checking the 5-sandbox cap
    # and allocating a synthetic orgnr so concurrent creates cannot AB-BA
    # deadlock with account erasure, bypass the limit, or collide on orgnr.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id, User.is_active.is_(True), User.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None:
        raise PermissionDeniedError(
            "kontoen din mangler tillatelse til å opprette sandkasseselskap"
        )
    org = await _find_user_organization(db, locked_user)
    locked_org = await db.scalar(
        select(Organization)
        .where(Organization.id == org.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_org is None:
        raise PermissionDeniedError(
            "kontoen din mangler tillatelse til å opprette sandkasseselskap"
        )
    org_role = await db.scalar(
        select(OrganizationMembership.role).where(
            OrganizationMembership.organization_id == locked_org.id,
            OrganizationMembership.user_id == locked_user.id,
        )
    )
    if org_role is None or not has_permission(org_role, Permission.ORGANIZATION_MANAGE):
        raise PermissionDeniedError(
            "kontoen din mangler tillatelse til å opprette sandkasseselskap"
        )
    org = locked_org
    user = locked_user

    existing = await list_sandbox_companies(db, user)
    if len(existing) >= MAX_SANDBOX_COMPANIES_PER_USER:
        raise SandboxLimitError(
            f"du kan ha maks {MAX_SANDBOX_COMPANIES_PER_USER} aktive sandkasseselskaper samtidig. "
            "Nullstill eller slett et eksisterende sandkasseselskap først."
        )
    taken_orgnrs: set[str] = {
        value
        for value in (
            await db.scalars(
                select(Company.orgnr).where(
                    Company.organization_id == org.id,
                    Company.orgnr.is_not(None),
                )
            )
        ).all()
        if value is not None
    }
    # Reserve party demo orgnrs too so company orgnr never matches a demo counterparty.
    taken_orgnrs.update({"999000029", "999000037", "999000045"})
    orgnr = _next_synthetic_orgnr(taken_orgnrs)

    resolved_name = (name or "").strip() or f"Sandkasse Demo AS #{len(existing) + 1}"
    company = await ledger_service.create_company(
        db,
        organization=org,
        created_by_user_id=user.id,
        orgnr=orgnr,
        name=resolved_name[:200],
        first_financial_year=oslo_today().year,
        address_line="Sandkasseveien 1",
        postal_code="0150",
        city="Oslo",
        vat_registered=True,
        in_foretaksregisteret=True,
        organisation_form="AS",
        bank_account=SANDBOX_BANK_ACCOUNT,
        is_test=True,
        allow_over_test_cap=True,
    )
    now = utc_now()
    sb = SandboxCompany(
        company_id=company.id,
        created_by_user_id=user.id,
        template=cleaned_template,
        created_at=now,
    )
    db.add(sb)
    await db.flush()

    await _seed_sandbox_data(db, company=company, user=user)
    return SandboxSummary(
        company_id=company.id,
        name=company.name,
        orgnr=company.orgnr,
        template=sb.template,
        agent_access_enabled=bool(company.agent_access_enabled),
        created_at=as_utc(sb.created_at),
        last_reset_at=None,
    )


async def _load_owned_sandbox(
    db: AsyncSession,
    user: User,
    company_id: int,
    *,
    session: UserSession | None = None,
    for_update: bool = False,
    lock_organization: bool = False,
) -> tuple[SandboxCompany, Company, CompanyMembership]:
    if company_id < 1 or company_id > _MAX_PG_INT32:
        raise SandboxNotFoundError("fant ikke sandkasseselskapet")
    if for_update and lock_organization:
        # Scope the pre-lock Organization lookup strictly to sandboxes the caller
        # belongs to so cross-tenant or non-sandbox company_ids never lock a row.
        org_id = await db.scalar(
            select(Company.organization_id)
            .join(SandboxCompany, SandboxCompany.company_id == Company.id)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                SandboxCompany.company_id == company_id,
                CompanyMembership.user_id == user.id,
                Company.closed_at.is_(None),
            )
        )
        if org_id is not None:
            await db.execute(
                select(Organization.id).where(Organization.id == org_id).with_for_update()
            )
    stmt = (
        select(SandboxCompany, Company, CompanyMembership)
        .join(Company, Company.id == SandboxCompany.company_id)
        .join(CompanyMembership, CompanyMembership.company_id == Company.id)
        .where(
            SandboxCompany.company_id == company_id,
            CompanyMembership.user_id == user.id,
            Company.closed_at.is_(None),
        )
    )
    if for_update:
        stmt = stmt.with_for_update(of=(Company, SandboxCompany)).execution_options(
            populate_existing=True
        )
    row = (await db.execute(stmt)).first()
    if row is None:
        raise SandboxNotFoundError("fant ikke sandkasseselskapet")
    sb, company, membership = row
    from myntos.auth import passkeys as passkey_auth

    await passkey_auth.assert_company_2fa_satisfied(db, company, user, session=session)
    require_permission(membership.role, Permission.ORGANIZATION_MANAGE)
    return sb, company, membership


async def _collect_reset_storage_keys(db: AsyncSession, company_id: int) -> list[str]:
    """Collect storage blob keys for transactional rows about to be wiped on sandbox reset."""
    keys: list[str] = []
    keys += await db.scalars(
        select(Attachment.storage_key).where(Attachment.company_id == company_id)
    )
    keys += await db.scalars(
        select(InvoiceReminder.pdf_storage_key).where(InvoiceReminder.company_id == company_id)
    )
    keys += await db.scalars(
        select(InvoiceExtraAttachment.storage_key).where(
            InvoiceExtraAttachment.company_id == company_id
        )
    )
    keys += [
        k
        for k in await db.scalars(
            select(PayrollRunLine.payslip_storage_key).where(
                PayrollRunLine.company_id == company_id,
                PayrollRunLine.payslip_storage_key.is_not(None),
            )
        )
        if k
    ]
    keys += [
        k
        for k in await db.scalars(
            select(AmeldingSubmission.a02_xml_storage_key).where(
                AmeldingSubmission.company_id == company_id,
                AmeldingSubmission.a02_xml_storage_key.is_not(None),
            )
        )
        if k
    ]
    keys += [
        k
        for k in await db.scalars(
            select(AmeldingSubmission.a03_storage_key).where(
                AmeldingSubmission.company_id == company_id,
                AmeldingSubmission.a03_storage_key.is_not(None),
            )
        )
        if k
    ]
    from myntos.domain.bank.models import BankStatementFile
    from myntos.domain.mottak.models import IncomingMailDocument

    keys += [
        k
        for k in await db.scalars(
            select(BankStatementFile.storage_key).where(
                BankStatementFile.company_id == company_id,
                BankStatementFile.storage_key.is_not(None),
            )
        )
        if k
    ]
    keys += [
        k
        for k in await db.scalars(
            select(IncomingMailDocument.storage_key).where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.storage_key.is_not(None),
            )
        )
        if k
    ]
    keys += [
        k
        for k in await db.scalars(
            select(IncomingMailDocument.raw_eml_storage_key).where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.raw_eml_storage_key.is_not(None),
            )
        )
        if k
    ]
    unique = list(dict.fromkeys(keys))
    thumbnails = [thumbnail_key(key) for key in unique if KEY_PATTERN.match(key)]
    return unique + thumbnails


async def _clear_sandbox_transactional_data(db: AsyncSession, company_id: int) -> list[str]:
    """Remove seeded & user-created transactional rows in referrer-first RESTRICT order."""
    storage_keys = await _collect_reset_storage_keys(db, company_id)

    # 1. Invoice reminders and sales documents (credit notes before credited invoices).
    await db.execute(delete(InvoiceReminder).where(InvoiceReminder.company_id == company_id))
    documents = SalesDocument.company_id == company_id
    await db.execute(
        update(TransactionLine)
        .where(TransactionLine.settles_document_pk.in_(select(SalesDocument.id).where(documents)))
        .values(settles_document_pk=None)
    )
    doc_ids = list(await db.scalars(select(SalesDocument.id).where(documents)))
    if doc_ids:
        await db.execute(
            delete(SalesDocumentLine).where(SalesDocumentLine.document_pk.in_(doc_ids))
        )
        await db.execute(
            delete(SalesDocument).where(documents, SalesDocument.credits_document_pk.is_not(None))
        )
        await db.execute(delete(SalesDocument).where(documents))
    await db.execute(delete(DocumentYearSeries).where(DocumentYearSeries.company_id == company_id))
    await db.execute(delete(DocumentSeries).where(DocumentSeries.company_id == company_id))
    # Delete inventory movements, stock counts, and purchase orders before Product
    # because StockMovement.product_id uses ON DELETE RESTRICT.
    await db.execute(delete(StockMovement).where(StockMovement.company_id == company_id))
    await db.execute(delete(StockCount).where(StockCount.company_id == company_id))
    await db.execute(delete(PurchaseOrder).where(PurchaseOrder.company_id == company_id))
    await db.execute(delete(Product).where(Product.company_id == company_id))

    # 2. Supplier prepayments, offset credit notes & supplier invoices (clear the 2400
    #    settlement RESTRICT link first).
    await db.execute(
        delete(SupplierCreditNoteApplication).where(
            SupplierCreditNoteApplication.company_id == company_id
        )
    )
    await db.execute(
        delete(SupplierPrepaymentApplication).where(
            SupplierPrepaymentApplication.company_id == company_id
        )
    )
    await db.execute(delete(SupplierPrepayment).where(SupplierPrepayment.company_id == company_id))
    supplier_invoices = SupplierInvoice.company_id == company_id
    await db.execute(
        update(TransactionLine)
        .where(
            TransactionLine.settles_supplier_invoice_pk.in_(
                select(SupplierInvoice.id).where(supplier_invoices)
            )
        )
        .values(settles_supplier_invoice_pk=None)
    )
    await db.execute(delete(SupplierInvoice).where(supplier_invoices))

    # 3. Payroll & A-melding tables referencing LONN vouchers and employees via RESTRICT.
    await db.execute(
        delete(AmeldingReconciliation).where(AmeldingReconciliation.company_id == company_id)
    )
    await db.execute(delete(AmeldingSubmission).where(AmeldingSubmission.company_id == company_id))
    await db.execute(delete(NavRefundClaim).where(NavRefundClaim.company_id == company_id))
    await db.execute(
        delete(FeriepengerAdjustment).where(FeriepengerAdjustment.company_id == company_id)
    )
    await db.execute(
        delete(PayrollVariableLine).where(PayrollVariableLine.company_id == company_id)
    )
    await db.execute(
        delete(PayrollRunBenefitLine).where(PayrollRunBenefitLine.company_id == company_id)
    )
    await db.execute(
        delete(PayrollRunDeductionLine).where(PayrollRunDeductionLine.company_id == company_id)
    )
    await db.execute(delete(PayrollRunLine).where(PayrollRunLine.company_id == company_id))
    await db.execute(delete(PayrollRun).where(PayrollRun.company_id == company_id))
    await db.execute(delete(Employment).where(Employment.company_id == company_id))
    await db.execute(delete(Employee).where(Employee.company_id == company_id))

    # 4. Payment batches and ledger vouchers.
    await db.execute(delete(PaymentBatch).where(PaymentBatch.company_id == company_id))
    journal_ids = list(await db.scalars(select(Journal.id).where(Journal.company_id == company_id)))
    if journal_ids:
        tx_ids = list(
            await db.scalars(select(Transaction.id).where(Transaction.journal_id.in_(journal_ids)))
        )
        if tx_ids:
            line_ids = list(
                await db.scalars(
                    select(TransactionLine.id).where(TransactionLine.transaction_pk.in_(tx_ids))
                )
            )
            if line_ids:
                await db.execute(
                    delete(TransactionLineAnalysis).where(
                        TransactionLineAnalysis.line_id.in_(line_ids)
                    )
                )
            await db.execute(
                delete(TransactionLine).where(TransactionLine.transaction_pk.in_(tx_ids))
            )
            await db.execute(
                delete(Transaction).where(
                    Transaction.id.in_(tx_ids), Transaction.reverses_transaction_pk.is_not(None)
                )
            )
            await db.execute(delete(Transaction).where(Transaction.id.in_(tx_ids)))

    # 5. Mottatt rows, quotes, bank statements, timers, idempotency, and templates.
    from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
    from myntos.domain.faktura.portal_models import DocumentEmailLog
    from myntos.domain.identity.models import IdempotencyRecord
    from myntos.domain.mottak.models import IncomingMailDocument
    from myntos.domain.tilbud.models import Quote, QuoteLine
    from myntos.domain.timer.models import Project, TimeEntry

    await db.execute(
        delete(IncomingMailDocument).where(IncomingMailDocument.company_id == company_id)
    )
    await db.execute(delete(DocumentEmailLog).where(DocumentEmailLog.company_id == company_id))
    await db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.company_scope == company_id))
    await db.execute(delete(BankStatementLine).where(BankStatementLine.company_id == company_id))
    await db.execute(delete(BankStatement).where(BankStatement.company_id == company_id))
    await db.execute(delete(BankStatementFile).where(BankStatementFile.company_id == company_id))
    quote_ids = list(await db.scalars(select(Quote.id).where(Quote.company_id == company_id)))
    if quote_ids:
        await db.execute(delete(QuoteLine).where(QuoteLine.quote_id.in_(quote_ids)))
        await db.execute(delete(Quote).where(Quote.id.in_(quote_ids)))
    await db.execute(delete(TimeEntry).where(TimeEntry.company_id == company_id))
    await db.execute(delete(Project).where(Project.company_id == company_id))
    await db.execute(delete(RecurringInvoice).where(RecurringInvoice.company_id == company_id))
    await db.execute(delete(PropertyLease).where(PropertyLease.company_id == company_id))
    await db.execute(delete(Party).where(Party.company_id == company_id))
    # Clear period locks and reopen closed financial years so re-seeding demo
    # vouchers always succeeds after testing period locking or year-end closing.
    await db.execute(delete(PeriodLockEvent).where(PeriodLockEvent.company_id == company_id))
    await db.execute(delete(PeriodLock).where(PeriodLock.company_id == company_id))
    await db.execute(
        update(FinancialYear)
        .where(FinancialYear.company_id == company_id, FinancialYear.closed_at.is_not(None))
        .values(closed_at=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.flush()
    return storage_keys


async def reset_sandbox_company(
    db: AsyncSession,
    user: User,
    *,
    company_id: int,
    storage: DocumentStorage | None = None,
    session: UserSession | None = None,
) -> SandboxSummary:
    """Wipe transactional data in a sandbox company and re-seed fresh deterministic demo data."""
    sb, company, _ = await _load_owned_sandbox(
        db, user, company_id, session=session, for_update=True
    )
    removed_keys = await _clear_sandbox_transactional_data(db, company.id)
    await _seed_sandbox_data(db, company=company, user=user)
    sb.last_reset_at = utc_now()
    summary = SandboxSummary(
        company_id=company.id,
        name=company.name,
        orgnr=company.orgnr,
        template=sb.template,
        agent_access_enabled=bool(company.agent_access_enabled),
        created_at=as_utc(sb.created_at),
        last_reset_at=as_utc(sb.last_reset_at),
    )
    await db.commit()
    if storage is not None:
        from myntos.storage.base import StorageError

        _log = logging.getLogger(__name__)
        for key in removed_keys:
            try:
                await storage.delete(key)
            except StorageError:
                _log.warning("Could not delete sandbox blob during reset")
    return summary


async def delete_sandbox_company(
    db: AsyncSession,
    user: User,
    *,
    company_id: int,
    storage: DocumentStorage | None = None,
    session: UserSession | None = None,
) -> None:
    """Permanently delete a synthetic sandbox company and all of its demo data and blobs."""
    sb, company, membership = await _load_owned_sandbox(
        db,
        user,
        company_id,
        session=session,
        for_update=True,
        lock_organization=True,
    )
    require_permission(membership.role, Permission.ORGANIZATION_DELETE)
    target_company_id = company.id

    # Delegate directly to closure's authoritative purge so all RESTRICT tables,
    # OAuth codes, AgentKey ASC locks (matching canonical Company -> OAuthAuthCode
    # -> AgentKey ASC order without AB-BA deadlock), sandbox rows, idempotency
    # cache, plugin hooks, and storage blobs are removed cleanly in one transaction.
    from myntos.domain.identity import closure as closure_service

    storage_keys = await closure_service.purge_company_now(db, target_company_id)
    db.expunge(sb)
    db.expunge(company)
    await db.commit()
    if storage is not None:
        from myntos.storage.base import StorageError

        _log = logging.getLogger(__name__)
        for key in storage_keys:
            try:
                await storage.delete(key)
            except StorageError:
                _log.warning("Could not delete sandbox blob during delete")
