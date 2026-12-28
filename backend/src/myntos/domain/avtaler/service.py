"""Business logic for contracts, property leases (KPI + invoicing), and HMS checklists."""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.avtaler.errors import (
    ContractNotFoundError,
    ControlChecklistItemNotFoundError,
    ControlChecklistNotFoundError,
    InvalidAvtalerDataError,
    PropertyLeaseNotFoundError,
)
from myntos.domain.avtaler.models import (
    VALID_CHECKLIST_KINDS,
    VALID_CHECKLIST_RESULTS,
    VALID_CHECKLIST_STATUSES,
    VALID_CONTRACT_KINDS,
    VALID_CONTRACT_STATUSES,
    ChecklistItemResult,
    ChecklistKind,
    ChecklistStatus,
    CompanyContract,
    ContractStatus,
    ControlChecklist,
    ControlChecklistItem,
    PropertyLease,
)
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.ledger.statutory import today_in_norway
from myntos.domain.timer.models import Project

ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")

_MONTH_NAMES_NB: dict[int, str] = {
    1: "januar",
    2: "februar",
    3: "mars",
    4: "april",
    5: "mai",
    6: "juni",
    7: "juli",
    8: "august",
    9: "september",
    10: "oktober",
    11: "november",
    12: "desember",
}

HMS_STARTER_PROMPTS: tuple[str, ...] = (
    "Rømningsveier er frie, merket og belyst; brannslukkingsutstyr er kontrollert.",
    "Førstehjelpsutstyr er komplett, tilgjengelig og ikke utgått på dato.",
    "Verneutstyr og ergonomisk arbeidsplassutstyr er tilgjengelig og i bruk.",
    "Stoffkartotek og sikkerhetsdatablad for eventuelle kjemikalier er oppdatert.",
    "Elektriske anlegg, kabler og maskiner er visuelt kontrollert uten synlige feil.",
    "Avvikssystemet er gjennomgått og tidligere meldte HMS-avvik er fulgt opp.",
    "Nødvendig HMS-opplæring, kurs og sertifikater for ansatte er gyldige.",
    "Arbeidsmiljø, inneklima, orden og renhold på arbeidsplassen er vurdert.",
)


# --- Data transfer structures -----------------------------------------------------------


@dataclass(frozen=True)
class ContractAlert:
    contract: CompanyContract
    notice_deadline: date
    days_until_notice: int
    days_until_end: int
    severity: str  # "forfalt" | "haster" | "snart"


@dataclass(frozen=True)
class LeaseView:
    lease: PropertyLease
    tenant_name: str
    tenant_orgnr: str | None


@dataclass(frozen=True)
class CpiAdjustmentResult:
    lease_id: int
    old_monthly_rent_nok: Decimal
    new_monthly_rent_nok: Decimal
    change_nok: Decimal
    change_percent: Decimal
    old_cpi_index: Decimal
    new_cpi_index: Decimal
    share_percent: Decimal
    adjustment_date: date
    applied: bool


@dataclass(frozen=True)
class RentInvoiceItem:
    lease_id: int
    property_name: str
    unit_label: str
    tenant_party_id: int
    tenant_name: str
    document_id: int
    tax_code: str
    net_amount_nok: Decimal


@dataclass(frozen=True)
class RentInvoiceBatchResult:
    year: int
    month: int
    created_count: int
    total_net_nok: Decimal
    items: tuple[RentInvoiceItem, ...]


# --- 1. Contracts (Avtalearkiv) ---------------------------------------------------------


async def list_contracts(
    db: AsyncSession,
    *,
    company: Company,
    contract_kind: str | None = None,
    status: str | None = None,
) -> list[CompanyContract]:
    query = select(CompanyContract).where(CompanyContract.company_id == company.id)
    if contract_kind:
        query = query.where(CompanyContract.contract_kind == contract_kind.strip().lower())
    if status:
        query = query.where(CompanyContract.status == status.strip().lower())
    query = query.order_by(CompanyContract.end_date.asc().nulls_last(), CompanyContract.id.desc())
    return list(await db.scalars(query))


async def get_contract(db: AsyncSession, *, company: Company, contract_id: int) -> CompanyContract:
    row = await db.scalar(
        select(CompanyContract).where(
            CompanyContract.id == contract_id,
            CompanyContract.company_id == company.id,
        )
    )
    if row is None:
        raise ContractNotFoundError("finner ikke avtalen")
    return row


