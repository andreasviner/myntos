"""PSD2 live balances, bank constraints, and booked transaction sync."""

from __future__ import annotations

import hashlib
import re
from datetime import (
    date,
    timedelta,
)

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.db.session import release_db_before_io
from myntos.domain.bank import (
    service as bank_service,
)
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    InvalidOpenBankingRequestError,
    OpenBankingConsentRequiredError,
    UnknownStatementAccountError,
)
from myntos.domain.bank.models import (
    MAX_BANK_REFERENCE_LENGTH,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
)
from myntos.domain.bank.service import (
    _cut,
)
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
)
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
    canonical_entries_snapshot_bytes,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    PostIoVerify,
    SyncAllAccountItem,
    SyncAllAccountsResult,
    SyncTransactionsResult,
    _dispatch_bank_webhook_best_effort,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from ._sync_remote import (
    _bank_constraints_for_consent as _bank_constraints_for_consent,
)
from ._sync_remote import (
    _fetch_account_sync_remote,
    _FetchedAccountSync,
)
from .consents import (
    _normalise_bban,
    get_connected_account,
)
from .gating import require_plan_access


async def _lock_consent_and_account(
    db: AsyncSession,
    *,
    company_id: int,
    consent_id: int,
    connected_account_id: int,
) -> tuple[BankConsent, BankConnectedAccount]:
    """Lock ``BankConsent -> BankConnectedAccount`` fresh after external HTTP/R2 I/O."""
    locked_consent = await db.scalar(
        select(BankConsent)
        .where(BankConsent.id == consent_id, BankConsent.company_id == company_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_acct = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == connected_account_id,
            BankConnectedAccount.company_id == company_id,
        )
        .options(selectinload(BankConnectedAccount.company_bank_account))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_consent is None or locked_acct is None:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. Opprett eller forny samtykket først."
        )
    return locked_consent, locked_acct


async def _preupload_snapshot_if_needed(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company_id: int,
    acct: BankConnectedAccount,
    company_ba: CompanyBankAccount,
    fetched: _FetchedAccountSync,
) -> tuple[str, str, int, str | None]:
    """Upload the canonical ZTL snapshot outside any DB lock / savepoint when not yet archived."""
    snapshot = canonical_entries_snapshot_bytes(
        provider=acct.provider,
        account_id=acct.external_account_id,
        account_number=company_ba.account,
        from_date=fetched.effective_from,
        to_date=fetched.effective_to,
        entries=fetched.entries,
        booked_balance=fetched.booked_balance,
        available_balance=fetched.available_balance,
        currency=acct.currency,
    )
    digest = hashlib.sha256(snapshot).hexdigest()
    filename = (
        f"ztl-sync-{company_ba.account}-"
        f"{fetched.effective_from.isoformat()}-{fetched.effective_to.isoformat()}.json"
    )
    exists_id = await db.scalar(
        select(BankStatementFile.id).where(
            BankStatementFile.company_id == company_id,
            BankStatementFile.sha256 == digest,
        )
    )
    if exists_id is not None:
        return digest, filename, len(snapshot), None
    await release_db_before_io(db)
    storage_key = await storage.save(
        content=snapshot, filename=filename, content_type="application/json"
    )
    return digest, filename, len(snapshot), storage_key


