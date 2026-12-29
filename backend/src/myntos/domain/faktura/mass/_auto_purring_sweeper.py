"""Background sweeper for scheduled auto-purring across active companies.

Split out of :mod:`myntos.domain.faktura.mass.auto_purring` to keep each module
focused and under the modularity limit. All public symbols remain re-exported
from :mod:`myntos.domain.faktura.mass.auto_purring`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from myntos.core.config import get_settings
from myntos.core.schedule import is_oslo_quiet_hours, seconds_until_aligned_tick
from myntos.db.session import direct_migration_url, has_uncommitted_writes, run_uninterruptible
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage

if TYPE_CHECKING:
    from myntos.domain.bilag.service import PreparedAttachment
    from myntos.domain.faktura.logo import LogoImage
    from myntos.domain.faktura.mass.auto_purring import AutoPurringRunResult
    from myntos.domain.faktura.reminders import ReminderPreview

logger = logging.getLogger(__name__)

_OSLO = ZoneInfo("Europe/Oslo")
# Deterministic 32-bit PostgreSQL advisory-lock namespace for per-company sweeps.
_AUTO_PURRING_ADVISORY_NS: Final = 1784329101
_ACTIVE_SWEEP_COMPANIES: set[int] = set()
# Hourly wall-clock-aligned sweep (>= 5 min to preserve Neon scale-to-zero).
DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS: Final = 3600
_MIN_SWEEP_INTERVAL_SECONDS: Final = 300
_FIRST_SWEEP_DELAY_SECONDS: Final = 120


def _has_pooled_hostname(url: str) -> bool:
    """Return True when ``url`` still points at a pooler hostname after direct URL rewriting.

    Checks only the URL hostname (not global ``DB_DISABLE_STATEMENT_CACHE``), so Neon
    deployments that set ``DB_DISABLE_STATEMENT_CACHE=true`` for their pooled app URL
    still acquire the PostgreSQL session advisory lock on the direct compute host.
    """
    host = (urlsplit(url.strip()).hostname or "").lower()
    return bool(host) and ("-pooler." in host or host.endswith("-pooler"))


@contextlib.asynccontextmanager
async def _try_company_sweep_lock(db: AsyncSession, company_id: int) -> AsyncIterator[bool]:
    """Serialize automated and manual auto-purring per company without holding app-pool locks.

    Uses an in-process non-blocking guard (covering single-process async tasks and
    SQLite tests) plus a PostgreSQL session advisory lock over a dedicated ``NullPool``
    connection to the **direct** (non-PgBouncer) URL, matching ``main.py``. Pooled
    non-Neon URLs skip session advisory locking so locks can never leak onto pooled
    PgBouncer backends; closing/disposing the ``NullPool`` connection always releases
    the session lock even on ``CancelledError`` or unlock failures.
    """
    if company_id in _ACTIVE_SWEEP_COMPANIES:
        yield False
        return
    _ACTIVE_SWEEP_COMPANIES.add(company_id)
    lock_engine = None
    lock_conn: AsyncConnection | None = None
    try:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            direct_url = direct_migration_url(get_settings().database_url)
            if _has_pooled_hostname(direct_url):
                logger.debug(
                    "Skipping PostgreSQL session advisory lock on pooled DATABASE_URL "
                    "for company=%s",
                    company_id,
                )
                yield True
                return
            lock_engine = create_async_engine(direct_url, poolclass=NullPool)
            try:
                lock_conn = await lock_engine.connect()
                lock_conn = await lock_conn.execution_options(isolation_level="AUTOCOMMIT")
                acquired = bool(
                    await lock_conn.scalar(
                        select(func.pg_try_advisory_lock(_AUTO_PURRING_ADVISORY_NS, company_id))
                    )
                )
            except Exception:
                logger.warning(
                    "Could not acquire PostgreSQL auto-purring lock for company=%s",
                    company_id,
                    exc_info=True,
                )
                yield False
                return
            if not acquired:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    await lock_conn.execute(
                        select(func.pg_advisory_unlock(_AUTO_PURRING_ADVISORY_NS, company_id))
                    )
                except BaseException:
                    with contextlib.suppress(BaseException):
                        await lock_conn.invalidate()
        else:
            yield True
    finally:
        if lock_conn is not None:
            with contextlib.suppress(BaseException):
                await lock_conn.close()
        if lock_engine is not None:
            with contextlib.suppress(BaseException):
                await lock_engine.dispose()
        _ACTIVE_SWEEP_COMPANIES.discard(company_id)


@dataclass(frozen=True)
class AutoPurringSweepSummary:
    """Zero-PII counts from one background auto-purring sweep across companies."""

    companies_checked: int = 0
    reminders_created: int = 0
    emails_sent: int = 0
    skipped_missing_email: int = 0
    skipped_email_disabled: int = 0
    failed: int = 0


def _auto_purring_sweep_interval_seconds() -> int:
    """Resolve the background auto-purring sweep interval in seconds (0 disables)."""
    configured = getattr(get_settings(), "auto_purring_sweep_interval_seconds", None)
    if configured is not None:
        return int(configured)
    raw = os.environ.get("AUTO_PURRING_SWEEP_INTERVAL_SECONDS")
    if raw is not None and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            logger.warning("Ignoring invalid AUTO_PURRING_SWEEP_INTERVAL_SECONDS value")
    return DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS


async def sweep_due_auto_purring(
    sessions: async_sessionmaker[AsyncSession],
    storage_factory: Callable[[], DocumentStorage],
    *,
    today: date | None = None,
) -> AutoPurringSweepSummary:
    """Run scheduled auto-purring for every active company with an enabled plan.

    Each company executes inside its own isolated database session so a locked
    period or missing configuration in one company never interrupts others.
    Test/sandbox companies and closed companies are skipped, and storage is
    constructed lazily only when at least one reminder is actually due.
    """
    from myntos.domain.faktura.mass import auto_purring as _mod

    as_of = today or _mod.today_in_norway()
    async with sessions() as db:
        enabled_company_ids = list(
            await db.scalars(
                select(AutoPurringPlan.company_id)
                .join(Company, Company.id == AutoPurringPlan.company_id)
                .where(
                    AutoPurringPlan.enabled.is_(True),
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                )
                .order_by(AutoPurringPlan.company_id.asc())
            )
        )

    if not enabled_company_ids:
        return AutoPurringSweepSummary()

    storage: DocumentStorage | None = None
    companies_checked = 0
    reminders_created = 0
    emails_sent = 0
    skipped_missing_email = 0
    skipped_email_disabled = 0
    failed = 0

    for company_id in enabled_company_ids:
        companies_checked += 1
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
                )
                if company is None:
                    continue
                plan = await db.scalar(
                    select(AutoPurringPlan).where(
                        AutoPurringPlan.company_id == company.id,
                        AutoPurringPlan.enabled.is_(True),
                    )
                )
                if plan is None:
                    continue

                if not plan.auto_email_via_eea or not _mod.is_eea_doc_mail_configured():
                    # Never create reminders or book fees/interest in an unattended
                    # background sweep when outbound EEA email is off or unconfigured.
                    skipped_email_disabled += 1
                    continue

                preview_result = await _mod.preview_due_auto_purring(
                    db, company=company, today=as_of
                )
                allowed_ids = [item.document_id for item in preview_result.items if item.allowed]
                if not allowed_ids:
                    continue

                if storage is None:
                    storage = storage_factory()

                recipient_emails = await _mod._last_sent_invoice_emails(
                    db, company_id=company.id, document_ids=allowed_ids
                )

                run_result = await _mod.run_due_auto_purring(
                    db,
                    storage,
                    company=company,
                    document_ids=allowed_ids,
                    recipient_emails=recipient_emails,
                    send_emails=True,
                    created_by_user_id=plan.updated_by_user_id,
                    today=as_of,
                    manual=False,
                )
                if run_result.skipped_missing_email_document_ids:
                    skipped_missing_email += len(run_result.skipped_missing_email_document_ids)
                    await _mod._notify_missing_email_invoices(
                        db,
                        company=company,
                        missing_count=len(run_result.skipped_missing_email_document_ids),
                        as_of=as_of,
                    )
                await db.commit()
                reminders_created += len(run_result.created)
                emails_sent += sum(1 for item in run_result.created if item.email_sent)
        except Exception:
            failed += 1
            logger.exception("Scheduled auto-purring sweep failed for company_id=%s", company_id)

    return AutoPurringSweepSummary(
        companies_checked=companies_checked,
        reminders_created=reminders_created,
        emails_sent=emails_sent,
        skipped_missing_email=skipped_missing_email,
        skipped_email_disabled=skipped_email_disabled,
        failed=failed,
    )


async def sweep_regularly(
    sessions: Callable[[], async_sessionmaker[AsyncSession]],
    storage_factory: Callable[[], DocumentStorage],
) -> None:
    """Background loop issuing scheduled auto-purring reminders during daytime Oslo hours.

    Uses UTC wall-clock alignment (``seconds_until_aligned_tick``, minimum 5
    minutes) and skips Norwegian overnight quiet hours (20:00-07:59 Oslo) so
    serverless Postgres can scale to zero between sweeps and customers never
    receive payment reminders in the middle of the night.
    """
    from myntos.domain.faktura.mass import auto_purring as _mod

    initial_interval = _mod._auto_purring_sweep_interval_seconds()
    if initial_interval <= 0:
        return
    logger.info(
        "Auto-purring background sweeper enabled: interval_s=%d",
        max(_MIN_SWEEP_INTERVAL_SECONDS, int(initial_interval)),
    )
    await asyncio.sleep(_FIRST_SWEEP_DELAY_SECONDS)
    while True:
        interval = _mod._auto_purring_sweep_interval_seconds()
        if interval <= 0:
            return
        try:
            now_oslo = _mod.utc_now().astimezone(_OSLO)
            if not is_oslo_quiet_hours(now_oslo, start_hour=20, end_hour=8):
                sweep_started = time.monotonic()
                summary = await _mod.sweep_due_auto_purring(
                    sessions(),
                    storage_factory,
                    today=now_oslo.date(),
                )
                sweep_ms = round((time.monotonic() - sweep_started) * 1000)
                if summary.failed:
                    logger.warning(
                        "Auto-purring sweep finished with failures: "
                        "companies=%d created=%d emailed=%d failed=%d duration_ms=%d",
                        summary.companies_checked,
                        summary.reminders_created,
                        summary.emails_sent,
                        summary.failed,
                        sweep_ms,
                    )
                elif summary.reminders_created:
                    logger.info(
                        "Auto-purring sweep finished: "
                        "companies=%d created=%d emailed=%d duration_ms=%d",
                        summary.companies_checked,
                        summary.reminders_created,
                        summary.emails_sent,
                        sweep_ms,
                    )
        except Exception:
            logger.exception("Auto-purring background sweep failed")
        await asyncio.sleep(
            seconds_until_aligned_tick(max(_MIN_SWEEP_INTERVAL_SECONDS, int(interval)))
        )


async def preupload_manual_purring_pdfs(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    as_of: date,
    selected_ids: set[int] | None,
) -> tuple[
    LogoImage | None,
    dict[int, tuple[ReminderPreview, date | None, PreparedAttachment]],
    list[str],
]:
    """Preload logo and pre-upload eligible manual purring PDFs outside DB locks."""
    from myntos.db.session import release_db_before_io
    from myntos.domain.bilag import service as bilag_service
    from myntos.domain.bilag.models import PDF_CONTENT_TYPE
    from myntos.domain.faktura import logo as logo_service
    from myntos.domain.faktura import payments as payment_service
    from myntos.domain.faktura import reminders_pdf
    from myntos.domain.faktura.errors import InvalidReminderError, ReminderNotAllowedError
    from myntos.domain.faktura.mass import auto_purring as _mod
    from myntos.domain.faktura.models import ReminderKind, SalesDocument
    from myntos.domain.faktura.reminders.eligibility import _evaluate_reminder, _load_reminders
    from myntos.domain.faktura.service import get_document

    pre_result = await _mod.preview_due_auto_purring(db, company=company, today=as_of)
    plan = pre_result.plan
    pending_render: list[tuple[int, SalesDocument, ReminderPreview]] = []
    for item in pre_result.items:
        if selected_ids is not None and item.document_id not in selected_ids:
            continue
        if not item.allowed:
            continue
        include_interest = plan.include_default_interest and item.recommended_kind in {
            ReminderKind.PURRING,
            ReminderKind.INKASSOVARSEL,
        }
        try:
            doc = await get_document(
                db, company=company, document_pk=item.document_id, populate_existing=True
            )
            settlement = await payment_service.settlement_of(db, company=company, document=doc)
            records = await _load_reminders(db, company=company, document_pk=doc.id)
            rem_preview = _evaluate_reminder(
                document=doc,
                settlement=settlement,
                records=records,
                kind=item.recommended_kind,
                sent_date=as_of,
                new_due_date=None,
                fee_amount=None,
                include_interest=include_interest,
                interest_rate_override=None,
                today=as_of,
                strict=True,
            )
            if rem_preview.will_post_voucher and doc.currency_code != "NOK":
                continue
        except (InvalidReminderError, ReminderNotAllowedError):
            continue
        pending_render.append((item.document_id, doc, rem_preview))

    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=company)
    preuploaded: dict[int, tuple[ReminderPreview, date | None, PreparedAttachment]] = {}
    uploaded_keys: list[str] = []
    try:
        for doc_id, doc_obj, preview_obj in pending_render:
            pdf_bytes = reminders_pdf.render_reminder(
                document=doc_obj,
                kind=preview_obj.kind,
                sequence_no=preview_obj.sequence_no,
                sent_date=preview_obj.sent_date,
                new_due_date=preview_obj.new_due_date,
                invoice_total=preview_obj.invoice_total,
                previously_paid=preview_obj.previously_paid,
                previously_credited=preview_obj.previously_credited,
                prior_charges=preview_obj.prior_charges,
                principal_amount=preview_obj.principal_amount,
                fee_amount=preview_obj.fee_amount,
                interest_amount=preview_obj.interest_amount,
                interest_rate=preview_obj.interest_rate,
                interest_days=preview_obj.interest_days,
                total_amount=preview_obj.total_amount,
                note=None,
                logo=logo,
                is_test=bool(getattr(company, "is_test", False)),
            )
            fname = reminders_pdf.filename_for_reminder(
                doc_obj,
                preview_obj.kind,
                preview_obj.sequence_no,
            )
            prepared = await bilag_service.prepare_attachment(
                storage,
                content=pdf_bytes,
                filename=fname,
                content_type=PDF_CONTENT_TYPE,
            )
            uploaded_keys.append(prepared.storage_key)
            preuploaded[doc_id] = (preview_obj, doc_obj.due_date, prepared)
    except BaseException:
        if uploaded_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
        raise
    return logo, preuploaded, uploaded_keys


async def _run_manual_auto_purring(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    as_of: date,
    document_ids: Sequence[int] | None,
    recipient_emails: Mapping[int, str] | None,
    send_emails: bool,
    created_by_user_id: int | None,
    email_rate_limit_check: Callable[[], None] | None = None,
    respect_plan_auto_email: bool = True,
) -> AutoPurringRunResult:
    """Interactive manual purring run executed under ``_try_company_sweep_lock``."""
    from myntos.auth.rate_limit import DocumentEmailRateLimitedError
    from myntos.core.error_messages_en import localize_text
    from myntos.core.i18n import is_english
    from myntos.domain.bilag import service as bilag_service
    from myntos.domain.faktura import portal as portal_service
    from myntos.domain.faktura import reminders as reminder_service
    from myntos.domain.faktura.errors import InvalidReminderError, ReminderNotAllowedError
    from myntos.domain.faktura.mass import auto_purring as _mod
    from myntos.domain.faktura.models import ReminderKind, SalesDocument
    from myntos.domain.faktura.portal_models import DocumentEmailKind
    from myntos.domain.identity import pitr_ledger
    from myntos.domain.ledger import kontoplan
    from myntos.domain.ledger.chart import INTEREST_INCOME_ACCOUNT, REMINDER_FEE_ACCOUNT
    from myntos.domain.ledger.posting import ZERO

    selected_ids = set(document_ids) if document_ids is not None else None
    # Phase 0: preload logo and pre-upload reminder PDFs OUTSIDE DB locks.
    pre_logo, preuploaded_by_doc, all_uploaded_keys = await preupload_manual_purring_pdfs(
        db, storage, company=company, as_of=as_of, selected_ids=selected_ids
    )
    committed_keys: set[str] = set()
    committed = False
    created: list[_mod.CreatedAutoPurringRecord] = []
    skipped: list[int] = []
    skipped_missing_email: list[int] = []
    pending_emails: list[tuple[int, int, str]] = []
    try:
        # Canonical lock order: Company (FOR NO KEY UPDATE) -> AutoPurringPlan -> SalesDocument.
        # key_share=True avoids deadlocking with PostgreSQL FOR KEY SHARE locks acquired by
        # concurrent INSERTs into sales_document/sales_document_series/bilag_attachment.
        locked_company_id = await db.scalar(
            select(Company.id)
            .where(Company.id == company.id, Company.closed_at.is_(None))
            .with_for_update(key_share=True)
        )
        if locked_company_id is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        await db.scalar(
            select(AutoPurringPlan)
            .where(AutoPurringPlan.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        preview_result = await _mod.preview_due_auto_purring(db, company=company, today=as_of)
        lock_doc_ids = sorted(
            {
                item.document_id
                for item in preview_result.items
                if item.allowed and (selected_ids is None or item.document_id in selected_ids)
            }
        )
        if lock_doc_ids:
            await db.execute(
                select(SalesDocument.id)
                .where(SalesDocument.company_id == company.id, SalesDocument.id.in_(lock_doc_ids))
                .order_by(SalesDocument.id.asc())
                .with_for_update()
            )
        # Pre-seed optional reminder GL accounts (3900 / 8050) BEFORE the Phase 1
        # per-invoice loop acquires Journal(SALG) FOR UPDATE: kontoplan.create_account
        # locks all open FinancialYear rows FOR SHARE in ascending order, so seeding
        # upfront prevents a Journal(SALG) -> FinancialYear lock inversion when an
        # earlier invoice books only fees and a later invoice needs interest (or vice versa).
        selected_allowed = [
            item
            for item in preview_result.items
            if item.allowed and (selected_ids is None or item.document_id in selected_ids)
        ]
        if any(
            item.fee_amount > ZERO
            or item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
            for item in selected_allowed
        ):
            await kontoplan.ensure_seeded_account(db, company=company, number=REMINDER_FEE_ACCOUNT)
        if any(
            item.interest_amount > ZERO
            or (
                preview_result.plan.include_default_interest
                and item.recommended_kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
            )
            for item in selected_allowed
        ):
            await kontoplan.ensure_seeded_account(
                db, company=company, number=INTEREST_INCOME_ACCOUNT
            )
        email_map = _mod._build_email_map(preview_result.items, recipient_emails)
        should_email = send_emails or (
            respect_plan_auto_email and preview_result.plan.auto_email_via_eea
        )

        # Phase 1: persist each reminder inside a savepoint using pre-uploaded PDFs.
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
                        preloaded_logo=pre_logo,
                        pre_prepared_pdf=preuploaded_by_doc.get(item.document_id),
                        uploaded_keys=all_uploaded_keys,
                    )
            except (InvalidReminderError, ReminderNotAllowedError):
                skipped.append(item.document_id)
                continue

            committed_keys.add(record.reminder.pdf_storage_key)
            idx = len(created)
            target_email = (email_map.get(item.document_id) or "").strip()
            email_error: str | None = None
            if should_email:
                en = is_english()
                if not target_email:
                    skipped_missing_email.append(item.document_id)
                    email_error = (
                        "The customer has no recorded email address"
                        if en
                        else "Kunden mangler registrert e-postadresse"
                    )
                elif not _mod.is_eea_doc_mail_configured():
                    email_error = (
                        "Document email delivery is temporarily unavailable"
                        if en
                        else "E-postutsending av dokumenter er midlertidig utilgjengelig"
                    )
                else:
                    pending_emails.append((idx, record.reminder.id, target_email))

            created.append(
                _mod.CreatedAutoPurringRecord(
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

        # Commit newly persisted reminders BEFORE exiting _try_company_sweep_lock
        # (even when pending_emails is empty) so a concurrent background sweep
        # cannot observe pre-commit state under READ COMMITTED and double-email.
        if created and not db.in_nested_transaction():

            async def _commit_reminders() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_reminders())
    except BaseException:
        if all_uploaded_keys:
            if not committed:
                await bilag_service.cleanup_orphan_blobs(db, storage, all_uploaded_keys)
            else:
                unused_after_commit = tuple(k for k in all_uploaded_keys if k not in committed_keys)
                if unused_after_commit:
                    await bilag_service.cleanup_orphan_blobs(db, storage, unused_after_commit)
        raise

    unused_keys = tuple(k for k in all_uploaded_keys if k not in committed_keys)
    if unused_keys:
        if committed or (
            not created and not db.in_nested_transaction() and not has_uncommitted_writes(db)
        ):
            if not committed:
                # Release read-only Company/AutoPurringPlan/SalesDocument row locks
                # before external storage deletion while keeping ORM state intact.
                await db.commit()
            for key in unused_keys:
                try:
                    await storage.delete(key)
                except Exception:
                    logger.warning("Could not delete unused purring blob %s", key, exc_info=True)
        else:

            async def _delete_unused_purring_blobs() -> None:
                for key in unused_keys:
                    try:
                        await storage.delete(key)
                    except Exception:
                        logger.warning(
                            "Could not delete unused purring blob %s", key, exc_info=True
                        )

            pitr_ledger.schedule_post_commit(db, _delete_unused_purring_blobs)

    # Phase 2: dispatch each outbound email individually after reminders are committed.
    if pending_emails:
        for enum_idx, (idx, reminder_id, target_email) in enumerate(pending_emails):
            prev = created[idx]
            if email_rate_limit_check is not None and enum_idx > 0:
                try:
                    email_rate_limit_check()
                except DocumentEmailRateLimitedError as exc:
                    created[idx] = replace(
                        prev,
                        email_sent=False,
                        email_error=localize_text(str(exc)),
                    )
                    continue
            try:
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
                await run_uninterruptible(db.commit())
                created[idx] = replace(
                    prev,
                    email_sent=log.status.value == "sendt",
                    email_error=log.error_message,
                )
            except Exception:
                logger.warning(
                    "Manual purring email delivery failed for company_id=%s reminder_id=%s",
                    company.id,
                    reminder_id,
                )
                with contextlib.suppress(Exception):
                    await db.rollback()
                    await db.refresh(company)
                created[idx] = replace(
                    prev,
                    email_sent=False,
                    email_error=(
                        "Email delivery failed temporarily"
                        if is_english()
                        else "E-postutsendelse feilet midlertidig"
                    ),
                )

    return _mod.AutoPurringRunResult(
        as_of_date=as_of,
        created=tuple(created),
        skipped_document_ids=tuple(skipped),
        skipped_missing_email_document_ids=tuple(skipped_missing_email),
    )