async def create_contract(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    title: str,
    counterparty_name: str,
    party_id: int | None = None,
    contract_kind: str = "leverandor",
    start_date: date,
    end_date: date | None = None,
    notice_days: int = 90,
    auto_renews: bool = True,
    annual_value_nok: Decimal | None = None,
    status: str = "aktiv",
    notes: str | None = None,
) -> CompanyContract:
    title_clean = title.strip()
    cp_clean = counterparty_name.strip()
    if not title_clean or not cp_clean:
        raise InvalidAvtalerDataError("Tittel og motpart må fylles ut")
    kind = contract_kind.strip().lower()
    if kind not in VALID_CONTRACT_KINDS:
        raise InvalidAvtalerDataError(f"Ukjent avtaletype: {contract_kind!r}")
    st = status.strip().lower()
    if st not in VALID_CONTRACT_STATUSES:
        raise InvalidAvtalerDataError(f"Ukjent avtalestatus: {status!r}")
    if end_date is not None and end_date < start_date:
        raise InvalidAvtalerDataError("Sluttdato kan ikke være før startdato")
    if notice_days < 0:
        raise InvalidAvtalerDataError("Oppsigelsesfrist (dager) kan ikke være negativ")
    val = _q2(annual_value_nok) if annual_value_nok is not None else None
    if val is not None and val < ZERO:
        raise InvalidAvtalerDataError("Årlig avtaleverdi kan ikke være negativ")
    if party_id is not None:
        await party_service.get_party(db, company=company, party_pk=party_id)

    row = CompanyContract(
        company_id=company.id,
        title=title_clean,
        counterparty_name=cp_clean,
        party_id=party_id,
        contract_kind=kind,
        start_date=start_date,
        end_date=end_date,
        notice_days=notice_days,
        auto_renews=auto_renews,
        annual_value_nok=val,
        status=st,
        notes=notes.strip() if notes and notes.strip() else None,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def update_contract(
    db: AsyncSession,
    *,
    company: Company,
    contract_id: int,
    title: str | None = None,
    counterparty_name: str | None = None,
    contract_kind: str | None = None,
    end_date: date | None = None,
    clear_end_date: bool = False,
    notice_days: int | None = None,
    auto_renews: bool | None = None,
    annual_value_nok: Decimal | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> CompanyContract:
    row = await get_contract(db, company=company, contract_id=contract_id)
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            raise InvalidAvtalerDataError("Tittel må fylles ut")
        row.title = cleaned
    if counterparty_name is not None:
        cleaned_cp = counterparty_name.strip()
        if not cleaned_cp:
            raise InvalidAvtalerDataError("Motpart må fylles ut")
        row.counterparty_name = cleaned_cp
    if contract_kind is not None:
        k = contract_kind.strip().lower()
        if k not in VALID_CONTRACT_KINDS:
            raise InvalidAvtalerDataError(f"Ukjent avtaletype: {contract_kind!r}")
        row.contract_kind = k
    if clear_end_date:
        row.end_date = None
    elif end_date is not None:
        if end_date < row.start_date:
            raise InvalidAvtalerDataError("Sluttdato kan ikke være før startdato")
        row.end_date = end_date
    if notice_days is not None:
        if notice_days < 0:
            raise InvalidAvtalerDataError("Oppsigelsesfrist kan ikke være negativ")
        row.notice_days = notice_days
    if auto_renews is not None:
        row.auto_renews = auto_renews
    if annual_value_nok is not None:
        v = _q2(annual_value_nok)
        if v < ZERO:
            raise InvalidAvtalerDataError("Årlig avtaleverdi kan ikke være negativ")
        row.annual_value_nok = v
    if status is not None:
        st = status.strip().lower()
        if st not in VALID_CONTRACT_STATUSES:
            raise InvalidAvtalerDataError(f"Ukjent avtalestatus: {status!r}")
        row.status = st
    if notes is not None:
        row.notes = notes.strip() or None
    await db.flush()
    return row


async def delete_contract(db: AsyncSession, *, company: Company, contract_id: int) -> None:
    row = await get_contract(db, company=company, contract_id=contract_id)
    await db.delete(row)
    await db.flush()


async def list_renewal_alerts(
    db: AsyncSession,
    *,
    company: Company,
    within_days: int = 90,
    today: date | None = None,
) -> list[ContractAlert]:
    """Return active contracts whose notice deadline or end date falls within ``within_days``."""
    now = today or today_in_norway()
    contracts = await list_contracts(db, company=company)
    alerts: list[ContractAlert] = []
    for c in contracts:
        if c.status in {ContractStatus.OPPSAGT.value, ContractStatus.UTLOPT.value}:
            continue
        if c.end_date is None:
            continue
        notice_deadline = c.end_date - timedelta(days=c.notice_days)
        days_notice = (notice_deadline - now).days
        days_end = (c.end_date - now).days
        if days_notice <= within_days or days_end <= within_days:
            if days_notice < 0:
                severity = "forfalt"
            elif days_notice <= 30:
                severity = "haster"
            else:
                severity = "snart"
            alerts.append(
                ContractAlert(
                    contract=c,
                    notice_deadline=notice_deadline,
                    days_until_notice=days_notice,
                    days_until_end=days_end,
                    severity=severity,
                )
            )
    alerts.sort(key=lambda a: (a.notice_deadline, a.contract.id))
    return alerts


# --- 2. Property Leases (Utleieregister, KPI & fakturering) -----------------------------


async def list_leases(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[LeaseView]:
    query = (
        select(PropertyLease, Party)
        .join(Party, Party.id == PropertyLease.tenant_party_id)
        .where(PropertyLease.company_id == company.id, Party.company_id == company.id)
    )
    if active_only:
        query = query.where(PropertyLease.active.is_(True))
    query = query.order_by(
        PropertyLease.active.desc(), PropertyLease.property_name, PropertyLease.unit_label
    )
    rows = (await db.execute(query)).all()
    return [
        LeaseView(lease=lease, tenant_name=party.name, tenant_orgnr=party.orgnr)
        for lease, party in rows
    ]


async def get_lease(db: AsyncSession, *, company: Company, lease_id: int) -> LeaseView:
    row = (
        await db.execute(
            select(PropertyLease, Party)
            .join(Party, Party.id == PropertyLease.tenant_party_id)
            .where(
                PropertyLease.id == lease_id,
                PropertyLease.company_id == company.id,
                Party.company_id == company.id,
            )
        )
    ).one_or_none()
    if row is None:
        raise PropertyLeaseNotFoundError("finner ikke leieforholdet")
    lease, party = row
    return LeaseView(lease=lease, tenant_name=party.name, tenant_orgnr=party.orgnr)


async def create_lease(
    db: AsyncSession,
    *,
    company: Company,
    property_name: str,
    unit_label: str,
    tenant_party_id: int,
    start_date: date,
    end_date: date | None = None,
    monthly_rent_nok: Decimal,
    monthly_shared_cost_nok: Decimal = ZERO,
    vat_applicable: bool = False,
    deposit_amount_nok: Decimal = ZERO,
    deposit_account: str | None = None,
    cpi_base_index: Decimal = HUNDRED,
    active: bool = True,
) -> LeaseView:
    prop_clean = property_name.strip()
    unit_clean = unit_label.strip()
    if not prop_clean or not unit_clean:
        raise InvalidAvtalerDataError("Eiendomsnavn og enhet/lokale må fylles ut")
    if end_date is not None and end_date < start_date:
        raise InvalidAvtalerDataError("Sluttdato kan ikke være før startdato")

    rent = _q2(monthly_rent_nok)
    shared = _q2(monthly_shared_cost_nok)
    deposit = _q2(deposit_amount_nok)
    cpi = _q2(cpi_base_index)
    if rent < ZERO or shared < ZERO or deposit < ZERO:
        raise InvalidAvtalerDataError(
            "Husleie, felleskostnader og depositum kan ikke være negative"
        )
    if cpi <= ZERO:
        raise InvalidAvtalerDataError("KPI-basisindeks må være større enn null")

    tenant = await party_service.get_party(db, company=company, party_pk=tenant_party_id)
    if tenant.party_type is not PartyType.KUNDE:
        raise InvalidAvtalerDataError("Leietaker må være registrert som kunde i kunderegisteret")

    cleaned_dep_acc: str | None = None
    if deposit_account and deposit_account.strip():
        cleaned_dep_acc = validate_bank_account(deposit_account)

    lease = PropertyLease(
        company_id=company.id,
        property_name=prop_clean,
        unit_label=unit_clean,
        tenant_party_id=tenant.id,
        start_date=start_date,
        end_date=end_date,
        monthly_rent_nok=rent,
        monthly_shared_cost_nok=shared,
        vat_applicable=vat_applicable,
        deposit_amount_nok=deposit,
        deposit_account=cleaned_dep_acc,
        cpi_base_index=cpi,
        active=active,
    )
    db.add(lease)
    await db.flush()
    return LeaseView(lease=lease, tenant_name=tenant.name, tenant_orgnr=tenant.orgnr)


async def update_lease(
    db: AsyncSession,
    *,
    company: Company,
    lease_id: int,
    property_name: str | None = None,
    unit_label: str | None = None,
    end_date: date | None = None,
    monthly_rent_nok: Decimal | None = None,
    monthly_shared_cost_nok: Decimal | None = None,
    vat_applicable: bool | None = None,
    deposit_amount_nok: Decimal | None = None,
    deposit_account: str | None = None,
    cpi_base_index: Decimal | None = None,
    active: bool | None = None,
) -> LeaseView:
    view = await get_lease(db, company=company, lease_id=lease_id)
    lease = view.lease
    if property_name is not None:
        cleaned = property_name.strip()
        if not cleaned:
            raise InvalidAvtalerDataError("Eiendomsnavn må fylles ut")
        lease.property_name = cleaned
    if unit_label is not None:
        cleaned_u = unit_label.strip()
        if not cleaned_u:
            raise InvalidAvtalerDataError("Enhet/lokale må fylles ut")
        lease.unit_label = cleaned_u
    if end_date is not None:
        if end_date < lease.start_date:
            raise InvalidAvtalerDataError("Sluttdato kan ikke være før startdato")
        lease.end_date = end_date
    if monthly_rent_nok is not None:
        r = _q2(monthly_rent_nok)
        if r < ZERO:
            raise InvalidAvtalerDataError("Husleie kan ikke være negativ")
        lease.monthly_rent_nok = r
    if monthly_shared_cost_nok is not None:
        sc = _q2(monthly_shared_cost_nok)
        if sc < ZERO:
            raise InvalidAvtalerDataError("Felleskostnader kan ikke være negative")
        lease.monthly_shared_cost_nok = sc
    if vat_applicable is not None:
        lease.vat_applicable = vat_applicable
    if deposit_amount_nok is not None:
        dep = _q2(deposit_amount_nok)
        if dep < ZERO:
            raise InvalidAvtalerDataError("Depositum kan ikke være negativt")
        lease.deposit_amount_nok = dep
    if deposit_account is not None:
        lease.deposit_account = (
            validate_bank_account(deposit_account) if deposit_account.strip() else None
        )
    if cpi_base_index is not None:
        c = _q2(cpi_base_index)
        if c <= ZERO:
            raise InvalidAvtalerDataError("KPI-basisindeks må være større enn null")
        lease.cpi_base_index = c
    if active is not None:
        lease.active = active
    await db.flush()
    return LeaseView(lease=lease, tenant_name=view.tenant_name, tenant_orgnr=view.tenant_orgnr)


async def delete_lease(db: AsyncSession, *, company: Company, lease_id: int) -> None:
    view = await get_lease(db, company=company, lease_id=lease_id)
    await db.delete(view.lease)
    await db.flush()


async def adjust_lease_cpi(
    db: AsyncSession,
    *,
    company: Company,
    lease_id: int,
    new_cpi_index: Decimal,
    adjustment_date: date | None = None,
    share_percent: Decimal = HUNDRED,
    apply: bool = False,
) -> CpiAdjustmentResult:
    """Calculate (and optionally apply) KPI/CPI rent indexation (husleieloven § 4-2)."""
    view = await get_lease(db, company=company, lease_id=lease_id)
    lease = view.lease
    new_idx = _q2(new_cpi_index)
    share = _q2(share_percent)
    if new_idx <= ZERO:
        raise InvalidAvtalerDataError("Ny KPI-indeks må være større enn null")
    if share <= ZERO or share > HUNDRED:
        raise InvalidAvtalerDataError("KPI-justeringsandel må være mellom 0,01 og 100 prosent")

    adj_date = adjustment_date or today_in_norway()
    old_idx = lease.cpi_base_index
    old_rent = lease.monthly_rent_nok

    raw_ratio = (new_idx - old_idx) / old_idx
    effective_change = raw_ratio * (share / HUNDRED)
    new_rent = _q2(old_rent * (Decimal("1") + effective_change))
    new_rent = max(new_rent, ZERO)
    change_nok = _q2(new_rent - old_rent)
    change_pct = _q2(effective_change * HUNDRED)

    if apply:
        lease.monthly_rent_nok = new_rent
        lease.cpi_base_index = new_idx
        lease.last_adjusted_on = adj_date
        await db.flush()

    return CpiAdjustmentResult(
        lease_id=lease.id,
        old_monthly_rent_nok=old_rent,
        new_monthly_rent_nok=new_rent,
        change_nok=change_nok,
        change_percent=change_pct,
        old_cpi_index=old_idx,
        new_cpi_index=new_idx,
        share_percent=share,
        adjustment_date=adj_date,
        applied=apply,
    )


async def generate_monthly_rent_invoices(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    due_date: date | None = None,
    lease_ids: Sequence[int] | None = None,
) -> RentInvoiceBatchResult:
    """Create draft monthly rent invoices for active property leases (1-click generator)."""
    if not 2000 <= year <= 2100:
        raise InvalidAvtalerDataError("År må være mellom 2000 og 2100")
    if not 1 <= month <= 12:
        raise InvalidAvtalerDataError("Måned må være mellom 1 og 12")

    all_views = await list_leases(db, company=company, active_only=True)
    if lease_ids:
        wanted = set(lease_ids)
        targets = [v for v in all_views if v.lease.id in wanted]
    else:
        targets = all_views

    if not targets:
        raise InvalidAvtalerDataError("Fant ingen aktive leieforhold å fakturere husleie for")

    today = today_in_norway()
    delivery = date(year, month, 1)
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    resolved_due = due_date or (today + timedelta(days=14))
    month_name = _MONTH_NAMES_NB[month]
    is_vat_reg = vatstatus.registered_on(company, delivery)

    # Lock target leases in ascending ID order so concurrent clicks cannot
    # generate duplicate drafts or deadlock across overlapping lease sets.
    target_ids = sorted({v.lease.id for v in targets})
    await db.execute(
        select(PropertyLease.id)
        .where(PropertyLease.company_id == company.id, PropertyLease.id.in_(target_ids))
        .order_by(PropertyLease.id.asc())
        .with_for_update()
    )

    ref_by_lease = {v.lease.id: f"LEIE-{v.lease.id}-{year}-{month:02d}" for v in targets}
    note_by_lease = {
        v.lease.id: (
            f"Leieperiode {month_name} {year} - {v.lease.property_name} ({v.lease.unit_label})"
        )
        for v in targets
    }
    existing_docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.document_type == DocumentType.FAKTURA,
                or_(
                    SalesDocument.sales_order_reference.in_(list(ref_by_lease.values())),
                    (
                        (SalesDocument.delivery_date == delivery)
                        & SalesDocument.note.in_(list(note_by_lease.values()))
                    ),
                ),
            )
        )
    )
    issued_existing_ids = [d.id for d in existing_docs if d.status is InvoiceStatus.UTSTEDT]
    fully_credited_ids: set[int] = set()
    if issued_existing_ids:
        summaries = await faktura_service.credit_summaries(db, issued_existing_ids)
        for doc_row in existing_docs:
            if doc_row.status is InvoiceStatus.UTSTEDT:
                summary = summaries.get(doc_row.id)
                if (
                    summary is not None
                    and summary.credited_amount >= invoice_totals(doc_row).payable > ZERO
                ):
                    fully_credited_ids.add(doc_row.id)

    active_existing = [d for d in existing_docs if d.id not in fully_credited_ids]
    billed_refs = {d.sales_order_reference for d in active_existing if d.sales_order_reference}
    billed_party_notes = {
        (d.party_id, d.note) for d in active_existing if d.delivery_date == delivery and d.note
    }

    items: list[RentInvoiceItem] = []
    total_net = ZERO
    skipped_not_started = 0
    skipped_ended = 0
    skipped_duplicate = 0

    for view in targets:
        lease = view.lease
        if lease.start_date > period_end:
            skipped_not_started += 1
            continue
        if lease.end_date is not None and lease.end_date < delivery:
            skipped_ended += 1
            continue
        if lease.monthly_rent_nok <= ZERO and lease.monthly_shared_cost_nok <= ZERO:
            continue
        period_ref = ref_by_lease[lease.id]
        period_note = note_by_lease[lease.id]
        if period_ref in billed_refs or (lease.tenant_party_id, period_note) in billed_party_notes:
            skipped_duplicate += 1
            continue

        if lease.vat_applicable:
            if not is_vat_reg:
                raise InvalidAvtalerDataError(
                    f"Leieforholdet {lease.property_name} ({lease.unit_label}) er merket "
                    "mva-pliktig (frivillig registrert), men selskapet er ikke mva-registrert."
                )
            tax_code = "3"
        else:
            tax_code = "6" if is_vat_reg else "0"

        lines: list[LineInput] = []
        if lease.monthly_rent_nok > ZERO:
            lines.append(
                LineInput(
                    description=(
                        f"Husleie {lease.property_name} - {lease.unit_label} ({month_name} {year})"
                    ),
                    quantity=Decimal("1"),
                    unit_price=lease.monthly_rent_nok,
                    tax_code=tax_code,
                    unit_code="MON",
                )
            )
        if lease.monthly_shared_cost_nok > ZERO:
            lines.append(
                LineInput(
                    description=(
                        f"Felleskostnader {lease.property_name} - {lease.unit_label} "
                        f"({month_name} {year})"
                    ),
                    quantity=Decimal("1"),
                    unit_price=lease.monthly_shared_cost_nok,
                    tax_code=tax_code,
                    unit_code="MON",
                )
            )

        draft = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=lease.tenant_party_id,
            delivery_date=delivery,
            due_date=resolved_due,
            sales_order_reference=period_ref,
            note=period_note,
            lines=lines,
            today=today,
        )
        billed_refs.add(period_ref)
        net = _q2(lease.monthly_rent_nok + lease.monthly_shared_cost_nok)
        total_net = _q2(total_net + net)
        items.append(
            RentInvoiceItem(
                lease_id=lease.id,
                property_name=lease.property_name,
                unit_label=lease.unit_label,
                tenant_party_id=lease.tenant_party_id,
                tenant_name=view.tenant_name,
                document_id=draft.id,
                tax_code=tax_code,
                net_amount_nok=net,
            )
        )

    if not items:
        if skipped_duplicate > 0:
            raise InvalidAvtalerDataError(
                f"Husleie for {month_name} {year} er allerede fakturert for de valgte "
                "leieforholdene"
            )
        if skipped_ended > 0 and skipped_not_started > 0:
            raise InvalidAvtalerDataError(
                f"Ingen valgte leieforhold løper i {month_name} {year} "
                "(leieforholdene har ikke startet ennå eller har utløpt)"
            )
        if skipped_not_started > 0:
            raise InvalidAvtalerDataError(
                f"Ingen valgte leieforhold har startet i {month_name} {year} "
                "(startdato er ikke nådd)"
            )
        if skipped_ended > 0:
            raise InvalidAvtalerDataError(
                f"Ingen valgte leieforhold løper i {month_name} {year} (sluttdato er passert)"
            )
        raise InvalidAvtalerDataError("Ingen aktive leieforhold har husleie eller felleskostnader")

    return RentInvoiceBatchResult(
        year=year,
        month=month,
        created_count=len(items),
        total_net_nok=total_net,
        items=tuple(items),
    )