async def _cleanup_orphan_blob(
    db: AsyncSession, storage: DocumentStorage, storage_key: str | None
) -> None:
    """Delete an unused/rolled-back ZTL snapshot blob without holding DB write locks."""
    if not storage_key:
        return
    from myntos.db.session import has_uncommitted_writes
    from myntos.domain.identity import pitr_ledger

    if db.in_nested_transaction() or has_uncommitted_writes(db):

        async def _delete_after_commit() -> None:
            try:
                await storage.delete(storage_key)
            except Exception:
                logger.warning(
                    "Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True
                )

        pitr_ledger.schedule_post_commit(db, _delete_after_commit)
        return
    await release_db_before_io(db)
    try:
        await storage.delete(storage_key)
    except Exception:
        logger.warning("Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True)


async def fetch_connected_account_balance(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankConnectedAccount:
    """Fetch real-time booked and available balance from ZTL (Test #6)."""
    await require_plan_access(db, company=company)
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    consent = acct.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status not in ACTIVE_CONSENT_STATUSES
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    consent_id = consent.id
    ext_consent_id = consent.external_consent_id
    ext_account_id = acct.external_account_id
    await release_db_before_io(db)
    bal = await client.get_account_balance(
        consent_id=ext_consent_id,
        account_id=ext_account_id,
        psu=psu,
    )
    if post_io_verify is not None:
        await post_io_verify(True)
    consent, acct = await _lock_consent_and_account(
        db,
        company_id=company.id,
        consent_id=consent_id,
        connected_account_id=connected_account_id,
    )
    if consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    now = utc_now()
    acct.booked_balance = bal.booked_amount
    acct.available_balance = bal.available_amount
    acct.balance_currency = bal.available_currency or bal.booked_currency or acct.currency
    acct.balance_fetched_at = now
    acct.updated_at = now
    consent.last_ztl_request_id = bal.ztl_request_id or consent.last_ztl_request_id
    await db.flush()
    return acct


def _resolve_company_bank_account_match(
    acct: BankConnectedAccount,
    *,
    by_bban: dict[str, CompanyBankAccount],
) -> CompanyBankAccount | None:
    if acct.company_bank_account is not None:
        return acct.company_bank_account
    bban_norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
    return by_bban.get(bban_norm) if bban_norm else None


async def _persist_account_sync(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    acct: BankConnectedAccount,
    consent: BankConsent,
    company_ba: CompanyBankAccount,
    fetched: _FetchedAccountSync,
    snapshot_digest: str,
    snapshot_filename: str,
    snapshot_byte_size: int,
    preuploaded_storage_key: str | None,
    user_id: int | None,
) -> SyncTransactionsResult:
    """Persist one already-fetched ZTL account sync (DB-only; zero external HTTP/R2)."""
    consent, acct = await _lock_consent_and_account(
        db,
        company_id=company.id,
        consent_id=consent.id,
        connected_account_id=acct.id,
    )
    if consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. Opprett eller forny samtykket først."
        )
    if acct.company_bank_account_id is None:
        acct.company_bank_account_id = company_ba.id
        acct.company_bank_account = company_ba
    consent.last_ztl_request_id = fetched.req_id or consent.last_ztl_request_id
    if fetched.balance_updated:
        acct.booked_balance = fetched.booked_balance
        acct.available_balance = fetched.available_balance
        acct.balance_currency = fetched.balance_currency
        acct.balance_fetched_at = fetched.balance_fetched_at

    plan = await bank_service.plan_bank_lines(
        db,
        company_id=company.id,
        bank_account_id=company_ba.id,
        entries=fetched.parsed_entries,
        source="ztl-v2",
        skip_semantic_matches=True,
        mutate_existing=True,
        heal_duplicates=True,
        sync_from_date=fetched.effective_from,
        sync_to_date=fetched.effective_to,
    )
    planned_rows = [(row.dedup_key, row.entry, row.known) for row in plan.rows]
    lines_new = sum(1 for _, _, known in planned_rows if not known)
    lines_known = sum(1 for _, _, known in planned_rows if known)

    now = utc_now()
    acct.last_synced_at = now
    acct.updated_at = now
    consent.last_synced_at = now

    existing_file = await db.scalar(
        select(BankStatementFile)
        .where(
            BankStatementFile.company_id == company.id,
            BankStatementFile.sha256 == snapshot_digest,
        )
        .options(selectinload(BankStatementFile.statements))
    )
    if existing_file is not None:
        if preuploaded_storage_key is not None:
            await _cleanup_orphan_blob(db, storage, preuploaded_storage_key)
        stmt_id = existing_file.statements[0].id if existing_file.statements else None
        await db.flush()
        auto_settled = await bank_service.auto_settle_exact_kid_matches(
            db,
            company=company,
            bank_account_id=company_ba.id,
            created_by_user_id=user_id,
        )
        return SyncTransactionsResult(
            connected_account=acct,
            statement_id=stmt_id,
            from_date=fetched.effective_from,
            to_date=fetched.effective_to,
            lines_new=0,
            lines_known=lines_known + lines_new,
            skipped_unbooked=fetched.skipped_unbooked,
            booked_balance=fetched.booked_balance,
            available_balance=fetched.available_balance,
            balance_currency=fetched.balance_currency,
            ais_max_date_range_months=fetched.max_months,
            ais_max_date_range_note=fetched.max_note,
            auto_settled_invoices_count=auto_settled.customer_invoices_settled,
            auto_settled_supplier_invoices_count=auto_settled.supplier_invoices_settled,
        )

    assert preuploaded_storage_key is not None  # noqa: S101 - uploaded before DB locks
    try:
        archived = BankStatementFile(
            company_id=company.id,
            filename=snapshot_filename,
            content_type="application/json",
            byte_size=snapshot_byte_size,
            sha256=snapshot_digest,
            storage_key=preuploaded_storage_key,
            camt_version="ztl-v2",
            message_id=_cut(fetched.req_id, 128),
            uploaded_by_user_id=user_id,
        )
        db.add(archived)
        await db.flush()

        net_delta = sum(
            (e.amount if e.direction == CashFlowDirection.INN else -e.amount)
            for e in fetched.parsed_entries
        )
        opening_bal = (fetched.closing_bal - net_delta).quantize(ORE)

        statement = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=company_ba.id,
            statement_ref=_cut(
                f"ZTL-{fetched.effective_from.isoformat()}-{fetched.effective_to.isoformat()}",
                128,
            )
            or "ZTL-SYNC",
            from_date=fetched.effective_from,
            to_date=fetched.effective_to,
            opening_balance=opening_bal,
            closing_balance=fetched.closing_bal,
            has_verified_balance=fetched.has_verified_balance,
            lines_new=lines_new,
            lines_known=lines_known,
        )
        db.add(statement)
        await db.flush()

        for dedup_key, parsed_row, known in planned_rows:
            if known:
                continue
            db.add(
                BankStatementLine(
                    company_id=company.id,
                    statement_id=statement.id,
                    bank_account_id=company_ba.id,
                    dedup_key=dedup_key,
                    booking_date=parsed_row.booking_date,
                    value_date=parsed_row.value_date,
                    amount=parsed_row.amount,
                    direction=parsed_row.direction,
                    currency=parsed_row.original_currency or parsed_row.currency,
                    counterparty_name=_cut(parsed_row.counterparty_name, 255),
                    remittance=_cut(parsed_row.remittance, 1000),
                    kid=_cut(parsed_row.kid, 64),
                    end_to_end_id=_cut(parsed_row.end_to_end_id, 64),
                    bank_reference=_cut(parsed_row.bank_reference, MAX_BANK_REFERENCE_LENGTH),
                    additional_info=_cut(parsed_row.additional_info, 500),
                )
            )
        await db.flush()

        auto_settled = await bank_service.auto_settle_exact_kid_matches(
            db,
            company=company,
            bank_account_id=company_ba.id,
            created_by_user_id=user_id,
        )
    except IntegrityError as error:
        raise BankStatementConflictError(
            "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen."
        ) from error

    if lines_new > 0:
        await _dispatch_bank_webhook_best_effort(
            db,
            company_id=company.id,
            event_type="bank.transaksjoner_synkronisert",
            resource_type="bank_connected_account",
            resource_id=acct.id,
            data={
                "connected_account_id": acct.id,
                "lines_new": lines_new,
                "lines_known": lines_known,
                "auto_settled_invoices_count": auto_settled.customer_invoices_settled,
                "auto_settled_supplier_invoices_count": auto_settled.supplier_invoices_settled,
                "from_date": fetched.effective_from.isoformat(),
                "to_date": fetched.effective_to.isoformat(),
            },
        )

    return SyncTransactionsResult(
        connected_account=acct,
        statement_id=statement.id,
        from_date=fetched.effective_from,
        to_date=fetched.effective_to,
        lines_new=lines_new,
        lines_known=lines_known,
        skipped_unbooked=fetched.skipped_unbooked,
        booked_balance=fetched.booked_balance,
        available_balance=fetched.available_balance,
        balance_currency=fetched.balance_currency,
        ais_max_date_range_months=fetched.max_months,
        ais_max_date_range_note=fetched.max_note,
        auto_settled_invoices_count=auto_settled.customer_invoices_settled,
        auto_settled_supplier_invoices_count=auto_settled.supplier_invoices_settled,
    )


