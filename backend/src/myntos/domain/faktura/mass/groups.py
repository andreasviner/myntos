"""Customer groups and atomic mass draft invoicing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.portal_errors import (
    CustomerGroupNotFoundError,
    DuplicateCustomerGroupError,
    InvalidCustomerGroupError,
)
from myntos.domain.faktura.portal_models import CustomerGroup, CustomerGroupMember
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.service._common import _MAX_PG_INT32
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, Party, PartyType


def _require_valid_group_id(group_id: int) -> None:
    """Reject out-of-range int32 PKs as 404 before querying PostgreSQL ``INT4`` columns."""
    if group_id < 1 or group_id > _MAX_PG_INT32:
        raise CustomerGroupNotFoundError("finner ikke kundegruppen")


async def list_customer_groups(db: AsyncSession, *, company: Company) -> list[CustomerGroup]:
    """List all customer groups for ``company`` with members and parties eagerly loaded."""
    rows = await db.scalars(
        select(CustomerGroup)
        .options(selectinload(CustomerGroup.members).selectinload(CustomerGroupMember.party))
        .where(CustomerGroup.company_id == company.id)
        .order_by(CustomerGroup.name.asc(), CustomerGroup.id.asc())
    )
    return list(rows)


async def get_customer_group(db: AsyncSession, *, company: Company, group_id: int) -> CustomerGroup:
    """Fetch one customer group strictly scoped to ``company`` (404 otherwise)."""
    _require_valid_group_id(group_id)
    group = await db.scalar(
        select(CustomerGroup)
        .options(selectinload(CustomerGroup.members).selectinload(CustomerGroupMember.party))
        .where(CustomerGroup.id == group_id, CustomerGroup.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if group is None:
        raise CustomerGroupNotFoundError("finner ikke kundegruppen")
    return group


def _validate_group_fields(
    name: str, description: str | None, default_payment_terms_days: int
) -> tuple[str, str | None, int]:
    clean_name = strip_illegal_xml_chars(name).strip()
    if not clean_name:
        raise InvalidCustomerGroupError("navn på kundegruppe kan ikke være tomt")
    if len(clean_name) > 120:
        raise InvalidCustomerGroupError("navn på kundegruppe kan ikke være lengre enn 120 tegn")
    clean_desc = strip_illegal_xml_chars(description or "").strip()[:500] or None
    if not (0 <= default_payment_terms_days <= 365):
        raise InvalidCustomerGroupError("standard betalingsfrist må være mellom 0 og 365 dager")
    return clean_name, clean_desc, default_payment_terms_days


async def _group_name_exists(
    db: AsyncSession, *, company_id: int, name: str, exclude_id: int | None = None
) -> bool:
    """Unicode-safe case-insensitive duplicate check (handles Norwegian Æ/Ø/Å on SQLite too)."""
    target = name.casefold()
    query = select(CustomerGroup.id, CustomerGroup.name).where(
        CustomerGroup.company_id == company_id
    )
    if exclude_id is not None:
        query = query.where(CustomerGroup.id != exclude_id)
    rows = (await db.execute(query)).all()
    return any(row.name.casefold() == target for row in rows)


async def create_customer_group(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    description: str | None = None,
    default_payment_terms_days: int = 14,
) -> CustomerGroup:
    """Create a named customer group inside ``company``."""
    clean_name, clean_desc, terms = _validate_group_fields(
        name, description, default_payment_terms_days
    )
    # Serialize per-company group creation (FOR NO KEY UPDATE) so concurrent
    # requests differing only in casing (including Norwegian Æ/Ø/Å) cannot race
    # past the case-insensitive check against the case-sensitive unique index.
    locked_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    if await _group_name_exists(db, company_id=company.id, name=clean_name):
        raise DuplicateCustomerGroupError(f"det finnes allerede en kundegruppe kalt «{clean_name}»")

    now = utc_now()
    group = CustomerGroup(
        company_id=company.id,
        name=clean_name,
        description=clean_desc,
        default_payment_terms_days=terms,
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(group)
            await db.flush()
    except IntegrityError as exc:
        raise DuplicateCustomerGroupError(
            f"det finnes allerede en kundegruppe kalt «{clean_name}»"
        ) from exc
    return await get_customer_group(db, company=company, group_id=group.id)


async def update_customer_group(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    name: str | None = None,
    description: str | None = None,
    description_set: bool = False,
    default_payment_terms_days: int | None = None,
) -> CustomerGroup:
    """Update a customer group belonging to ``company``."""
    # Canonical lock order: Company (FOR NO KEY UPDATE) -> CustomerGroup (FOR UPDATE)
    # serializes case-insensitive rename uniqueness without deadlocking child FK inserts.
    locked_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    _require_valid_group_id(group_id)
    await db.execute(
        select(CustomerGroup.id)
        .where(CustomerGroup.id == group_id, CustomerGroup.company_id == company.id)
        .with_for_update()
    )
    group = await get_customer_group(db, company=company, group_id=group_id)
    next_name = name if name is not None else group.name
    next_desc = description if description_set else group.description
    next_terms = (
        default_payment_terms_days
        if default_payment_terms_days is not None
        else group.default_payment_terms_days
    )
    clean_name, clean_desc, terms = _validate_group_fields(next_name, next_desc, next_terms)

    if clean_name.casefold() != group.name.casefold() and await _group_name_exists(
        db, company_id=company.id, name=clean_name, exclude_id=group.id
    ):
        raise DuplicateCustomerGroupError(f"det finnes allerede en kundegruppe kalt «{clean_name}»")

    group.name = clean_name
    group.description = clean_desc
    group.default_payment_terms_days = terms
    group.updated_at = utc_now()
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        raise DuplicateCustomerGroupError(
            f"det finnes allerede en kundegruppe kalt «{clean_name}»"
        ) from exc
    return await get_customer_group(db, company=company, group_id=group.id)


async def delete_customer_group(db: AsyncSession, *, company: Company, group_id: int) -> None:
    """Delete a customer group and its membership links (never deletes customers)."""
    group = await get_customer_group(db, company=company, group_id=group_id)
    await db.delete(group)
    await db.flush()


async def add_group_members(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    party_ids: Sequence[int],
) -> CustomerGroup:
    """Idempotently add registered customers of ``company`` to a customer group."""
    _require_valid_group_id(group_id)
    await db.execute(
        select(CustomerGroup.id)
        .where(CustomerGroup.id == group_id, CustomerGroup.company_id == company.id)
        .with_for_update()
    )
    group = await get_customer_group(db, company=company, group_id=group_id)
    if not party_ids:
        raise InvalidCustomerGroupError("velg minst en kunde å legge til i gruppen")

    existing_party_ids = {member.party_id for member in group.members}
    now = utc_now()
    for raw_party_id in dict.fromkeys(party_ids):
        party = await party_service.get_party(db, company=company, party_pk=raw_party_id)
        if party.party_type is not PartyType.KUNDE:
            raise InvalidCustomerGroupError(
                f"«{party.name}» er registrert som leverandør; "
                "bare kunder kan legges i kundegrupper"
            )
        if party.id not in existing_party_ids:
            try:
                async with db.begin_nested():
                    db.add(
                        CustomerGroupMember(
                            company_id=company.id,
                            group_id=group.id,
                            party_id=party.id,
                            added_at=now,
                        )
                    )
                    await db.flush()
            except IntegrityError:
                pass
            existing_party_ids.add(party.id)

    group.updated_at = now
    await db.flush()
    return await get_customer_group(db, company=company, group_id=group.id)


async def remove_group_member(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    party_id: int,
) -> None:
    """Remove one customer from a customer group belonging to ``company``."""
    group = await get_customer_group(db, company=company, group_id=group_id)
    if party_id < 1 or party_id > _MAX_PG_INT32:
        raise CustomerGroupNotFoundError("kunden er ikke medlem av denne kundegruppen")
    member = await db.scalar(
        select(CustomerGroupMember).where(
            CustomerGroupMember.company_id == company.id,
            CustomerGroupMember.group_id == group.id,
            CustomerGroupMember.party_id == party_id,
        )
    )
    if member is None:
        raise CustomerGroupNotFoundError("kunden er ikke medlem av denne kundegruppen")
    await db.delete(member)
    group.updated_at = utc_now()
    await db.flush()


def _resolve_mass_buyer_is_business(
    customer: Party,
    *,
    buyer_is_business: bool | None = None,
    customer_buyer_is_business: Mapping[int, bool] | None = None,
) -> bool:
    """Resolve ``buyer_is_business`` per customer for mass draft invoicing safely.

    Precedence:
    1. Customers with a registered ``orgnr`` are always businesses (``True``).
    2. Explicit per-customer override in ``customer_buyer_is_business``.
    3. Stored customer classification ``customer.is_business`` when set.
    4. Group-level ``buyer_is_business`` override when supplied.
    5. Safe default ``True`` (matching single-invoice draft creation) so
       business customers missing an ``orgnr`` never silently bypass the
       1 January 2027 mandatory B2B e-invoice rule (lov 19. juni 2026 nr. 39).
    """
    if customer.orgnr:
        return True
    if customer_buyer_is_business is not None and customer.id in customer_buyer_is_business:
        return bool(customer_buyer_is_business[customer.id])
    if customer.is_business is not None:
        return bool(customer.is_business)
    if buyer_is_business is not None:
        return bool(buyer_is_business)
    return True


async def create_mass_invoice_drafts(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    lines: Sequence[LineInput],
    due_days: int | None = None,
    delivery_date: date | None = None,
    delivery_place: str | None = None,
    order_reference: str | None = None,
    note: str | None = None,
    language: str | None = None,
    currency_code: str = "NOK",
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    buyer_is_business: bool | None = None,
    customer_buyer_is_business: Mapping[int, bool] | None = None,
    today: date | None = None,
) -> tuple[CustomerGroup, list[SalesDocument]]:
    """Create one draft :class:`SalesDocument` per customer in ``group_id`` atomically.

    Never auto-issues or posts to the ledger: every generated invoice lands as a
    normal ``utkast`` for human review under Faktura. Resolves each customer's
    ``buyer_is_business`` via :func:`_resolve_mass_buyer_is_business` and
    persists any explicit per-customer answer onto ``Party.is_business`` when
    previously unset so private customers are remembered on future runs while
    unclassified customers still default safely to ``True`` for 2027 B2B rules.
    """
    group = await get_customer_group(db, company=company, group_id=group_id)
    if not lines:
        raise InvalidCustomerGroupError("massefakturering krever minst en fakturalinje")

    customers: list[Party] = sorted(
        [m.party for m in group.members if m.party.party_type is PartyType.KUNDE],
        key=lambda p: (p.name.lower(), p.id),
    )
    if not customers:
        raise InvalidCustomerGroupError(
            f"kundegruppen «{group.name}» har ingen kunder å opprette fakturautkast for"
        )

    effective_due_days = group.default_payment_terms_days if due_days is None else due_days
    if not (0 <= effective_due_days <= 365):
        raise InvalidCustomerGroupError("betalingsfrist (dager) må være mellom 0 og 365")

    ref_day = today or today_in_norway()
    computed_due_date = ref_day + timedelta(days=effective_due_days)

    drafts: list[SalesDocument] = []
    for customer in customers:
        resolved_is_business = _resolve_mass_buyer_is_business(
            customer,
            buyer_is_business=buyer_is_business,
            customer_buyer_is_business=customer_buyer_is_business,
        )
        if (
            not customer.orgnr
            and customer_buyer_is_business is not None
            and customer.id in customer_buyer_is_business
            and customer.is_business is None
        ):
            customer.is_business = resolved_is_business
        draft = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=customer.id,
            buyer_is_business=resolved_is_business,
            delivery_date=delivery_date,
            delivery_place=delivery_place,
            due_date=computed_due_date,
            order_reference=order_reference,
            note=note,
            language=language,
            currency_code=currency_code,
            exchange_rate=exchange_rate,
            exchange_rate_date=exchange_rate_date,
            lines=lines,
            today=ref_day,
        )
        drafts.append(draft)

    await db.flush()
    return group, drafts