# --- 3. Control & HMS Checklists --------------------------------------------------------


async def _verify_project(db: AsyncSession, company: Company, project_id: int | None) -> None:
    if project_id is None:
        return
    exists = await db.scalar(
        select(Project.id).where(Project.id == project_id, Project.company_id == company.id)
    )
    if exists is None:
        raise InvalidAvtalerDataError("Finner ikke oppgitt prosjekt i dette selskapet")


async def list_checklists(
    db: AsyncSession,
    *,
    company: Company,
    checklist_kind: str | None = None,
    project_id: int | None = None,
) -> list[ControlChecklist]:
    query = (
        select(ControlChecklist)
        .options(selectinload(ControlChecklist.items))
        .where(ControlChecklist.company_id == company.id)
    )
    if checklist_kind:
        query = query.where(ControlChecklist.checklist_kind == checklist_kind.strip().lower())
    if project_id is not None:
        query = query.where(ControlChecklist.project_id == project_id)
    query = query.order_by(ControlChecklist.created_at.desc(), ControlChecklist.id.desc())
    return list(await db.scalars(query))


async def get_checklist(
    db: AsyncSession, *, company: Company, checklist_id: int
) -> ControlChecklist:
    row = await db.scalar(
        select(ControlChecklist)
        .options(selectinload(ControlChecklist.items))
        .where(
            ControlChecklist.id == checklist_id,
            ControlChecklist.company_id == company.id,
        )
    )
    if row is None:
        raise ControlChecklistNotFoundError("finner ikke kontrollskjemaet")
    return row


