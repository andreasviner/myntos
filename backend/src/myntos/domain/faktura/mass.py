"""Customer groups, mass draft invoicing, scheduled auto-purring plans, and
debt-collection (inkasso) hand-off bundles.

Key accounting invariants:
- Mass invoicing **always** creates draft :class:`SalesDocument` rows
  (``status = utkast``) in one atomic transaction; it never auto-issues or
  posts silently to the general ledger.
- Auto-purring plans enforce Norwegian statutory intervals (inkassoforskriften
  §§ 1-2/1-3 and inkassoloven § 9) and delegate every actual reminder creation
  to :mod:`myntos.domain.faktura.reminders`.
- Debt-collection hand-off bundles compute exact remaining principal, prior
  statutory fees/interest, and unbilled accrued default interest using ``Decimal``
  arithmetic and flag whether the mandatory 14-day ``inkassovarsel`` deadline
  under inkassoloven § 10 has elapsed.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.doc_mail import is_eea_doc_mail_configured
from myntos.core.formatting import filename_orgnr
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState, today_in_norway
from myntos.domain.faktura.portal_errors import (
    CustomerGroupNotFoundError,
    DuplicateCustomerGroupError,
    InvalidAutoPurringPlanError,
    InvalidCustomerGroupError,
)
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    CustomerGroup,
    CustomerGroupMember,
    DocumentEmailKind,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.storage.base import DocumentStorage

_MIN_STATUTORY_DAYS: Final = reminder_service.MIN_DAYS_BEFORE_FEE  # 14 days
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: str | None) -> str:
    """Protect Norwegian CSV exports against spreadsheet formula injection."""
    if not value:
        return ""
    cleaned = value.replace("\r", " ").replace("\n", " ").strip()
    if cleaned and cleaned[0] in _FORMULA_PREFIXES:
        return f"'{cleaned}"
    return cleaned


def _norwegian_decimal(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):.2f}".replace(".", ",")


# --- Customer Groups --------------------------------------------------------------------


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
    clean_name = name.strip()
    if not clean_name:
        raise InvalidCustomerGroupError("navn på kundegruppe kan ikke være tomt")
    if len(clean_name) > 120:
        raise InvalidCustomerGroupError("navn på kundegruppe kan ikke være lengre enn 120 tegn")
    clean_desc = (description or "").strip()[:500] or None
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
    db.add(group)
    await db.flush()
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
    await db.flush()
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
            db.add(
                CustomerGroupMember(
                    company_id=company.id,
                    group_id=group.id,
                    party_id=party.id,
                    added_at=now,
                )
            )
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


# --- Mass Draft Invoicing ---------------------------------------------------------------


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
    today: date | None = None,
) -> tuple[CustomerGroup, list[SalesDocument]]:
    """Create one draft :class:`SalesDocument` per customer in ``group_id`` atomically.

    Never auto-issues or posts to the ledger: every generated invoice lands as a
    normal ``utkast`` for human review under Faktura.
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
        draft = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=customer.id,
            buyer_is_business=bool(customer.orgnr),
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


# --- Scheduled Auto-Purring Plans -------------------------------------------------------


@dataclass(frozen=True)
class AutoPurringPlanView:
    company_id: int
    enabled: bool
    reminder_days_after_due: int
    purring_days_after_due: int
    inkassovarsel_days_after_due: int
    include_default_interest: bool
    auto_email_via_eea: bool
    updated_at: datetime | None


@dataclass(frozen=True)
class DueAutoPurringItem:
    document_id: int
    document_number: str
    buyer_name: str
    due_date: date
    days_overdue: int
    recommended_kind: ReminderKind
    sequence_no: int
    new_due_date: date
    principal_amount: Decimal
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    allowed: bool
    blocking_reason: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class AutoPurringPreviewResult:
    plan: AutoPurringPlanView
    as_of_date: date
    items: tuple[DueAutoPurringItem, ...]


@dataclass(frozen=True)
class CreatedAutoPurringRecord:
    document_id: int
    document_number: str
    buyer_name: str
    reminder_id: int
    kind: ReminderKind
    sequence_no: int
    fee_amount: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    voucher_no: str | None
    email_sent: bool
    email_error: str | None


@dataclass(frozen=True)
class AutoPurringRunResult:
    as_of_date: date
    created: tuple[CreatedAutoPurringRecord, ...]
    skipped_document_ids: tuple[int, ...]


