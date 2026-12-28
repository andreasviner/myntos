"""PSD2 live balances, bank constraints, and booked transaction sync."""

from __future__ import annotations

import hashlib
import re
from datetime import (
    date,
    timedelta,
)
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.domain.bank import (
    camt,
)
from myntos.domain.bank import (
    service as bank_service,
)
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    BankStatementError,
    InvalidOpenBankingRequestError,
    OpenBankingConsentRequiredError,
    UnknownStatementAccountError,
    UnsupportedStatementCurrencyError,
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
from myntos.integrations import (
    norgesbank,
    open_banking,
    ztl,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlAccountEntry,
    ZtlClient,
    ZtlSupportedBank,
    canonical_entries_snapshot_bytes,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    ACTIVE_CONSENT_STATUSES,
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
from .consents import (
    _normalise_bban,
    get_connected_account,
)
from .gating import require_plan_access


async def fetch_connected_account_balance(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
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
    bal = await client.get_account_balance(
        consent_id=consent.external_consent_id,
        account_id=acct.external_account_id,
        psu=psu,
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


async def _bank_constraints_for_consent(
    consent: BankConsent, *, client: ZtlClient
) -> tuple[ZtlSupportedBank | None, ztl.ZtlBankConstraint | None]:
    if not consent.bic:
        return None, None
    country = "NO"
    if len(consent.bic) >= 6:
        cc = consent.bic[4:6].upper()
        if cc in {"NO", "SE", "DK"}:
            country = cc
    try:
        banks = await client.list_supported_banks(country)
    except (BankStatementError, httpx.HTTPError):
        logger.debug("Could not load ZTL bank constraints for consent %s", consent.id)
        return None, None
    bank = next((b for b in banks if b.bic == consent.bic.upper()), None)
    if bank is None:
        return None, None
    return bank, bank.effective_constraints(consent.bank_branch)


def _ztl_entry_to_provider_tx(entry: ZtlAccountEntry) -> open_banking.ProviderTransaction | None:
    if entry.booking_date is None or entry.amount <= ZERO:
        return None
    is_credit = entry.entry_type.strip().lower() == "credit"
    direction = CashFlowDirection.INN if is_credit else CashFlowDirection.UT
    counterparty = entry.debtor_name if is_credit else entry.creditor_name
    if not counterparty:
        counterparty = entry.creditor_name if is_credit else entry.debtor_name
    return open_banking.ProviderTransaction(
        booking_date=entry.booking_date,
        value_date=entry.value_date,
        amount=entry.amount,
        direction=direction,
        currency=entry.currency,
        counterparty_name=counterparty,
        remittance=entry.remittance_unstructured,
        kid=entry.remittance_reference,
        end_to_end_id=entry.end_to_end_id,
        provider_reference=entry.transaction_id,
        additional_info=entry.purpose_text,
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

    # Resolve target CompanyBankAccount for bank reconciliation.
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
            if company_ba is not None:
                acct.company_bank_account_id = company_ba.id
                acct.company_bank_account = company_ba
    if company_ba is None:
        display_acct = acct.bban or acct.iban or acct.external_account_id
        raise UnknownStatementAccountError(
            f"Bankkontoen {display_acct} er ikke registrert på dette selskapet ennå. "
            "Legg kontoen til under Selskapet (/organisasjon/#selskap) "
            "før du synkroniserer transaksjoner."
        )

    _, constraints = await _bank_constraints_for_consent(consent, client=client)
    max_months = constraints.ais_max_date_range_months if constraints else 12
    max_note = constraints.ais_max_date_range_note if constraints else None

    today = oslo_now().date()
    effective_to = to_date or today
    if from_date is not None:
        effective_from = from_date
    else:
        # Respect bank's declared range; fresh consents (<1h) may support up to 24 months
        # when the bank notes it (e.g. SpareBank 1 / Danske Bank).
        months_back = max_months or 12
        if (
            max_note
            and consent.granted_at is not None
            and (utc_now() - as_utc(consent.granted_at)) < timedelta(minutes=50)
            and "24" in max_note
        ):
            months_back = max(months_back, 24)
        effective_from = effective_to - timedelta(days=months_back * 30)

    if effective_from > effective_to:
        raise InvalidOpenBankingRequestError("Fra-dato kan ikke være etter til-dato.")

    entries, req_id = await client.get_account_entries(
        consent_id=consent.external_consent_id,
        account_id=acct.external_account_id,
        from_date=effective_from,
        to_date=effective_to,
        extended=True,
        psu=psu,
    )
    consent.last_ztl_request_id = req_id or consent.last_ztl_request_id

    # Refresh real-time balance alongside transaction sync so Kontoavstemming stays exact.
    # PSD2 only gives the balance of this moment, so it belongs to the Oslo day it was fetched
    # on. It closes a statement that ends that same day, and no other.
    balance_day: date | None = None
    booked_balance = acct.booked_balance
    available_balance = acct.available_balance
    balance_currency = acct.balance_currency or acct.currency
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id,
            account_id=acct.external_account_id,
            psu=psu,
        )
        booked_balance = bal.booked_amount
        available_balance = bal.available_amount
        balance_currency = bal.available_currency or bal.booked_currency or acct.currency
        acct.booked_balance = booked_balance
        acct.available_balance = available_balance
        acct.balance_currency = balance_currency
        acct.balance_fetched_at = utc_now()
        balance_day = oslo_now(acct.balance_fetched_at).date()
    except (BankStatementError, httpx.HTTPError):
        logger.warning("Balance refresh during AIS sync failed for connected account %s", acct.id)

    skipped_unbooked = 0
    provider_txs: list[open_banking.ProviderTransaction] = []
    for entry in entries:
        if entry.status.strip().lower() != "booked":
            skipped_unbooked += 1
            continue
        converted = _ztl_entry_to_provider_tx(entry)
        if converted is not None:
            provider_txs.append(converted)

    parsed_entries = list(open_banking.provider_transactions_to_parsed_entries(provider_txs))

    # Convert foreign-currency entries to NOK via Norges Bank (same rule as camt.053).
    rates: dict[tuple[str, date], Decimal] = {}
    if any(e.currency != camt.NOK for e in parsed_entries):
        converted_entries: list[camt.ParsedEntry] = []
        for parsed_entry in parsed_entries:
            if parsed_entry.currency == camt.NOK:
                converted_entries.append(parsed_entry)
                continue
            rate_key = (parsed_entry.currency, parsed_entry.booking_date)
            if rate_key not in rates:
                try:
                    quoted = await norgesbank.rate_for(
                        parsed_entry.currency, on=parsed_entry.booking_date
                    )
                except norgesbank.RateUnavailableError as error:
                    raise UnsupportedStatementCurrencyError(
                        f"Fant ikke valutakurs fra Norges Bank for {parsed_entry.currency} per "
                        f"{parsed_entry.booking_date.isoformat()}."
                    ) from error
                rates[rate_key] = quoted.kroner_per_unit
            nok_amount = (parsed_entry.amount * rates[rate_key]).quantize(ORE)
            converted_entries.append(
                camt.ParsedEntry(
                    booking_date=parsed_entry.booking_date,
                    value_date=parsed_entry.value_date,
                    amount=nok_amount,
                    direction=parsed_entry.direction,
                    currency=camt.NOK,
                    counterparty_name=parsed_entry.counterparty_name,
                    remittance=parsed_entry.remittance,
                    kid=parsed_entry.kid,
                    end_to_end_id=parsed_entry.end_to_end_id,
                    bank_reference=parsed_entry.bank_reference,
                    additional_info=parsed_entry.additional_info,
                    reversal=parsed_entry.reversal,
                    original_currency=parsed_entry.original_currency or parsed_entry.currency,
                    original_amount=parsed_entry.original_amount or parsed_entry.amount,
                )
            )
        parsed_entries = converted_entries

    plan = await bank_service.plan_bank_lines(
        db,
        company_id=company.id,
        bank_account_id=company_ba.id,
        entries=parsed_entries,
        source="ztl-v2",
        skip_semantic_matches=True,
        mutate_existing=True,
        heal_duplicates=True,
        sync_from_date=effective_from,
        sync_to_date=effective_to,
    )
    planned_rows = [(row.dedup_key, row.entry, row.known) for row in plan.rows]
    lines_new = sum(1 for _, _, known in planned_rows if not known)
    lines_known = sum(1 for _, _, known in planned_rows if known)

    now = utc_now()
    acct.last_synced_at = now
    acct.updated_at = now
    consent.last_synced_at = now

    # Archive canonical JSON snapshot as primary documentation & persist statement + new lines.
    snapshot = canonical_entries_snapshot_bytes(
        provider=acct.provider,
        account_id=acct.external_account_id,
        account_number=company_ba.account,
        from_date=effective_from,
        to_date=effective_to,
        entries=entries,
        booked_balance=booked_balance,
        available_balance=available_balance,
        currency=acct.currency,
    )
    digest = hashlib.sha256(snapshot).hexdigest()
    existing_file = await db.scalar(
        select(BankStatementFile)
        .where(BankStatementFile.company_id == company.id, BankStatementFile.sha256 == digest)
        .options(selectinload(BankStatementFile.statements))
    )
    if existing_file is not None:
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
            from_date=effective_from,
            to_date=effective_to,
            lines_new=0,
            lines_known=lines_known + lines_new,
            skipped_unbooked=skipped_unbooked,
            booked_balance=booked_balance,
            available_balance=available_balance,
            balance_currency=balance_currency,
            ais_max_date_range_months=max_months,
            ais_max_date_range_note=max_note,
            auto_settled_invoices_count=auto_settled.customer_invoices_settled,
            auto_settled_supplier_invoices_count=auto_settled.supplier_invoices_settled,
        )

    filename = (
        f"ztl-sync-{company_ba.account}-"
        f"{effective_from.isoformat()}-{effective_to.isoformat()}.json"
    )
    storage_key = await storage.save(
        content=snapshot, filename=filename, content_type="application/json"
    )
    try:
        archived = BankStatementFile(
            company_id=company.id,
            filename=filename,
            content_type="application/json",
            byte_size=len(snapshot),
            sha256=digest,
            storage_key=storage_key,
            camt_version="ztl-v2",
            message_id=_cut(req_id, 128),
            uploaded_by_user_id=user_id,
        )
        db.add(archived)
        await db.flush()

        net_delta = sum(
            (e.amount if e.direction == CashFlowDirection.INN else -e.amount)
            for e in parsed_entries
        )
        has_verified_balance = booked_balance is not None and balance_day == effective_to
        closing_bal = ZERO
        if booked_balance is not None and has_verified_balance:
            bal_ccy = (balance_currency or acct.currency or camt.NOK).upper()
            if bal_ccy == camt.NOK:
                closing_bal = booked_balance.quantize(ORE)
            else:
                bal_rate_key = (bal_ccy, effective_to)
                if bal_rate_key not in rates:
                    try:
                        quoted = await norgesbank.rate_for(bal_ccy, on=effective_to)
                        rates[bal_rate_key] = quoted.kroner_per_unit
                    except norgesbank.RateUnavailableError:
                        logger.warning(
                            "Norges Bank FX rate unavailable for balance currency %s on %s "
                            "(connected account %s); omitting verified NOK closing balance",
                            bal_ccy,
                            effective_to.isoformat(),
                            acct.id,
                        )
                        has_verified_balance = False
                if has_verified_balance:
                    closing_bal = (booked_balance * rates[bal_rate_key]).quantize(ORE)
        opening_bal = (closing_bal - net_delta).quantize(ORE)

        statement = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=company_ba.id,
            statement_ref=_cut(f"ZTL-{effective_from.isoformat()}-{effective_to.isoformat()}", 128)
            or "ZTL-SYNC",
            from_date=effective_from,
            to_date=effective_to,
            opening_balance=opening_bal,
            closing_balance=closing_bal,
            has_verified_balance=has_verified_balance,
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
    except IntegrityError as error:
        try:
            await storage.delete(storage_key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True
            )
        raise BankStatementConflictError(
            "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen."
        ) from error
    except Exception:
        try:
            await storage.delete(storage_key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True
            )
        raise

    auto_settled = await bank_service.auto_settle_exact_kid_matches(
        db,
        company=company,
        bank_account_id=company_ba.id,
        created_by_user_id=user_id,
    )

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
                "from_date": effective_from.isoformat(),
                "to_date": effective_to.isoformat(),
            },
        )

    return SyncTransactionsResult(
        connected_account=acct,
        statement_id=statement.id,
        from_date=effective_from,
        to_date=effective_to,
        lines_new=lines_new,
        lines_known=lines_known,
        skipped_unbooked=skipped_unbooked,
        booked_balance=booked_balance,
        available_balance=available_balance,
        balance_currency=balance_currency,
        ais_max_date_range_months=max_months,
        ais_max_date_range_note=max_note,
        auto_settled_invoices_count=auto_settled.customer_invoices_settled,
        auto_settled_supplier_invoices_count=auto_settled.supplier_invoices_settled,
    )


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

    results: list[SyncAllAccountItem] = []
    synced_statement_ids: list[int] = []
    accounts_synced = 0
    accounts_skipped = 0
    accounts_failed = 0
    total_lines_new = 0
    total_lines_known = 0
    total_auto_settled_invoices = 0
    total_auto_settled_supplier_invoices = 0

    for acct in accounts:
        acct_id = acct.id
        acct_name = acct.name
        consent = acct.consent
        company_ba = acct.company_bank_account
        if company_ba is None:
            bban_norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
            if bban_norm:
                company_ba = ba_by_number.get(bban_norm)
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
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=company_ba.id if company_ba is not None else None,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="skipped",
                    error_code="open_banking_consent_required",
                    error_detail="Banksamtykket for denne kontoen er ikke aktivt.",
                )
            )
            continue

        if company_ba is None:
            accounts_skipped += 1
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=None,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="skipped",
                    error_code="unknown_statement_account",
                    error_detail=(
                        "Bankkontoen er ikke koblet til en registrert firmakonto under Selskapet."
                    ),
                )
            )
            continue

        ba_id = company_ba.id
        if preferred_acct_ids_by_ba.get(ba_id) != acct_id:
            accounts_skipped += 1
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=ba_id,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="skipped",
                    error_code="superseded_connected_account",
                    error_detail="Kontoen dekkes allerede av et nyere aktivt banksamtykke.",
                )
            )
            continue

        if (
            stale_cutoff is not None
            and acct.last_synced_at is not None
            and as_utc(acct.last_synced_at) >= stale_cutoff
        ):
            accounts_skipped += 1
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=ba_id,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="skipped",
                    error_code="already_fresh",
                    error_detail="Kontoen ble synkronisert nylig og er allerede oppdatert.",
                )
            )
            continue

        acct_from_date = from_date
        if acct_from_date is None and stale_cutoff is not None and acct.last_synced_at is not None:
            acct_from_date = min(
                oslo_today,
                oslo_now(acct.last_synced_at).date() - timedelta(days=14),
            )

        try:
            async with db.begin_nested():
                sync_res = await sync_connected_account_transactions(
                    db,
                    storage,
                    company=company,
                    connected_account_id=acct_id,
                    from_date=acct_from_date,
                    to_date=to_date,
                    psu=psu,
                    user_id=user_id,
                    client=client,
                )
        except LedgerError as exc:
            accounts_failed += 1
            logger.warning(
                "Bulk PSD2 AIS sync failed for company=%s connected_account=%s (%s)",
                company.id,
                acct_id,
                type(exc).__name__,
            )
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=ba_id,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="error",
                    error_code=_domain_error_code(exc),
                    error_detail=str(exc)[:500],
                )
            )
            continue
        except Exception as exc:
            accounts_failed += 1
            logger.exception(
                "Unexpected error during bulk PSD2 AIS sync for company=%s connected_account=%s",
                company.id,
                acct_id,
            )
            results.append(
                SyncAllAccountItem(
                    connected_account_id=acct_id,
                    company_bank_account_id=ba_id,
                    account_name=acct_name,
                    account_number=acct_number,
                    status="error",
                    error_code=_domain_error_code(exc),
                    error_detail="Uventet feil ved synkronisering av bankkontoen.",
                )
            )
            continue

        accounts_synced += 1
        total_lines_new += sync_res.lines_new
        total_lines_known += sync_res.lines_known
        total_auto_settled_invoices += sync_res.auto_settled_invoices_count
        total_auto_settled_supplier_invoices += sync_res.auto_settled_supplier_invoices_count
        if sync_res.lines_new > 0 and sync_res.statement_id is not None:
            synced_statement_ids.append(sync_res.statement_id)
        results.append(
            SyncAllAccountItem(
                connected_account_id=acct_id,
                company_bank_account_id=ba_id,
                account_name=acct_name,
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
        )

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