async def create_checklist(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    title: str,
    checklist_kind: str = ChecklistKind.HMS.value,
    project_id: int | None = None,
    prompts: Sequence[str] = (),
) -> ControlChecklist:
    cleaned_title = title.strip()
    if not cleaned_title:
        raise InvalidAvtalerDataError("Tittel på kontrollskjemaet må fylles ut")
    kind = checklist_kind.strip().lower()
    if kind not in VALID_CHECKLIST_KINDS:
        raise InvalidAvtalerDataError(f"Ukjent skjematype: {checklist_kind!r}")
    await _verify_project(db, company, project_id)

    checklist = ControlChecklist(
        company_id=company.id,
        checklist_kind=kind,
        title=cleaned_title,
        project_id=project_id,
        status=ChecklistStatus.APEN.value,
        created_by_user_id=user_id,
    )
    db.add(checklist)
    await db.flush()

    for idx, raw_prompt in enumerate(prompts, start=1):
        prompt = raw_prompt.strip()
        if not prompt:
            continue
        item = ControlChecklistItem(
            company_id=company.id,
            checklist_id=checklist.id,
            prompt=prompt[:300],
            result=ChecklistItemResult.VENTER.value,
            sort_order=idx,
        )
        db.add(item)
    await db.flush()
    return await get_checklist(db, company=company, checklist_id=checklist.id)