def _plan_to_view(company_id: int, plan: AutoPurringPlan | None) -> AutoPurringPlanView:
    if plan is None:
        return AutoPurringPlanView(
            company_id=company_id,
            enabled=False,
            reminder_days_after_due=7,
            purring_days_after_due=15,
            inkassovarsel_days_after_due=30,
            include_default_interest=True,
            auto_email_via_eea=False,
            updated_at=None,
        )
    return AutoPurringPlanView(
        company_id=company_id,
        enabled=plan.enabled,
        reminder_days_after_due=plan.reminder_days_after_due,
        purring_days_after_due=plan.purring_days_after_due,
        inkassovarsel_days_after_due=plan.inkassovarsel_days_after_due,
        include_default_interest=plan.include_default_interest,
        auto_email_via_eea=plan.auto_email_via_eea,
        updated_at=as_utc(plan.updated_at),
    )


async def get_auto_purring_plan(db: AsyncSession, *, company: Company) -> AutoPurringPlanView:
    """Return the company's saved auto-purring plan or statutory defaults."""
    plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == company.id))
    return _plan_to_view(company.id, plan)


async def upsert_auto_purring_plan(
    db: AsyncSession,
    *,
    company: Company,
    enabled: bool,
    reminder_days_after_due: int,
    purring_days_after_due: int,
    inkassovarsel_days_after_due: int,
    include_default_interest: bool,
    auto_email_via_eea: bool,
    updated_by_user_id: int | None = None,
) -> AutoPurringPlanView:
    """Create or update the company's auto-purring plan, enforcing Norwegian 14-day rules."""
    if not (1 <= reminder_days_after_due <= 180):
        raise InvalidAutoPurringPlanError(
            "antall dager etter forfall for betalingspåminnelse må være mellom 1 og 180"
        )
    if purring_days_after_due < _MIN_STATUTORY_DAYS or purring_days_after_due > 365:
        raise InvalidAutoPurringPlanError(
            "purring med purregebyr kan tidligst planlegges 14 dager etter forfallsdato "
            "(inkassoforskriften § 1-2)"
        )
    if inkassovarsel_days_after_due < _MIN_STATUTORY_DAYS or inkassovarsel_days_after_due > 365:
        raise InvalidAutoPurringPlanError(
            "inkassovarsel kan tidligst planlegges 14 dager etter forfallsdato (inkassoloven § 9)"
        )
    if reminder_days_after_due >= purring_days_after_due:
        raise InvalidAutoPurringPlanError("betalingspåminnelse må komme før formell purring")
    if inkassovarsel_days_after_due < purring_days_after_due + _MIN_STATUTORY_DAYS:
        raise InvalidAutoPurringPlanError(
            "inkassovarsel må planlegges minst 14 dager etter formell purring for å overholde "
            "14-dagersfristen i inkassoforskriften § 1-3"
        )

    plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == company.id))
    now = utc_now()
    if plan is None:
        plan = AutoPurringPlan(
            company_id=company.id,
            enabled=enabled,
            reminder_days_after_due=reminder_days_after_due,
            purring_days_after_due=purring_days_after_due,
            inkassovarsel_days_after_due=inkassovarsel_days_after_due,
            include_default_interest=include_default_interest,
            auto_email_via_eea=auto_email_via_eea,
            updated_by_user_id=updated_by_user_id,
            updated_at=now,
        )
        db.add(plan)
    else:
        plan.enabled = enabled
        plan.reminder_days_after_due = reminder_days_after_due
        plan.purring_days_after_due = purring_days_after_due
        plan.inkassovarsel_days_after_due = inkassovarsel_days_after_due
        plan.include_default_interest = include_default_interest
        plan.auto_email_via_eea = auto_email_via_eea
        plan.updated_by_user_id = updated_by_user_id
        plan.updated_at = now

    await db.flush()
    return _plan_to_view(company.id, plan)