async def sync_connected_account_transactions(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    connected_account_id: int,
    from_date: date | None = None,
    to_date: date | None = None,
    psu: PsuContext | None = None,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> SyncTransactionsResult:
    """Sync booked ZTL AIS transactions into ``BankStatementLine`` (Test #7).

    Uses ``camt.dedup_keys`` so live PSD2 sync and manual ``camt.053`` uploads
    share identical idempotency keys and never create duplicate bank lines.
    """
    await require_plan_access(db, company=company)
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    consent = acct.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status not in ACTIVE_CONSENT_STATUSES
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. Opprett eller forny samtykket først."
        )

    # Resolve target CompanyBankAccount for bank reconciliation before HTTP (read-only).
    company_ba = acct.company_bank_account
    if company_ba is None:
        bban_norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
        if bban_norm:
            company_ba = await db.scalar(
                select(CompanyBankAccount).where(
                    CompanyBankAccount.company_id == company.id,
                    CompanyBankAccount.account == bban_norm,
                )
            )
    if company_ba is None:
        display_acct = acct.bban or acct.iban or acct.external_account_id
        raise UnknownStatementAccountError(
            f"Bankkontoen {display_acct} er ikke registrert på dette selskapet ennå. "
            "Legg kontoen til under Selskapet (/organisasjon/#selskap) "
            "før du synkroniserer transaksjoner."
        )

    fetched = await _fetch_account_sync_remote(
        db,
        acct=acct,
        consent=consent,
        from_date=from_date,
        to_date=to_date,
        psu=psu,
        client=client,
    )
    digest, filename, byte_size, preuploaded_key = await _preupload_snapshot_if_needed(
        db,
        storage,
        company_id=company.id,
        acct=acct,
        company_ba=company_ba,
        fetched=fetched,
    )
    try:
        if post_io_verify is not None:
            await post_io_verify(True)
        return await _persist_account_sync(
            db,
            storage,
            company=company,
            acct=acct,
            consent=consent,
            company_ba=company_ba,
            fetched=fetched,
            snapshot_digest=digest,
            snapshot_filename=filename,
            snapshot_byte_size=byte_size,
            preuploaded_storage_key=preuploaded_key,
            user_id=user_id,
        )
    except BaseException:
        if preuploaded_key is not None:
            await bilag_service.cleanup_orphan_blobs(db, storage, [preuploaded_key])
        elif not db.in_nested_transaction():
            await db.rollback()
        raise


