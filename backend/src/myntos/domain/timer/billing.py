"""Rebill outlays (viderefakturering) and 1-click project draft invoicing (NOK & FX).

Extracted from :mod:`myntos.domain.timer.service` so project billing, receipt
attachment carry-over, and foreign-currency conversion live in one focused module.
Public symbols are re-exported from :mod:`myntos.domain.timer.service`.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment as BilagAttachment
from myntos.domain.faktura import _portal_attachments as portal_attachments
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.identity import pitr_ledger
from myntos.domain.identity.models import User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import PartyNotFoundError
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.timer.duration import (
    format_duration_en,
    format_duration_nb,
    seconds_to_hours_2dp,
    seconds_to_invoice_quantity,
)
from myntos.domain.timer.errors import (
    EntryAlreadyInvoicedError,
    ExpenseAlreadyInvoicedError,
    InvalidTimerDataError,
    NothingToInvoiceError,
    ProjectCustomerRequiredError,
    ProjectInactiveError,
    ProjectNotFoundError,
    RebillExpenseNotFoundError,
    TimeEntryNotFoundError,
)
from myntos.domain.timer.models import Project, ProjectRebillExpense, TimeEntry
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_HUNDRED = Decimal("100")
MAX_MARKUP_PERCENT = Decimal("1000.00")


@dataclass(frozen=True)
class BilledDraftSummary:
    """Result returned after billing unbilled hours and outlays to a draft invoice."""

    company_id: int
    document_id: int
    status: str
    buyer_name: str
    project_id: int
    project_code: str
    project_name: str
    billed_entry_count: int
    billed_hours: Decimal
    billed_expense_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    line_count: int
    attached_receipt_count: int = 0
    currency_code: str = "NOK"
    exchange_rate: Decimal | None = None
    billed_duration_seconds: int = 0


def compute_expense_billable_amount(cost_amount: Decimal, markup_percent: Decimal) -> Decimal:
    """Exact net NOK re-invoicing amount for an outlay with percentage markup."""
    factor = (_HUNDRED + markup_percent) / _HUNDRED
    return (cost_amount * factor).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


def _convert_nok_to_currency(nok_amount: Decimal, rate: Decimal | None) -> Decimal:
    """Convert an exact NOK amount into the billing currency at ``rate`` (NOK per 1 unit)."""
    if rate is None:
        return nok_amount
    return (nok_amount / rate).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


# --- Rebill Expenses (Viderefakturering) ---------------------------------------------


async def list_rebill_expenses(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int | None = None,
    unbilled_only: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[ProjectRebillExpense]:
    """List project outlays marked for re-invoicing, newest first."""
    from .service import get_project

    query = (
        select(ProjectRebillExpense)
        .options(selectinload(ProjectRebillExpense.project))
        .where(ProjectRebillExpense.company_id == company.id)
    )
    if project_id is not None:
        await get_project(db, company=company, project_id=project_id)
        query = query.where(ProjectRebillExpense.project_id == project_id)
    if unbilled_only:
        query = query.where(ProjectRebillExpense.invoiced_document_id.is_(None))
    ordered = query.order_by(ProjectRebillExpense.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    return list(await db.scalars(ordered))


async def create_rebill_expense(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    description: str,
    cost_amount: Decimal,
    markup_percent: Decimal = ZERO,
    tax_code: str | None = None,
    transaction_pk: int | None = None,
) -> ProjectRebillExpense:
    """Mark a project cost (optionally linked to a posted voucher) for re-invoicing."""
    from .service import _quantize_2, _validate_tax_code, get_project, get_rebill_expense

    project = await get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du legger til utlegg"
        )

    cleaned_desc = description.strip()
    if not cleaned_desc:
        raise InvalidTimerDataError("utlegget må ha en beskrivelse")
    if len(cleaned_desc) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    checked_cost = _quantize_2(cost_amount, field="kostnadsbeløp")
    if checked_cost <= ZERO:
        raise InvalidTimerDataError("kostnadsbeløpet må være større enn null")

    checked_markup = _quantize_2(markup_percent, field="påslag (%)")
    if checked_markup < ZERO or checked_markup > MAX_MARKUP_PERCENT:
        raise InvalidTimerDataError("påslag i prosent må være mellom 0 og 1000")

    resolved_tax = _validate_tax_code(
        company, tax_code if tax_code is not None and tax_code.strip() else project.default_tax_code
    )

    if transaction_pk is not None:
        # Enforce company boundary on the optional voucher link.
        await ledger_service.get_voucher(db, company=company, voucher_pk=transaction_pk)

    expense = ProjectRebillExpense(
        company_id=company.id,
        project_id=project.id,
        transaction_pk=transaction_pk,
        description=cleaned_desc,
        cost_amount=checked_cost,
        markup_percent=checked_markup,
        tax_code=resolved_tax,
        created_by_user_id=user.id,
    )
    db.add(expense)
    await db.flush()
    return await get_rebill_expense(db, company=company, expense_id=expense.id)


async def delete_rebill_expense(db: AsyncSession, *, company: Company, expense_id: int) -> None:
    """Delete an unbilled rebill outlay. Refuses with 409 once invoiced."""
    from .service import get_rebill_expense

    expense = await get_rebill_expense(db, company=company, expense_id=expense_id, for_update=True)
    if expense.invoiced_document_id is not None:
        raise ExpenseAlreadyInvoicedError("utlegget er allerede fakturert og kan ikke slettes")
    await db.delete(expense)
    await db.flush()


# --- 1-click Bill to Draft Invoice ---------------------------------------------------


async def bill_project_to_draft(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    group_by: Literal["aktivitet", "linje"] = "aktivitet",
    entry_ids: Sequence[int] | None = None,
    expense_ids: Sequence[int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_expenses: bool = True,
    party_id: int | None = None,
    delivery_date: date | None = None,
    due_date: date | None = None,
    currency_code: str = "NOK",
    exchange_rate: Decimal | None = None,
    language: str | None = None,
    note: str | None = None,
    storage: DocumentStorage | None = None,
    include_outlay_attachments: bool = True,
    uploaded_by_user_id: int | None = None,
) -> BilledDraftSummary:
    """Create a draft sales invoice (NOK or foreign currency) from unbilled hours and outlays.

    Calls :func:`myntos.domain.faktura.service.create_draft` and stamps every
    included ``TimeEntry`` and ``ProjectRebillExpense`` atomically inside the
    same database transaction using a conditional ``WHERE invoiced_document_id
    IS NULL`` update so no entry can ever be double-billed.

    When ``currency_code != "NOK"`` (e.g. ``"GBP"``), NOK hourly rates and
    rebill outlay amounts are converted to ``currency_code`` using either the
    explicit ``exchange_rate`` or Norges Bank's latest published midkurs on or
    before ``delivery_date`` (or today).
    """
    from .service import _is_valid_pg_id, _resolve_customer, get_project

    project = await get_project(db, company=company, project_id=project_id)

    target_party_id = party_id if party_id is not None else project.party_id
    if target_party_id is None:
        raise ProjectCustomerRequiredError(
            "prosjektet mangler kunde. Velg en kunde på prosjektet eller i forespørselen før "
            "fakturautkastet kan opprettes"
        )
    customer = await _resolve_customer(db, company, target_party_id)

    resolved_currency = faktura_validation.validate_currency(currency_code or "NOK")
    resolved_rate: Decimal | None = None
    resolved_rate_date: date | None = None
    needs_fx_lookup = False
    if resolved_currency != "NOK":
        rate_ref_date = delivery_date or oslo_today()
        if exchange_rate is not None:
            resolved_rate = faktura_validation._validate_exchange_rate(exchange_rate)
            resolved_rate_date = rate_ref_date
        else:
            needs_fx_lookup = True
    elif exchange_rate is not None and exchange_rate != Decimal("1"):
        raise InvalidTimerDataError("valutakurs kan bare oppgis for utenlandsk valuta")

    if date_from is not None and date_to is not None and date_to < date_from:
        raise InvalidTimerDataError("til-dato kan ikke være før fra-dato")
    if entry_ids is not None and (date_from is not None or date_to is not None):
        raise InvalidTimerDataError(
            "oppgi enten entry_ids eller datointervall (date_from/date_to), ikke begge deler"
        )

    # 1. Select time entries.
    selected_entries: list[TimeEntry] = []
    if entry_ids is None:
        entry_query = select(TimeEntry).where(
            TimeEntry.company_id == company.id,
            TimeEntry.project_id == project.id,
            TimeEntry.billable.is_(True),
            TimeEntry.invoiced_document_id.is_(None),
        )
        if date_from is not None:
            entry_query = entry_query.where(TimeEntry.worked_on >= date_from)
        if date_to is not None:
            entry_query = entry_query.where(TimeEntry.worked_on <= date_to)
        selected_entries = list(
            await db.scalars(entry_query.order_by(TimeEntry.worked_on, TimeEntry.id))
        )
    elif len(entry_ids) > 0:
        unique_entry_ids = list(dict.fromkeys(entry_ids))
        if any(not _is_valid_pg_id(eid) for eid in unique_entry_ids):
            raise TimeEntryNotFoundError(
                "en eller flere valgte timeregistreringer finnes ikke på dette prosjektet"
            )
        found_entries = list(
            await db.scalars(
                select(TimeEntry)
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.project_id == project.id,
                    TimeEntry.id.in_(unique_entry_ids),
                )
                .order_by(TimeEntry.worked_on, TimeEntry.id)
            )
        )
        if len(found_entries) != len(unique_entry_ids):
            raise TimeEntryNotFoundError(
                "en eller flere valgte timeregistreringer finnes ikke på dette prosjektet"
            )
        for entry in found_entries:
            if entry.invoiced_document_id is not None:
                raise EntryAlreadyInvoicedError(
                    "en eller flere valgte timeregistreringer er allerede fakturert"
                )
            if not entry.billable:
                raise InvalidTimerDataError(
                    "en valgt timeregistrering er merket som ikke fakturerbar"
                )
        selected_entries = found_entries

    # 2. Select rebill expenses.
    selected_expenses: list[ProjectRebillExpense] = []
    if expense_ids is None:
        if include_expenses:
            selected_expenses = list(
                await db.scalars(
                    select(ProjectRebillExpense)
                    .where(
                        ProjectRebillExpense.company_id == company.id,
                        ProjectRebillExpense.project_id == project.id,
                        ProjectRebillExpense.invoiced_document_id.is_(None),
                    )
                    .order_by(ProjectRebillExpense.created_at, ProjectRebillExpense.id)
                )
            )
    elif len(expense_ids) > 0:
        unique_expense_ids = list(dict.fromkeys(expense_ids))
        if any(not _is_valid_pg_id(eid) for eid in unique_expense_ids):
            raise RebillExpenseNotFoundError(
                "ett eller flere valgte utlegg finnes ikke på dette prosjektet"
            )
        found_expenses = list(
            await db.scalars(
                select(ProjectRebillExpense)
                .where(
                    ProjectRebillExpense.company_id == company.id,
                    ProjectRebillExpense.project_id == project.id,
                    ProjectRebillExpense.id.in_(unique_expense_ids),
                )
                .order_by(ProjectRebillExpense.created_at, ProjectRebillExpense.id)
            )
        )
        if len(found_expenses) != len(unique_expense_ids):
            raise RebillExpenseNotFoundError(
                "ett eller flere valgte utlegg finnes ikke på dette prosjektet"
            )
        for expense in found_expenses:
            if expense.invoiced_document_id is not None:
                raise ExpenseAlreadyInvoicedError(
                    "ett eller flere valgte utlegg er allerede fakturert"
                )
        selected_expenses = found_expenses

    if not selected_entries and not selected_expenses:
        raise NothingToInvoiceError(
            "det finnes ingen ufakturerte fakturerbare timer eller utlegg på dette prosjektet"
        )

    did_io = False
    if needs_fx_lookup:
        did_io = True
        await release_db_before_io(db)
        quoted = await faktura_validation.lookup_exchange_rate(
            resolved_currency, on=delivery_date or oslo_today()
        )
        resolved_rate = quoted.kroner_per_unit
        resolved_rate_date = quoted.quoted_on

    candidate_entry_ids = sorted(entry.id for entry in selected_entries)
    candidate_expense_ids = sorted(expense.id for expense in selected_expenses)

    # Pre-load and pre-upload EHF-compatible outlay receipt attachments OUTSIDE
    # create_draft / UPDATE TimeEntry / UPDATE ProjectRebillExpense locks so no
    # DB row locks span R2 I/O.
    preuploaded_receipts: list[portal_attachments.PreuploadedExtraAttachment] = []
    preuploaded_keys: list[str] = []
    if storage is not None and include_outlay_attachments and selected_expenses:
        tx_to_expense: dict[int, ProjectRebillExpense] = {}
        for expense in selected_expenses:
            if expense.transaction_pk is not None and expense.transaction_pk not in tx_to_expense:
                tx_to_expense[expense.transaction_pk] = expense
        if tx_to_expense:
            bilag_rows = list(
                await db.scalars(
                    select(BilagAttachment)
                    .where(
                        BilagAttachment.company_id == company.id,
                        BilagAttachment.transaction_pk.in_(list(tx_to_expense.keys())),
                        BilagAttachment.removed_at.is_(None),
                    )
                    .order_by(BilagAttachment.id)
                )
            )
            candidates: list[tuple[int, str, str, str | None]] = []
            seen_sha256: set[str] = set()
            for bilag_att in bilag_rows:
                if not portal_service.is_ehf_compatible_type(bilag_att.content_type):
                    continue
                if bilag_att.sha256 in seen_sha256:
                    continue
                linked_expense = tx_to_expense.get(bilag_att.transaction_pk)
                att_desc = (
                    f"Utlegg: {linked_expense.description}"[:255]
                    if linked_expense is not None
                    else None
                )
                candidates.append(
                    (bilag_att.id, bilag_att.storage_key, bilag_att.filename, att_desc)
                )
                seen_sha256.add(bilag_att.sha256)
            if candidates:
                did_io = True
                await release_db_before_io(db)
                ehf_bytes_accum = 0
                max_files = portal_service.MAX_EXTRA_ATTACHMENTS_PER_INVOICE
                max_ehf_bytes = portal_service.MAX_EHF_ATTACHMENTS_TOTAL_BYTES
                try:
                    for bilag_att_id, storage_key, filename, att_desc in candidates:
                        if len(preuploaded_receipts) >= max_files:
                            break
                        try:
                            raw_content = await storage.load(storage_key)
                        except (ObjectNotFoundError, OSError):
                            logger.warning(
                                "Skipped missing outlay receipt %s when billing project %s",
                                bilag_att_id,
                                project.id,
                            )
                            continue
                        if ehf_bytes_accum + len(raw_content) > max_ehf_bytes:
                            logger.warning(
                                "Skipped outlay receipt attachment %s on project %s due to EHF cap",
                                bilag_att_id,
                                project.id,
                            )
                            continue
                        try:
                            pre = await portal_attachments.prepare_extra_attachment(
                                storage,
                                filename=filename,
                                content=raw_content,
                                description=att_desc,
                            )
                        except InvalidInvoiceAttachmentError:
                            logger.warning(
                                "Skipped invalid outlay receipt %s when billing project %s",
                                bilag_att_id,
                                project.id,
                            )
                            continue
                        preuploaded_receipts.append(pre)
                        preuploaded_keys.append(pre.storage_key)
                        ehf_bytes_accum += pre.size_bytes
                except BaseException:
                    await bilag_service.cleanup_orphan_blobs(db, storage, preuploaded_keys)
                    raise

    used_receipt_keys: set[str] = set()
    attached_receipt_count = 0
    try:
        if did_io:
            # Refresh project and customer after release_db_before_io() so
            # expire_on_commit=False cannot serve a stale tax_code, name, code,
            # or invoice_language changed concurrently during FX/R2 I/O.
            fresh_project = await db.scalar(
                select(Project)
                .where(Project.id == project_id, Project.company_id == company.id)
                .execution_options(populate_existing=True)
            )
            if fresh_project is None:
                raise ProjectNotFoundError("finner ikke prosjektet")
            project = fresh_project

            fresh_customer = await db.scalar(
                select(Party)
                .where(Party.id == target_party_id, Party.company_id == company.id)
                .execution_options(populate_existing=True)
            )
            if fresh_customer is None:
                raise PartyNotFoundError("finner ikke kunden eller leverandøren")
            if fresh_customer.party_type is not PartyType.KUNDE:
                raise InvalidTimerDataError(
                    f"«{fresh_customer.name}» er registrert som leverandør. Velg en kunde for "
                    "prosjektet"
                )
            customer = fresh_customer

        resolved_note = (
            note.strip()
            if note is not None and note.strip()
            else f"Prosjekt {project.code}: {project.name}"
        )[:1000]

        # 3. Re-query and lock selected rows in ascending id order AFTER any R2 I/O
        # and build invoice line inputs strictly from the freshly locked state so
        # concurrent edits (hours, rate, billable=False, or double-billing) cannot
        # leak stale values onto the draft invoice.
        locked_entries: list[TimeEntry] = []
        if candidate_entry_ids:
            locked_entries = list(
                await db.scalars(
                    select(TimeEntry)
                    .where(
                        TimeEntry.company_id == company.id,
                        TimeEntry.project_id == project.id,
                        TimeEntry.id.in_(candidate_entry_ids),
                    )
                    .order_by(TimeEntry.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if len(locked_entries) != len(candidate_entry_ids):
                raise TimeEntryNotFoundError(
                    "en eller flere valgte timeregistreringer finnes ikke på dette prosjektet"
                )
            for entry in locked_entries:
                if entry.invoiced_document_id is not None:
                    raise EntryAlreadyInvoicedError(
                        "en eller flere timeregistreringer ble fakturert av en annen forespørsel"
                    )
                if not entry.billable:
                    raise InvalidTimerDataError(
                        "en valgt timeregistrering er merket som ikke fakturerbar"
                    )
            locked_entries.sort(key=lambda e: (e.worked_on, e.id))

        locked_expenses: list[ProjectRebillExpense] = []
        if candidate_expense_ids:
            locked_expenses = list(
                await db.scalars(
                    select(ProjectRebillExpense)
                    .where(
                        ProjectRebillExpense.company_id == company.id,
                        ProjectRebillExpense.project_id == project.id,
                        ProjectRebillExpense.id.in_(candidate_expense_ids),
                    )
                    .order_by(ProjectRebillExpense.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if len(locked_expenses) != len(candidate_expense_ids):
                raise RebillExpenseNotFoundError(
                    "ett eller flere valgte utlegg finnes ikke på dette prosjektet"
                )
            for expense in locked_expenses:
                if expense.invoiced_document_id is not None:
                    raise ExpenseAlreadyInvoicedError(
                        "ett eller flere utlegg ble fakturert av en annen forespørsel"
                    )
            locked_expenses.sort(key=lambda e: (e.created_at, e.id))

        line_inputs: list[faktura_service.LineInput] = []
        if locked_entries:
            if group_by == "aktivitet":
                grouped_seconds: dict[tuple[str, Decimal], int] = defaultdict(int)
                for entry in locked_entries:
                    grouped_seconds[(entry.activity, entry.hourly_rate)] += entry.duration_seconds
                for (activity, rate), summed_seconds in sorted(
                    grouped_seconds.items(), key=lambda item: (item[0][0].casefold(), item[0][1])
                ):
                    label = f"{project.name} - {activity}"[:500]
                    line_inputs.append(
                        faktura_service.LineInput(
                            description=label,
                            quantity=seconds_to_invoice_quantity(summed_seconds),
                            unit_code="HUR",
                            unit_price=_convert_nok_to_currency(rate, resolved_rate),
                            tax_code=project.default_tax_code,
                        )
                    )
            else:
                effective_lang = language or getattr(customer, "invoice_language", None) or "nb"
                for entry in locked_entries:
                    detail = f": {entry.description}" if entry.description else ""
                    duration_note = ""
                    if (
                        entry.duration_seconds % 60 == 0
                        and (entry.duration_seconds % 3600) % 900 != 0
                    ):
                        formatted_dur = (
                            format_duration_en(entry.duration_seconds)
                            if effective_lang == "en"
                            else format_duration_nb(entry.duration_seconds)
                        )
                        duration_note = f" ({formatted_dur})"
                    label = (
                        f"{entry.worked_on.isoformat()} {entry.activity}{duration_note}{detail}"
                    )[:500]
                    line_inputs.append(
                        faktura_service.LineInput(
                            description=label,
                            quantity=seconds_to_invoice_quantity(entry.duration_seconds),
                            unit_code="HUR",
                            unit_price=_convert_nok_to_currency(entry.hourly_rate, resolved_rate),
                            tax_code=project.default_tax_code,
                        )
                    )

        for expense in locked_expenses:
            billable_price_nok = compute_expense_billable_amount(
                expense.cost_amount, expense.markup_percent
            )
            markup_note = (
                f" (+{expense.markup_percent.quantize(_TWO_DECIMALS)} % påslag)"
                if expense.markup_percent > ZERO
                else ""
            )
            label = f"Utlegg: {expense.description}{markup_note}"[:500]
            line_inputs.append(
                faktura_service.LineInput(
                    description=label,
                    quantity=Decimal("1"),
                    unit_code="EA",
                    unit_price=_convert_nok_to_currency(billable_price_nok, resolved_rate),
                    tax_code=expense.tax_code,
                )
            )

        selected_entries = locked_entries
        selected_expenses = locked_expenses

        # 4. Create the draft invoice via domain/faktura/service.create_draft.
        document = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=customer.id,
            delivery_date=delivery_date,
            due_date=due_date,
            currency_code=resolved_currency,
            exchange_rate=resolved_rate,
            exchange_rate_date=resolved_rate_date,
            language=language,
            project_id=project.id,
            project_reference=project.code[:128],
            note=resolved_note,
            lines=line_inputs,
            require_active_project=False,
        )

        # 5. Stamp entries and expenses atomically so concurrent requests can never double-bill.
        now = utc_now()
        if selected_entries:
            ids_to_stamp = [entry.id for entry in selected_entries]
            entry_result = await db.execute(
                update(TimeEntry)
                .where(
                    TimeEntry.id.in_(ids_to_stamp),
                    TimeEntry.company_id == company.id,
                    TimeEntry.project_id == project.id,
                    TimeEntry.billable.is_(True),
                    TimeEntry.invoiced_document_id.is_(None),
                )
                .values(invoiced_document_id=document.id, invoiced_at=now)
                .execution_options(synchronize_session="fetch")
            )
            if int(cast(CursorResult[Any], entry_result).rowcount or 0) != len(ids_to_stamp):
                raise EntryAlreadyInvoicedError(
                    "en eller flere timeregistreringer ble fakturert av en annen forespørsel"
                )

        if selected_expenses:
            exp_ids_to_stamp = [expense.id for expense in selected_expenses]
            exp_result = await db.execute(
                update(ProjectRebillExpense)
                .where(
                    ProjectRebillExpense.id.in_(exp_ids_to_stamp),
                    ProjectRebillExpense.company_id == company.id,
                    ProjectRebillExpense.project_id == project.id,
                    ProjectRebillExpense.invoiced_document_id.is_(None),
                )
                .values(invoiced_document_id=document.id, invoiced_at=now)
                .execution_options(synchronize_session="fetch")
            )
            if int(cast(CursorResult[Any], exp_result).rowcount or 0) != len(exp_ids_to_stamp):
                raise ExpenseAlreadyInvoicedError(
                    "ett eller flere utlegg ble fakturert av en annen forespørsel"
                )

        # 6. Register pre-uploaded outlay receipt attachments purely in DB (zero R2 I/O).
        for pre in preuploaded_receipts:
            try:
                async with db.begin_nested():
                    await portal_attachments.register_preuploaded_extra_attachment(
                        db,
                        company=company,
                        document=document,
                        preuploaded=pre,
                        uploaded_by_user_id=uploaded_by_user_id,
                    )
            except InvalidInvoiceAttachmentError:
                logger.warning(
                    "Skipped outlay receipt attachment %s on draft invoice %s due to EHF cap",
                    pre.filename,
                    document.id,
                )
                continue
            used_receipt_keys.add(pre.storage_key)
            attached_receipt_count += 1

        await db.flush()
    except BaseException:
        if storage is not None and preuploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, preuploaded_keys)
        raise

    if storage is not None:
        unused_keys = tuple(k for k in preuploaded_keys if k not in used_receipt_keys)
        if unused_keys:
            blob_storage = storage

            async def _delete_unused_receipt_blobs() -> None:
                for key in unused_keys:
                    try:
                        await blob_storage.delete(key)
                    except Exception:
                        logger.warning(
                            "Could not delete unused outlay receipt blob %s", key, exc_info=True
                        )

            pitr_ledger.schedule_post_commit(db, _delete_unused_receipt_blobs)
    doc_totals = faktura_totals.totals(document)
    billed_duration_seconds = sum(entry.duration_seconds for entry in selected_entries)
    billed_hours = seconds_to_hours_2dp(billed_duration_seconds)

    return BilledDraftSummary(
        company_id=company.id,
        document_id=document.id,
        status=document.status.value,
        buyer_name=document.buyer_name,
        project_id=project.id,
        project_code=project.code,
        project_name=project.name,
        billed_entry_count=len(selected_entries),
        billed_hours=billed_hours,
        billed_expense_count=len(selected_expenses),
        net_total=doc_totals.tax_exclusive,
        vat_total=doc_totals.tax_total,
        gross_total=doc_totals.payable,
        line_count=len(document.lines),
        attached_receipt_count=attached_receipt_count,
        currency_code=document.currency_code,
        exchange_rate=document.exchange_rate,
        billed_duration_seconds=billed_duration_seconds,
    )