def _recommended_next_kind(
    *,
    plan: AutoPurringPlanView,
    days_overdue: int,
    records: list[reminder_service.ReminderRecord],
    as_of: date,
) -> ReminderKind | None:
    """Decide which reminder stage is next due under ``plan`` and Norwegian 14-day rules."""
    if days_overdue <= 0:
        return None
    sent_kinds = {rec.reminder.kind for rec in records}
    if ReminderKind.INKASSOVARSEL in sent_kinds:
        return None

    last_sent = max((rec.reminder.sent_date for rec in records), default=None)
    if last_sent is not None and last_sent >= as_of:
        return None

    if days_overdue >= plan.inkassovarsel_days_after_due:
        # Respect the 14-day waiting window after a formal purring so we never
        # escalate to inkassovarsel before the customer's statutory deadline expires.
        purring_dates = [
            rec.reminder.sent_date
            for rec in records
            if rec.reminder.kind is ReminderKind.PURRING and not rec.voucher_reversed
        ]
        if purring_dates and (as_of - max(purring_dates)).days < _MIN_STATUTORY_DAYS:
            return None
        return ReminderKind.INKASSOVARSEL

    if ReminderKind.PURRING not in sent_kinds and days_overdue >= plan.purring_days_after_due:
        return ReminderKind.PURRING

    if not records and days_overdue >= plan.reminder_days_after_due:
        return ReminderKind.BETALINGSPAMINNELSE

    return None


async def preview_due_auto_purring(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
) -> AutoPurringPreviewResult:
    """Preview all overdue invoices currently due for their next planned reminder stage."""
    as_of = today or today_in_norway()
    plan = await get_auto_purring_plan(db, company=company)

    overdue_docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines), selectinload(SalesDocument.party))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.due_date.is_not(None),
                SalesDocument.due_date < as_of,
            )
            .order_by(SalesDocument.due_date.asc(), SalesDocument.id.asc())
        )
    )
    if not overdue_docs:
        return AutoPurringPreviewResult(plan=plan, as_of_date=as_of, items=())

    settlement_map = await payment_service.settlements(db, company=company, documents=overdue_docs)
    items: list[DueAutoPurringItem] = []

    for doc in overdue_docs:
        settlement = settlement_map.get(doc.id)
        if settlement is None or settlement.outstanding <= ZERO:
            continue
        if settlement.state not in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            continue
        assert doc.due_date is not None  # noqa: S101 - filtered in SQL
        days_overdue = (as_of - doc.due_date).days
        records = await reminder_service._load_reminders(db, company=company, document_pk=doc.id)
        recommended = _recommended_next_kind(
            plan=plan, days_overdue=days_overdue, records=records, as_of=as_of
        )
        if recommended is None:
            continue

        include_interest = plan.include_default_interest and recommended in {
            ReminderKind.PURRING,
            ReminderKind.INKASSOVARSEL,
        }
        preview = reminder_service._evaluate_reminder(
            document=doc,
            settlement=settlement,
            records=records,
            kind=recommended,
            sent_date=as_of,
            new_due_date=None,
            fee_amount=None,
            include_interest=include_interest,
            interest_rate_override=None,
            today=as_of,
            strict=False,
        )
        items.append(
            DueAutoPurringItem(
                document_id=doc.id,
                document_number=doc.document_number or str(doc.id),
                buyer_name=doc.buyer_name,
                due_date=doc.due_date,
                days_overdue=days_overdue,
                recommended_kind=recommended,
                sequence_no=preview.sequence_no,
                new_due_date=preview.new_due_date,
                principal_amount=preview.principal_amount,
                fee_amount=preview.fee_amount,
                interest_amount=preview.interest_amount,
                total_amount=preview.total_amount,
                allowed=preview.allowed,
                blocking_reason=preview.blocking_reason,
                warnings=preview.warnings,
            )
        )

    return AutoPurringPreviewResult(plan=plan, as_of_date=as_of, items=tuple(items))