async def create_hms_starter_checklist(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    title: str | None = None,
    project_id: int | None = None,
) -> ControlChecklist:
    """Create a Norwegian statutory HMS vernerunde / internkontroll starter checklist."""
    today = today_in_norway()
    resolved_title = (
        title.strip()
        if title and title.strip()
        else f"HMS vernerunde og internkontroll ({today.strftime('%d.%m.%Y')})"
    )
    return await create_checklist(
        db,
        company=company,
        user_id=user_id,
        title=resolved_title,
        checklist_kind=ChecklistKind.HMS.value,
        project_id=project_id,
        prompts=HMS_STARTER_PROMPTS,
    )


async def update_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    item_id: int,
    result: str,
    comment: str | None = None,
) -> ControlChecklistItem:
    await get_checklist(db, company=company, checklist_id=checklist_id)
    cleaned_result = result.strip().lower()
    if cleaned_result not in VALID_CHECKLIST_RESULTS:
        raise InvalidAvtalerDataError(f"Ukjent kontrollresultat: {result!r}")
    item = await db.scalar(
        select(ControlChecklistItem).where(
            ControlChecklistItem.id == item_id,
            ControlChecklistItem.checklist_id == checklist_id,
            ControlChecklistItem.company_id == company.id,
        )
    )
    if item is None:
        raise ControlChecklistItemNotFoundError("finner ikke kontrollpunktet")
    item.result = cleaned_result
    if comment is not None:
        item.comment = comment.strip() or None
    await db.flush()
    return item


async def sign_checklist(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    signed_by_name: str,
    status: str = ChecklistStatus.GODKJENT.value,
) -> ControlChecklist:
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    signer = signed_by_name.strip()
    if not signer:
        raise InvalidAvtalerDataError("Navn på den som signerer må fylles ut")
    st = status.strip().lower()
    if st not in VALID_CHECKLIST_STATUSES or st == ChecklistStatus.APEN.value:
        raise InvalidAvtalerDataError(
            "Signering må sette status til 'godkjent' eller 'avvik_lukket'"
        )
    pending = [i for i in checklist.items if i.result == ChecklistItemResult.VENTER.value]
    if pending:
        raise InvalidAvtalerDataError(
            f"Kan ikke signere kontrollskjemaet: {len(pending)} punkt(er) står som 'venter'."
        )
    checklist.status = st
    checklist.signed_by_name = signer
    checklist.signed_at = utc_now()
    await db.flush()
    return checklist


async def delete_checklist(db: AsyncSession, *, company: Company, checklist_id: int) -> None:
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    await db.delete(checklist)
    await db.flush()