def _domain_error_code(exc: Exception) -> str:
    """Derive a stable snake_case machine code matching ``myntos.api.errors``."""
    raw = type(exc).__name__.removesuffix("Error")
    return re.sub(r"(?<!^)(?=[A-Z])", "_", raw).lower() or "open_banking_error"


async def sync_all_company_accounts(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    from_date: date | None = None,
    to_date: date | None = None,
    only_if_stale_minutes: int | None = None,
    psu: PsuContext | None = None,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> SyncAllAccountsResult:
    """Sync every active connected PSD2 account linked to a ``CompanyBankAccount``.

    Isolates per-account errors inside savepoints so an unlinked or temporarily
    failing account never aborts syncing of the company's other bank accounts.
    When ``only_if_stale_minutes`` is set (used for automatic fetch on opening
    ``/bank/``), accounts synced within that many minutes are skipped cleanly
    without hitting the bank, and previously synced stale accounts fetch an
    incremental 14-day overlap window when ``from_date`` is omitted.
    Returns exact counts including how many newly synced incoming bank lines
    match an open customer invoice by KID.
    """
    await require_plan_access(db, company=company)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise InvalidOpenBankingRequestError("Fra-dato kan ikke være etter til-dato.")
    stale_cutoff = (
        utc_now() - timedelta(minutes=only_if_stale_minutes)
        if only_if_stale_minutes is not None
        else None
    )
    oslo_today = oslo_now().date()

    accounts = list(
        await db.scalars(
            select(BankConnectedAccount)
            .where(BankConnectedAccount.company_id == company.id)
            .options(
                selectinload(BankConnectedAccount.consent),
                selectinload(BankConnectedAccount.company_bank_account),
            )
            .order_by(BankConnectedAccount.id.asc())
        )
    )
    company_bas = list(
        await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    )
    ba_by_number = {ba.account: ba for ba in company_bas}

    # If multiple active consents cover the same CompanyBankAccount (e.g. early
    # renewal or double connection), sync only the newest/strongest active
    # connected account so we never burn 2x PSD2 quota or mix consent-scoped IDs.
    preferred_by_ba: dict[int, tuple[tuple[int, int], int]] = {}
    for acct in accounts:
        consent = acct.consent
        if (
            consent is None
            or not consent.external_consent_id
            or consent.status not in ACTIVE_CONSENT_STATUSES
        ):
            continue
        resolved_ba = acct.company_bank_account
        if resolved_ba is None:
            bban_norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
            if bban_norm:
                resolved_ba = ba_by_number.get(bban_norm)
        if resolved_ba is None:
            continue
        status_rank = 2 if consent.status == "aktiv" else 1
        priority = (status_rank, acct.id)
        current_best = preferred_by_ba.get(resolved_ba.id)
        if current_best is None or priority > current_best[0]:
            preferred_by_ba[resolved_ba.id] = (priority, acct.id)
    preferred_acct_ids_by_ba = {ba_id: aid for ba_id, (_, aid) in preferred_by_ba.items()}

    slots: list[SyncAllAccountItem | None] = [None] * len(accounts)
    to_fetch: list[
        tuple[int, BankConnectedAccount, BankConsent, CompanyBankAccount, str, date | None]
    ] = []
    synced_statement_ids: list[int] = []
    accounts_synced = 0
    accounts_skipped = 0
    accounts_failed = 0
    total_lines_new = 0
    total_lines_known = 0
    total_auto_settled_invoices = 0
    total_auto_settled_supplier_invoices = 0

    def _sync_skip_item(
        acct_id: int,
        ba_id: int | None,
        acct_name: str | None,
        acct_number: str,
        code: str,
        detail: str,
    ) -> SyncAllAccountItem:
        return SyncAllAccountItem(
            connected_account_id=acct_id,
            company_bank_account_id=ba_id,
            account_name=acct_name,
            account_number=acct_number,
            status="skipped",
            error_code=code,
            error_detail=detail,
        )

    for slot_idx, acct in enumerate(accounts):
        acct_id = acct.id
        acct_name = acct.name
        consent = acct.consent
        company_ba = _resolve_company_bank_account_match(acct, by_bban=ba_by_number)
        acct_number = (
            company_ba.account
            if company_ba is not None
            else (acct.bban or acct.iban or acct.external_account_id)
        )

        if (
            consent is None
            or not consent.external_consent_id
            or consent.status not in ACTIVE_CONSENT_STATUSES
        ):
            accounts_skipped += 1
            slots[slot_idx] = _sync_skip_item(
                acct_id,
                company_ba.id if company_ba is not None else None,
                acct_name,
                acct_number,
                "open_banking_consent_required",
                "Banksamtykket for denne kontoen er ikke aktivt.",
            )
            continue

        if company_ba is None:
            accounts_skipped += 1
            slots[slot_idx] = _sync_skip_item(
                acct_id,
                None,
                acct_name,
                acct_number,
                "unknown_statement_account",
                "Bankkontoen er ikke koblet til en registrert firmakonto under Selskapet.",
            )
            continue

        ba_id = company_ba.id
        if preferred_acct_ids_by_ba.get(ba_id) != acct_id:
            accounts_skipped += 1
            slots[slot_idx] = _sync_skip_item(
                acct_id,
                ba_id,
                acct_name,
                acct_number,
                "superseded_connected_account",
                "Kontoen dekkes allerede av et nyere aktivt banksamtykke.",
            )
            continue

        if (
            stale_cutoff is not None
            and acct.last_synced_at is not None
            and as_utc(acct.last_synced_at) >= stale_cutoff
        ):
            accounts_skipped += 1
            slots[slot_idx] = _sync_skip_item(
                acct_id,
                ba_id,
                acct_name,
                acct_number,
                "already_fresh",
                "Kontoen ble synkronisert nylig og er allerede oppdatert.",
            )
            continue

        acct_from_date = from_date
        if acct_from_date is None and stale_cutoff is not None and acct.last_synced_at is not None:
            acct_from_date = min(
                oslo_today,
                oslo_now(acct.last_synced_at).date() - timedelta(days=14),
            )
        to_fetch.append((slot_idx, acct, consent, company_ba, acct_number, acct_from_date))

    def _sync_error_item(
        acct: BankConnectedAccount, ba_id: int, acct_number: str, exc: Exception, detail: str
    ) -> SyncAllAccountItem:
        return SyncAllAccountItem(
            connected_account_id=acct.id,
            company_bank_account_id=ba_id,
            account_name=acct.name,
            account_number=acct_number,
            status="error",
            error_code=_domain_error_code(exc),
            error_detail=detail,
        )

    # Phase 1 (HTTP + R2 only, outside any savepoint / DB write): fetch entries,
    # balances, and Norges Bank FX rates, then pre-upload any new snapshot blobs.
    fetched_ready: list[
        tuple[
            int,
            BankConnectedAccount,
            BankConsent,
            CompanyBankAccount,
            str,
            _FetchedAccountSync,
            str,
            str,
            int,
            str | None,
        ]
    ] = []
    pending_unpersisted_keys: set[str] = set()
    try:
        for slot_idx, acct, consent, company_ba, acct_number, acct_from_date in to_fetch:
            try:
                fetched = await _fetch_account_sync_remote(
                    db,
                    acct=acct,
                    consent=consent,
                    from_date=acct_from_date,
                    to_date=to_date,
                    psu=psu,
                    client=client,
                )
                (
                    digest,
                    filename,
                    byte_size,
                    preuploaded_key,
                ) = await _preupload_snapshot_if_needed(
                    db,
                    storage,
                    company_id=company.id,
                    acct=acct,
                    company_ba=company_ba,
                    fetched=fetched,
                )
            except LedgerError as exc:
                accounts_failed += 1
                logger.warning(
                    "Bulk PSD2 AIS sync failed for company=%s connected_account=%s (%s)",
                    company.id,
                    acct.id,
                    type(exc).__name__,
                )
                slots[slot_idx] = _sync_error_item(
                    acct, company_ba.id, acct_number, exc, str(exc)[:500]
                )
                continue
            except Exception as exc:
                accounts_failed += 1
                logger.exception(
                    "Unexpected error during bulk PSD2 AIS sync for company=%s "
                    "connected_account=%s",
                    company.id,
                    acct.id,
                )
                slots[slot_idx] = _sync_error_item(
                    acct,
                    company_ba.id,
                    acct_number,
                    exc,
                    "Uventet feil ved synkronisering av bankkontoen.",
                )
                continue
            if preuploaded_key is not None:
                pending_unpersisted_keys.add(preuploaded_key)
            fetched_ready.append(
                (
                    slot_idx,
                    acct,
                    consent,
                    company_ba,
                    acct_number,
                    fetched,
                    digest,
                    filename,
                    byte_size,
                    preuploaded_key,
                )
            )

        # Phase 2 (DB-only, per-account savepoint): persist snapshots, statements, lines.
        if post_io_verify is not None and to_fetch:
            await post_io_verify(bool(fetched_ready))
        for (
            slot_idx,
            acct,
            consent,
            company_ba,
            acct_number,
            fetched,
            digest,
            filename,
            byte_size,
            preuploaded_key,
        ) in fetched_ready:
            try:
                async with db.begin_nested():
                    sync_res = await _persist_account_sync(
                        db,
                        storage,
                        company=company,
                        acct=acct,
                        consent=consent,
                        company_ba=company_ba,
                        fetched=fetched,
                        snapshot_digest=digest,
                        snapshot_filename=filename,
                        snapshot_byte_size=byte_size,
                        preuploaded_storage_key=preuploaded_key,
                        user_id=user_id,
                    )
            except LedgerError as exc:
                if preuploaded_key is not None:
                    pending_unpersisted_keys.discard(preuploaded_key)
                await _cleanup_orphan_blob(db, storage, preuploaded_key)
                accounts_failed += 1
                logger.warning(
                    "Bulk PSD2 AIS persist failed for company=%s connected_account=%s (%s)",
                    company.id,
                    acct.id,
                    type(exc).__name__,
                )
                slots[slot_idx] = _sync_error_item(
                    acct, company_ba.id, acct_number, exc, str(exc)[:500]
                )
                continue
            except Exception as exc:
                if preuploaded_key is not None:
                    pending_unpersisted_keys.discard(preuploaded_key)
                await _cleanup_orphan_blob(db, storage, preuploaded_key)
                accounts_failed += 1
                logger.exception(
                    "Unexpected error persisting bulk PSD2 AIS sync for company=%s account=%s",
                    company.id,
                    acct.id,
                )
                slots[slot_idx] = _sync_error_item(
                    acct,
                    company_ba.id,
                    acct_number,
                    exc,
                    "Uventet feil ved synkronisering av bankkontoen.",
                )
                continue

            # Keep preuploaded_key in pending_unpersisted_keys until the outer
            # transaction commits: a later savepoint or outer BaseException rolls back
            # every prior account in this batch, so all uncommitted snapshot blobs must
            # remain eligible for cleanup on outer rollback.
            accounts_synced += 1
            total_lines_new += sync_res.lines_new
            total_lines_known += sync_res.lines_known
            total_auto_settled_invoices += sync_res.auto_settled_invoices_count
            total_auto_settled_supplier_invoices += sync_res.auto_settled_supplier_invoices_count
            if sync_res.lines_new > 0 and sync_res.statement_id is not None:
                synced_statement_ids.append(sync_res.statement_id)
            slots[slot_idx] = SyncAllAccountItem(
                connected_account_id=acct.id,
                company_bank_account_id=company_ba.id,
                account_name=acct.name,
                account_number=acct_number,
                status="synced",
                statement_id=sync_res.statement_id,
                from_date=sync_res.from_date,
                to_date=sync_res.to_date,
                lines_new=sync_res.lines_new,
                lines_known=sync_res.lines_known,
                skipped_unbooked=sync_res.skipped_unbooked,
                booked_balance=sync_res.booked_balance,
                available_balance=sync_res.available_balance,
                balance_currency=sync_res.balance_currency,
                auto_settled_invoices_count=sync_res.auto_settled_invoices_count,
                auto_settled_supplier_invoices_count=sync_res.auto_settled_supplier_invoices_count,
            )
    except BaseException:
        if pending_unpersisted_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, sorted(pending_unpersisted_keys))
        elif not db.in_nested_transaction():
            await db.rollback()
        raise

    results = [item for item in slots if item is not None]

    remaining_kid_matches = 0
    if synced_statement_ids:
        kid_lines = list(
            await db.scalars(
                select(BankStatementLine).where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.statement_id.in_(synced_statement_ids),
                    BankStatementLine.direction == CashFlowDirection.INN,
                    BankStatementLine.kid.is_not(None),
                    BankStatementLine.transaction_pk.is_(None),
                )
            )
        )
        if kid_lines:
            hints = await bank_service.invoices_by_kid(
                db,
                company=company,
                kids=[line.kid for line in kid_lines if line.kid],
            )
            remaining_kid_matches = sum(
                1
                for line in kid_lines
                if line.kid
                and (hint := hints.get(line.kid)) is not None
                and hint.outstanding > ZERO
            )

    kid_invoice_matches_count = total_auto_settled_invoices + remaining_kid_matches

    return SyncAllAccountsResult(
        accounts_synced=accounts_synced,
        accounts_skipped=accounts_skipped,
        accounts_failed=accounts_failed,
        total_lines_new=total_lines_new,
        total_lines_known=total_lines_known,
        kid_invoice_matches_count=kid_invoice_matches_count,
        auto_settled_invoices_count=total_auto_settled_invoices,
        auto_settled_supplier_invoices_count=total_auto_settled_supplier_invoices,
        results=tuple(results),
    )
