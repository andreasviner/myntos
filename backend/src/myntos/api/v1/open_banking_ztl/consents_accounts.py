"""PSD2 bank consent, AIS account discovery, balances, entry details, and sync routes."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_psd2_read,
    key_write,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import localize_text, translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.bank.errors import OpenBankingConsentRequiredError
from myntos.domain.identity.access import Permission, require_permission
from myntos.integrations import open_banking, ztl_service

from ._auth_guards import PgIdPath, make_post_io_verifier
from .helpers import (
    _schedule_queued_bank_webhooks,
    connected_account_response,
    consent_detail_response,
    extract_psu,
    optional_psu,
)
from .schemas import (
    ConnectedAccountEntryDetailsResponse,
    ConnectedAccountResponse,
    ConsentDetailResponse,
    RegisterConnectedBankAccountRequest,
    RegisterConnectedBankAccountResponse,
    SyncAccountTransactionsRequest,
    SyncAccountTransactionsResponse,
    SyncAllAccountItemResponse,
    SyncAllAccountsResponse,
    UpdateConsentAutoSyncRequest,
)

router = APIRouter(tags=["betalinger"])

# Per-account cooldown for live ZTL balance refreshes so repeated clicks or
# agent retries never exhaust the bank's PSD2 AIS quota (4/24h unattended).
_BALANCE_REFRESH_COOLDOWN = timedelta(seconds=60)
# Per-(company, connected_account, transaction) cooldown for live ASPSP entry detail
# refreshes so repeated clicks/agent retries never burn unattended PSD2 AIS quota.
_ENTRY_DETAILS_REFRESH_COOLDOWN = timedelta(seconds=60)
_ENTRY_DETAILS_CACHE_MAX = 2048
_ENTRY_DETAILS_CACHE: dict[
    tuple[int, int, str], tuple[datetime, ConnectedAccountEntryDetailsResponse]
] = {}


def reset_entry_details_cooldown() -> None:
    """Clear the in-memory PSD2 entry-details cooldown cache (for tests)."""
    _ENTRY_DETAILS_CACHE.clear()


def _entry_details_response(
    company_id: int, data: dict[str, Any]
) -> ConnectedAccountEntryDetailsResponse:
    return ConnectedAccountEntryDetailsResponse(
        company_id=company_id,
        connected_account_id=data["connected_account_id"],
        transaction_id=data["transaction_id"],
        status=data["status"],
        type=data["type"],
        amount=data["amount"],
        currency=data["currency"],
        booking_date=data["booking_date"],
        value_date=data["value_date"],
        purpose_text=data["purpose_text"],
        remittance_reference=data["remittance_reference"],
        remittance_unstructured=data["remittance_unstructured"],
        creditor=data["creditor"],
        debtor=data["debtor"],
        end_to_end_id=data["end_to_end_id"],
        details=data["details"],
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
    summary="Read stored PSD2 bank consent status and discovered accounts",
    openapi_extra=key_psd2_read("se status og kontoer for PSD2-banksamtykke"),
)
async def get_open_banking_consent(
    consent_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Return one PSD2 bank consent scoped to this company strictly from the database
    without polling ZTL live. Use ``POST .../samtykke/{consent_id}/oppdater`` to poll
    the bank for updated status and discover authorized accounts.

    Returns 404 ``open_banking_not_found`` for a consent belonging to another company.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    consent = await ztl_service.get_company_consent(
        db, company=context.company, consent_id=consent_id
    )
    health = open_banking.evaluate_consent_health(
        consent, has_connected_accounts=bool(consent.connected_accounts)
    )
    return consent_detail_response(consent, health, sca=None)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}/oppdater",
    summary="Refresh live PSD2 bank consent status from ZTL and discover authorized accounts",
    openapi_extra=key_write(
        "oppdatere status og kontoer for PSD2-banksamtykke",
        psd2=True,
    ),
)
async def refresh_open_banking_consent(
    consent_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Poll ZTL live for one PSD2 bank consent scoped to this company. As soon as ZTL
    reports ``VALID``, Myntos automatically calls ``GET /api/v2/accounts`` and persists
    the bank-assigned account IDs.

    Returns 404 ``open_banking_not_found`` for a consent belonging to another company.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    consent, health, sca = await ztl_service.refresh_consent_status(
        db,
        company=context.company,
        consent_id=consent_id,
        psu=optional_psu(request),
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
        ),
    )
    return consent_detail_response(consent, health, sca=sca)


@router.patch(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}/autosynk",
    summary="Toggle automatic unattended PSD2 bank transaction sync for a consent",
    openapi_extra=key_post(
        "endre automatisk banksynkronisering for PSD2-samtykke",
        psd2=True,
    ),
)
async def update_open_banking_consent_auto_sync(
    consent_id: PgIdPath,
    payload: UpdateConsentAutoSyncRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Enable or disable unattended background AIS transaction and balance synchronization
    (``auto_sync_enabled``) for one PSD2 bank consent on this company.

    Disabling auto-sync pauses background sweeps without revoking the BankID consent at the
    bank, so manual sync and payment initiation continue to work. When enabled, unattended
    background sweeps run on Oslo wall-clock slots (default twice daily at ``00:15`` and
    ``12:15`` ``Europe/Oslo``, staying comfortably within PSD2 RTS Art. 36(5)'s limit of at
    most 4 unattended AIS accesses per 24 hours per account) and may archive bank statement
    snapshots and auto-post exact-KID settlement vouchers. Returns 404
    ``open_banking_not_found`` for a consent belonging to another company. Needs
    ``organization:manage`` (and ``post`` scope with PSD2 approval for agent keys).
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    consent, health = await ztl_service.set_consent_auto_sync(
        db,
        company=context.company,
        consent_id=consent_id,
        auto_sync_enabled=payload.auto_sync_enabled,
    )
    return consent_detail_response(consent, health)


@router.delete(
    "/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}",
    summary="Revoke a PSD2 bank consent at the bank (human-only)",
)
async def revoke_open_banking_consent(
    consent_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConsentDetailResponse:
    """Revoke a PSD2 bank consent at ZTL and mark it ``tilbakekalt`` in Myntos.

    **Strictly human-only (no agent/integration keys):** disconnecting live bank access is an
    organization security action. Refusals: 404 ``open_banking_not_found``.
    Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    consent, health = await ztl_service.revoke_company_consent(
        db,
        company=context.company,
        consent_id=consent_id,
        psu=extract_psu(request),
        post_io_verify=make_post_io_verifier(
            db,
            request,
            context,
            permission=Permission.ORGANIZATION_MANAGE,
            human_only=True,
            require_non_test=False,
        ),
    )
    return consent_detail_response(consent, health)


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer",
    summary="List authorized PSD2 bank accounts for this company",
    openapi_extra=key_psd2_read("se tilkoblede bankkontoer og saldoer (PSD2)"),
)
async def list_open_banking_accounts(
    context: CurrentCompany,
    db: DbSession,
) -> list[ConnectedAccountResponse]:
    """List every bank-assigned AIS account stored under this company's PSD2 consents
    strictly from the database. Use ``POST .../kontoer/oppdater`` to refresh accounts live
    from ZTL across active consents.

    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await ztl_service.list_connected_accounts(db, company=context.company)
    return [connected_account_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/oppdater",
    summary="Refresh authorized PSD2 bank accounts live from ZTL across active consents",
    openapi_extra=key_write(
        "oppdatere tilkoblede PSD2-bankkontoer fra banken",
        psd2=True,
    ),
)
async def refresh_open_banking_accounts(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> list[ConnectedAccountResponse]:
    """Query ZTL live across every active PSD2 consent for this company to discover new
    or updated bank-assigned AIS accounts, then return the persisted list.

    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    verify = make_post_io_verifier(
        db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
    )
    consents = await open_banking.list_company_consents(db, company=context.company)
    psu = optional_psu(request)
    for consent, _ in consents:
        if (
            consent.provider == "ztl"
            and consent.status in ztl_service.ACTIVE_CONSENT_STATUSES
            and consent.external_consent_id
        ):
            await ztl_service.refresh_consent_accounts(
                db, company=context.company, consent=consent, psu=psu, post_io_verify=verify
            )
            await db.commit()
    rows = await ztl_service.list_connected_accounts(db, company=context.company)
    return [connected_account_response(r) for r in rows]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/saldo",
    summary="Read stored booked and available balance for a connected PSD2 bank account",
    openapi_extra=key_psd2_read("hente sanntidssaldo fra banken (PSD2)"),
)
async def get_open_banking_account_balance(
    connected_account_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> ConnectedAccountResponse:
    """Return the latest stored ``booked_balance``, ``available_balance``, and
    ``balance_fetched_at`` snapshot for one connected PSD2 bank account without calling
    the bank live. Use ``POST .../saldo/oppdater`` to fetch a fresh balance from ZTL.

    Refusals: 404 ``open_banking_not_found``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await ztl_service.get_connected_account(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
    )
    return connected_account_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/saldo/oppdater",
    summary="Fetch real-time booked and available bank account balance live from ZTL",
    openapi_extra=key_write(
        "hente fersk saldo fra banken (PSD2)",
        psd2=True,
    ),
)
async def refresh_open_banking_account_balance(
    connected_account_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ConnectedAccountResponse:
    """Query the bank live via ZTL for the account's current ``booked_balance`` and
    ``available_balance`` (kept distinct per PSD2 rules) and store the latest snapshot.

    Protected by a 60-second per-account cooldown via ``balance_fetched_at``: repeat calls
    within 60 seconds return the fresh stored snapshot without burning PSD2 AIS quota.
    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_consent_required``;
    502 ``open_banking_remote``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await ztl_service.require_plan_access(db, company=context.company)
    existing = await ztl_service.get_connected_account(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
    )
    consent = existing.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status not in ztl_service.ACTIVE_CONSENT_STATUSES
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    if (
        existing.balance_fetched_at is not None
        and (utc_now() - as_utc(existing.balance_fetched_at)) < _BALANCE_REFRESH_COOLDOWN
    ):
        return connected_account_response(existing)
    row = await ztl_service.fetch_connected_account_balance(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        psu=optional_psu(request),
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
        ),
    )
    return connected_account_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/registrer-bankkonto",
    summary="Register a discovered PSD2 bank account on the company in one click (human-only)",
)
async def register_connected_bank_account(
    connected_account_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    payload: RegisterConnectedBankAccountRequest | None = None,
) -> RegisterConnectedBankAccountResponse:
    """Create (or idempotently link an existing) ``CompanyBankAccount`` from a discovered PSD2
    bank account, automatically suggesting an active balance-sheet GL account (``1920``,
    ``1921``, ``1925`` for foreign currency, or ``2390`` for overdraft/credit accounts) when
    ``ledger_account_number`` is omitted.

    **Strictly human-only (no agent/integration keys):** adding or changing the company's
    registered bank accounts is reserved for humans (agents-and-api rule 5) because bank
    account numbers are printed on invoices and control where customer payments go.
    Refusals: 404 ``open_banking_not_found`` or ``account_not_found``; 422
    ``invalid_open_banking_request`` or ``invalid_bank_statement``. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or RegisterConnectedBankAccountRequest()
    (
        acct,
        bank_account,
        created,
    ) = await ztl_service.register_connected_account_as_company_bank_account(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        label=body.label,
        ledger_account_number=body.ledger_account_number,
        is_primary=body.is_primary,
    )
    return RegisterConnectedBankAccountResponse(
        company_id=context.company.id,
        created=created,
        connected_account=connected_account_response(acct),
        bank_account_id=bank_account.id,
        account_number=bank_account.account,
        label=bank_account.label,
        ledger_account_number=bank_account.ledger_account_number,
        currency=bank_account.currency,
        is_primary=bank_account.is_primary,
        iban=bank_account.iban,
        bic=bank_account.bic,
    )


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/transaksjoner/{transaction_id}/detaljer",
    summary="Read stored details for one bank transaction on a connected account",
    openapi_extra=key_psd2_read("se detaljer om en banktransaksjon (PSD2)"),
)
async def get_open_banking_entry_details(
    connected_account_id: PgIdPath,
    transaction_id: str,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> ConnectedAccountEntryDetailsResponse:
    """Return stored details for one bank transaction from Myntos's database and
    archived PSD2 statement snapshot without calling ZTL live or writing to the database.

    Use ``POST .../transaksjoner/{transaction_id}/detaljer/oppdater`` to query the bank
    live for extended ASPSP entry details.

    Refusals: 404 ``open_banking_not_found``; 422 ``invalid_open_banking_request``.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    data = await ztl_service.get_stored_connected_account_entry_details(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        transaction_id=transaction_id,
        storage=storage,
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_READ, require_psd2_access=True
        ),
    )
    return _entry_details_response(context.company.id, data)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/transaksjoner/{transaction_id}/detaljer/oppdater",
    summary="Refresh extended live ASPSP details for one bank transaction from the bank",
    openapi_extra=key_write(
        "hente utvidede detaljer om en banktransaksjon fra banken (PSD2)",
        psd2=True,
    ),
)
async def refresh_open_banking_entry_details(
    connected_account_id: PgIdPath,
    transaction_id: str,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> ConnectedAccountEntryDetailsResponse:
    """Query ZTL ``GET /api/v2/accounts/{accountId}/entries/{transactionId}/details`` live.

    Applies a 60-second per-``(company, connected_account, transaction_id)`` cooldown so
    repeated clicks or agent retries never exhaust the bank's unattended PSD2 AIS quota
    (4 requests / 24h per account).

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_consent_required``;
    422 ``invalid_open_banking_request``; 502 ``open_banking_remote``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await ztl_service.require_plan_access(db, company=context.company)
    existing = await ztl_service.get_connected_account(
        db, company=context.company, connected_account_id=connected_account_id
    )
    consent = existing.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status not in ztl_service.ACTIVE_CONSENT_STATUSES
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    cache_key = (context.company.id, connected_account_id, transaction_id.strip())
    now = utc_now()
    cached = _ENTRY_DETAILS_CACHE.get(cache_key)
    if cached is not None and (now - cached[0]) < _ENTRY_DETAILS_REFRESH_COOLDOWN:
        return cached[1]
    data = await ztl_service.fetch_connected_account_entry_details(
        db,
        company=context.company,
        connected_account_id=connected_account_id,
        transaction_id=transaction_id,
        psu=optional_psu(request),
        storage=storage,
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
        ),
    )
    response = _entry_details_response(context.company.id, data)
    if len(_ENTRY_DETAILS_CACHE) >= _ENTRY_DETAILS_CACHE_MAX:
        cutoff = now - _ENTRY_DETAILS_REFRESH_COOLDOWN
        stale = [k for k, (ts, _) in _ENTRY_DETAILS_CACHE.items() if ts < cutoff]
        for k in stale:
            _ENTRY_DETAILS_CACHE.pop(k, None)
        if len(_ENTRY_DETAILS_CACHE) >= _ENTRY_DETAILS_CACHE_MAX:
            _ENTRY_DETAILS_CACHE.pop(next(iter(_ENTRY_DETAILS_CACHE)), None)
    _ENTRY_DETAILS_CACHE[cache_key] = (utc_now(), response)
    return response


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
    summary="Sync booked bank transactions from ZTL directly into Myntos bank reconciliation",
    openapi_extra=key_post(
        "synkronisere banktransaksjoner fra Open Banking (PSD2)",
        psd2=True,
    ),
)
async def sync_open_banking_account_transactions(
    connected_account_id: PgIdPath,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: SyncAccountTransactionsRequest | None = None,
) -> SyncAccountTransactionsResponse:
    """Pull booked transactions over ``[from_date, to_date]`` from ZTL and import them straight
    into Myntos's ``bank_statement_line`` table using the exact same deduplication keys as
    manual ``camt.053`` uploads (never duplicating existing lines). Archives the raw synced
    JSON snapshot in document storage as primary documentation (bokføringsloven § 13).

    Automatically settles unmatched NOK bank lines that unambiguously match a single open NOK
    customer invoice (``1500``) or supplier invoice (``2400``) on both KID and exact remaining
    amount (with zero competing unmatched bank vouchers, no prior reversal on that invoice, and
    an open period/financial year), reporting ``auto_settled_invoices_count`` and
    ``auto_settled_supplier_invoices_count``.

    Respects the bank's ``aisMaxDateRangeMonths`` (and extended historical window immediately
    after a fresh BankID consent). Requires the bank account to be registered on the company
    under ``/organisasjon/#selskap`` (422 ``unknown_statement_account`` otherwise).
    Refusals: 403 ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_consent_required``; 422 ``unknown_statement_account``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncAccountTransactionsRequest()
    res = await ztl_service.sync_connected_account_transactions(
        db,
        storage,
        company=context.company,
        connected_account_id=connected_account_id,
        from_date=body.from_date,
        to_date=body.to_date,
        psu=optional_psu(request),
        user_id=user.id,
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
        ),
    )
    response = SyncAccountTransactionsResponse(
        company_id=context.company.id,
        connected_account=connected_account_response(res.connected_account),
        statement_id=res.statement_id,
        from_date=res.from_date,
        to_date=res.to_date,
        lines_new=res.lines_new,
        lines_known=res.lines_known,
        skipped_unbooked=res.skipped_unbooked,
        booked_balance=res.booked_balance,
        available_balance=res.available_balance,
        balance_currency=res.balance_currency,
        ais_max_date_range_months=res.ais_max_date_range_months,
        ais_max_date_range_note=(
            localize_text(res.ais_max_date_range_note) if res.ais_max_date_range_note else None
        ),
        auto_settled_invoices_count=res.auto_settled_invoices_count,
        auto_settled_supplier_invoices_count=res.auto_settled_supplier_invoices_count,
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    return response


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/synkroniser-alle",
    summary="Sync booked PSD2 transactions for all active linked bank accounts on this company",
    openapi_extra=key_post(
        "synkronisere alle tilkoblede bankkontoer fra Open Banking (PSD2)",
        psd2=True,
    ),
)
async def sync_all_open_banking_accounts(
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: SyncAccountTransactionsRequest | None = None,
) -> SyncAllAccountsResponse:
    """Sync booked PSD2 transactions and real-time balances for every active connected bank
    account on this company that is linked to a registered ``CompanyBankAccount``.

    Each account is synced inside an isolated savepoint so an unlinked account or temporary
    bank error on one account never aborts syncing of the remaining accounts. Unambiguous NOK
    exact-KID and exact-amount bank lines automatically settle open customer invoices (``1500``)
    and supplier invoices (``2400``). Returns per-account results plus totals
    (``accounts_synced``, ``accounts_skipped``, ``accounts_failed``, ``total_lines_new``,
    ``total_lines_known``, ``kid_invoice_matches_count``, ``auto_settled_invoices_count``,
    and ``auto_settled_supplier_invoices_count``).

    Refusals: 403 ``open_banking_plan_required``; 422 ``invalid_open_banking_request``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or SyncAccountTransactionsRequest()
    res = await ztl_service.sync_all_company_accounts(
        db,
        storage,
        company=context.company,
        from_date=body.from_date,
        to_date=body.to_date,
        only_if_stale_minutes=body.only_if_stale_minutes,
        psu=optional_psu(request),
        user_id=user.id,
        post_io_verify=make_post_io_verifier(
            db, request, context, permission=Permission.LEDGER_WRITE, require_psd2_access=True
        ),
    )
    lang = current_language()
    response = SyncAllAccountsResponse(
        company_id=context.company.id,
        accounts_synced=res.accounts_synced,
        accounts_skipped=res.accounts_skipped,
        accounts_failed=res.accounts_failed,
        total_lines_new=res.total_lines_new,
        total_lines_known=res.total_lines_known,
        kid_invoice_matches_count=res.kid_invoice_matches_count,
        auto_settled_invoices_count=res.auto_settled_invoices_count,
        auto_settled_supplier_invoices_count=res.auto_settled_supplier_invoices_count,
        results=[
            SyncAllAccountItemResponse(
                connected_account_id=item.connected_account_id,
                company_bank_account_id=item.company_bank_account_id,
                account_name=item.account_name,
                account_number=item.account_number,
                status=item.status,
                statement_id=item.statement_id,
                from_date=item.from_date,
                to_date=item.to_date,
                lines_new=item.lines_new,
                lines_known=item.lines_known,
                skipped_unbooked=item.skipped_unbooked,
                booked_balance=item.booked_balance,
                available_balance=item.available_balance,
                balance_currency=item.balance_currency,
                auto_settled_invoices_count=item.auto_settled_invoices_count,
                auto_settled_supplier_invoices_count=item.auto_settled_supplier_invoices_count,
                error_code=item.error_code,
                error_detail=(
                    translate_error_detail(
                        item.error_code or "open_banking_error",
                        item.error_detail,
                        language=lang,
                    )
                    if item.error_detail
                    else None
                ),
            )
            for item in res.results
        ],
    )
    await _schedule_queued_bank_webhooks(db, request, background)
    return response