async def run_due_auto_purring(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_ids: Sequence[int] | None = None,
    recipient_emails: Mapping[int, str] | None = None,
    send_emails: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> AutoPurringRunResult:
    """Issue due reminders according to the company's auto-purring plan.

    Delegates every creation to :func:`myntos.domain.faktura.reminders.create_reminder`,
    archiving each PDF and posting balanced 1500/3900/8050 vouchers whenever
    purregebyr or forsinkelsesrente is non-zero.
    """
    as_of = today or today_in_norway()
    preview_result = await preview_due_auto_purring(db, company=company, today=as_of)
    selected_ids = set(document_ids) if document_ids is not None else None
    email_map = recipient_emails or {}

    created: list[CreatedAutoPurringRecord] = []
    skipped: list[int] = []
    pending_emails: list[tuple[int, int, str]] = []

    # Phase 1: create and persist every reminder first (each inside a savepoint)
    # so a validation failure on a later invoice can NEVER roll back reminders
    # whose formal legal notices were already emailed to customers.
    for item in preview_result.items:
        if selected_ids is not None and item.document_id not in selected_ids:
            continue
        if not item.allowed:
            skipped.append(item.document_id)
            continue

        include_interest = (
            preview_result.plan.include_default_interest
            and item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
        )
        from myntos.domain.faktura.errors import InvalidReminderError

        try:
            async with db.begin_nested():
                record = await reminder_service.create_reminder(
                    db,
                    storage,
                    company=company,
                    document_pk=item.document_id,
                    kind=item.recommended_kind,
                    sent_date=as_of,
                    include_interest=include_interest,
                    created_by_user_id=created_by_user_id,
                    today=as_of,
                )
        except InvalidReminderError:
            skipped.append(item.document_id)
            continue

        idx = len(created)
        should_email = send_emails or preview_result.plan.auto_email_via_eea
        target_email = email_map.get(item.document_id)
        email_error: str | None = None
        if should_email and target_email:
            if not is_eea_doc_mail_configured():
                email_error = "EØS-dokument-e-post er ikke konfigurert"
            else:
                pending_emails.append((idx, record.reminder.id, target_email))

        created.append(
            CreatedAutoPurringRecord(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                reminder_id=record.reminder.id,
                kind=record.reminder.kind,
                sequence_no=record.reminder.sequence_no,
                fee_amount=record.reminder.fee_amount,
                interest_amount=record.reminder.interest_amount,
                total_amount=record.reminder.total_amount,
                voucher_no=record.voucher_no,
                email_sent=False,
                email_error=email_error,
            )
        )

    # Phase 2: flush/commit persisted reminders before dispatching external emails.
    if pending_emails:
        await db.commit()
        for idx, reminder_id, target_email in pending_emails:
            log, _ = await portal_service.send_company_document_email(
                db,
                storage,
                company=company,
                document_kind=DocumentEmailKind.PURRING,
                document_ref_id=reminder_id,
                recipient_email=target_email,
                include_share_link=True,
                include_pdf=True,
                sent_by_user_id=created_by_user_id,
            )
            prev = created[idx]
            created[idx] = CreatedAutoPurringRecord(
                document_id=prev.document_id,
                document_number=prev.document_number,
                buyer_name=prev.buyer_name,
                reminder_id=prev.reminder_id,
                kind=prev.kind,
                sequence_no=prev.sequence_no,
                fee_amount=prev.fee_amount,
                interest_amount=prev.interest_amount,
                total_amount=prev.total_amount,
                voucher_no=prev.voucher_no,
                email_sent=log.status.value == "sendt",
                email_error=log.error_message,
            )

    return AutoPurringRunResult(
        as_of_date=as_of,
        created=tuple(created),
        skipped_document_ids=tuple(skipped),
    )


# --- Debt-Collection (Inkasso) Hand-off Bundle ------------------------------------------


@dataclass(frozen=True)
class InkassoReminderHistoryItem:
    sequence_no: int
    kind: ReminderKind
    sent_date: date
    new_due_date: date
    fee_amount: Decimal
    interest_amount: Decimal


@dataclass(frozen=True)
class InkassoCase:
    document_id: int
    document_number: str
    issue_date: date | None
    due_date: date | None
    days_overdue: int
    currency_code: str
    payment_reference: str | None
    debtor_name: str
    debtor_orgnr: str | None
    debtor_address_line: str | None
    debtor_postal_code: str | None
    debtor_city: str | None
    debtor_country: str
    original_amount: Decimal
    paid_amount: Decimal
    remaining_principal: Decimal
    booked_fees: Decimal
    booked_interest: Decimal
    accrued_unbilled_interest: Decimal
    statutory_interest_rate_percent: Decimal
    total_claim_amount: Decimal
    has_inkassovarsel: bool
    inkassovarsel_sent_date: date | None
    inkassovarsel_deadline: date | None
    ready_for_inkasso: bool
    warnings: tuple[str, ...]
    reminders: tuple[InkassoReminderHistoryItem, ...]


@dataclass(frozen=True)
class InkassoExportBundle:
    company_id: int
    exported_at: datetime
    as_of_date: date
    creditor_name: str
    creditor_orgnr: str | None
    creditor_bank_account: str | None
    creditor_iban: str | None
    total_principal: Decimal
    total_fees: Decimal
    total_interest: Decimal
    total_claim: Decimal
    cases: tuple[InkassoCase, ...]
    csv_filename: str
    csv_content: str


async def build_inkasso_export_bundle(
    db: AsyncSession,
    *,
    company: Company,
    document_ids: Sequence[int] | None = None,
    today: date | None = None,
) -> InkassoExportBundle:
    """Build a structured JSON + Norwegian semicolon CSV hand-off package for
    debt-collection agencies (Kravia, Kredinor, Intrum, Svea).

    Validates company ownership for every requested ``document_id`` (raising 404
    for another company's document) and checks inkassoloven §§ 9-10 readiness.
    """
    as_of = today or today_in_norway()
    documents: list[SalesDocument] = []
    if document_ids:
        for doc_id in dict.fromkeys(document_ids):
            doc = await faktura_service.get_document(db, company=company, document_pk=doc_id)
            documents.append(doc)
    else:
        documents = list(
            await db.scalars(
                select(SalesDocument)
                .options(selectinload(SalesDocument.lines), selectinload(SalesDocument.party))
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.due_date.is_not(None),
                    SalesDocument.due_date < as_of,
                )
                .order_by(SalesDocument.due_date.asc(), SalesDocument.id.asc())
            )
        )

    settlement_map = await payment_service.settlements(db, company=company, documents=documents)
    cases: list[InkassoCase] = []

    for doc in documents:
        if not doc.is_issued or doc.is_credit_note:
            continue
        settlement = settlement_map.get(doc.id)
        if settlement is None or settlement.outstanding <= ZERO:
            continue
        if settlement.state not in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            continue

        inv_total = invoice_totals(doc).payable
        principal = reminder_service._remaining_principal(inv_total, settlement)
        records = await reminder_service._load_reminders(db, company=company, document_pk=doc.id)
        active_records = [rec for rec in records if not rec.voucher_reversed]

        booked_fees = sum((rec.reminder.fee_amount for rec in active_records), start=ZERO)
        booked_interest = sum((rec.reminder.interest_amount for rec in active_records), start=ZERO)
        last_interest_date = max(
            (
                rec.reminder.sent_date
                for rec in active_records
                if rec.reminder.interest_amount > ZERO
            ),
            default=None,
        )

        days_overdue = (as_of - doc.due_date).days if doc.due_date is not None else 0
        if doc.due_date is not None and days_overdue > 0:
            base_date = (
                max(doc.due_date, last_interest_date)
                if last_interest_date is not None
                else doc.due_date
            )
            accrued_interest, _, eff_rate, _ = reminder_service.calculate_default_interest(
                principal,
                interest_from=base_date + timedelta(days=1),
                through=as_of,
            )
        else:
            eff_rate, _ = reminder_service.statutory_interest_rate_on(as_of)
            accrued_interest = ZERO

        inkasso_notices = [
            rec.reminder for rec in records if rec.reminder.kind is ReminderKind.INKASSOVARSEL
        ]
        latest_inkasso = inkasso_notices[-1] if inkasso_notices else None
        has_inkassovarsel = latest_inkasso is not None
        inkasso_deadline = latest_inkasso.new_due_date if latest_inkasso is not None else None
        inkasso_sent = latest_inkasso.sent_date if latest_inkasso is not None else None

        warnings: list[str] = []
        if not has_inkassovarsel:
            warnings.append(
                "Mangler sendt inkassovarsel (inkassoloven § 9). "
                "Send inkassovarsel med minst 14 dagers betalingsfrist før "
                "oversendelse til inkasso."
            )
        elif inkasso_deadline is not None and as_of <= inkasso_deadline:
            warnings.append(
                f"Betalingsfristen på inkassovarselet ({inkasso_deadline.isoformat()}) "
                "har ikke utløpt ennå (inkassoloven § 10)."
            )

        ready = has_inkassovarsel and (inkasso_deadline is not None and as_of > inkasso_deadline)
        total_claim = settlement.outstanding + accrued_interest

        cases.append(
            InkassoCase(
                document_id=doc.id,
                document_number=doc.document_number or str(doc.id),
                issue_date=doc.issue_date,
                due_date=doc.due_date,
                days_overdue=max(0, days_overdue),
                currency_code=(doc.currency_code or "NOK").upper(),
                payment_reference=doc.payment_reference,
                debtor_name=doc.buyer_name,
                debtor_orgnr=doc.buyer_orgnr,
                debtor_address_line=doc.buyer_address_line,
                debtor_postal_code=doc.buyer_postal_code,
                debtor_city=doc.buyer_city,
                debtor_country=doc.buyer_country,
                original_amount=inv_total,
                paid_amount=settlement.paid,
                remaining_principal=principal,
                booked_fees=booked_fees,
                booked_interest=booked_interest,
                accrued_unbilled_interest=accrued_interest,
                statutory_interest_rate_percent=(eff_rate * Decimal("100")).quantize(
                    Decimal("0.01")
                ),
                total_claim_amount=total_claim,
                has_inkassovarsel=has_inkassovarsel,
                inkassovarsel_sent_date=inkasso_sent,
                inkassovarsel_deadline=inkasso_deadline,
                ready_for_inkasso=ready,
                warnings=tuple(warnings),
                reminders=tuple(
                    InkassoReminderHistoryItem(
                        sequence_no=rec.reminder.sequence_no,
                        kind=rec.reminder.kind,
                        sent_date=rec.reminder.sent_date,
                        new_due_date=rec.reminder.new_due_date,
                        fee_amount=rec.reminder.fee_amount,
                        interest_amount=rec.reminder.interest_amount,
                    )
                    for rec in records
                ),
            )
        )

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Norwegian Excel / inkasso portal compatibility
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        [
            "Fakturanr",
            "Kundenavn",
            "OrgNr",
            "Adresse",
            "Postnr",
            "Poststed",
            "Land",
            "Fakturadato",
            "Forfallsdato",
            "DagerForfalt",
            "Valuta",
            "KID",
            "OpprinneligBelop",
            "Innbetalt",
            "RestHovedstol",
            "PaloptePurregebyr",
            "PalopteRenter",
            "PaloptIkkeFakturertRente",
            "TotaltKrav",
            "InkassovarselSendt",
            "InkassovarselFrist",
            "KlarForInkasso",
            "Merknad",
        ]
    )
    for case in cases:
        writer.writerow(
            [
                _csv_safe(case.document_number),
                _csv_safe(case.debtor_name),
                _csv_safe(case.debtor_orgnr),
                _csv_safe(case.debtor_address_line),
                _csv_safe(case.debtor_postal_code),
                _csv_safe(case.debtor_city),
                _csv_safe(case.debtor_country),
                case.issue_date.isoformat() if case.issue_date else "",
                case.due_date.isoformat() if case.due_date else "",
                str(case.days_overdue),
                case.currency_code,
                _csv_safe(case.payment_reference),
                _norwegian_decimal(case.original_amount),
                _norwegian_decimal(case.paid_amount),
                _norwegian_decimal(case.remaining_principal),
                _norwegian_decimal(case.booked_fees),
                _norwegian_decimal(case.booked_interest),
                _norwegian_decimal(case.accrued_unbilled_interest),
                _norwegian_decimal(case.total_claim_amount),
                case.inkassovarsel_sent_date.isoformat() if case.inkassovarsel_sent_date else "",
                case.inkassovarsel_deadline.isoformat() if case.inkassovarsel_deadline else "",
                "Ja" if case.ready_for_inkasso else "Nei",
                _csv_safe(" | ".join(case.warnings)),
            ]
        )

    primary_bank = company.primary_bank_account
    return InkassoExportBundle(
        company_id=company.id,
        exported_at=utc_now(),
        as_of_date=as_of,
        creditor_name=company.name,
        creditor_orgnr=company.orgnr,
        creditor_bank_account=primary_bank.account if primary_bank else None,
        creditor_iban=primary_bank.iban if primary_bank else None,
        total_principal=sum((c.remaining_principal for c in cases), start=ZERO),
        total_fees=sum((c.booked_fees for c in cases), start=ZERO),
        total_interest=sum(
            (c.booked_interest + c.accrued_unbilled_interest for c in cases), start=ZERO
        ),
        total_claim=sum((c.total_claim_amount for c in cases), start=ZERO),
        cases=tuple(cases),
        csv_filename=(
            f"inkasso-oversendelse-{filename_orgnr(company.orgnr, company.id)}-"
            f"{as_of.isoformat()}.csv"
        ),
        csv_content=buf.getvalue(),
    )
