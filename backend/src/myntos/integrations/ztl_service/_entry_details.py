"""Stored and live ASPSP entry-detail helpers for connected PSD2 bank accounts.

Extracted from :mod:`myntos.integrations.ztl_service.consents` to keep consent
lifecycle management modular (Rule 11). Re-exported from ``consents`` and
``ztl_service`` so all caller and test import seams stay unchanged.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.models import (
    LEGACY_BANK_REFERENCE_LENGTH,
    MAX_BANK_REFERENCE_LENGTH,
    BankStatement,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankConnectedAccount
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.integrations import open_banking, ztl
from myntos.integrations.ztl import ZTL_CLIENT, PsuContext, ZtlClient
from myntos.storage.base import DocumentStorage

from ._common import ACTIVE_CONSENT_STATUSES, PostIoVerify, logger
from .gating import require_plan_access


def _validate_transaction_id(raw: str) -> str:
    """Validate incoming transaction ID against empty, oversized, and NUL/C0 control bytes."""
    tx_id = raw.strip()
    if not tx_id:
        raise InvalidOpenBankingRequestError("Transaksjons-ID mangler.")
    if len(tx_id) > 256 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in tx_id):
        raise InvalidOpenBankingRequestError("Ugyldig transaksjons-ID for bankoppslag.")
    return tx_id


async def _load_connected_account(
    db: AsyncSession, *, company: Company, connected_account_id: int
) -> BankConnectedAccount:
    row = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == connected_account_id,
            BankConnectedAccount.company_id == company.id,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke den tilkoblede bankkontoen for dette selskapet.")
    return row


async def _resolve_truncated_entry_reference(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    acct: BankConnectedAccount,
    tx_id: str,
) -> tuple[str, int | None]:
    """Recover an untruncated ZTL ``transactionId`` from the archived sync snapshot.

    Returns ``(resolved_tx_id, line_id_to_heal)`` without writing to the DB
    before external ZTL HTTP so callers can heal ``bank_reference`` afterwards.
    """
    if (
        storage is None
        or acct.company_bank_account_id is None
        or len(tx_id) != LEGACY_BANK_REFERENCE_LENGTH
    ):
        return tx_id, None

    lines = list(
        (
            await db.scalars(
                select(BankStatementLine)
                .where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.bank_account_id == acct.company_bank_account_id,
                    BankStatementLine.bank_reference == tx_id,
                )
                .options(selectinload(BankStatementLine.statement).selectinload(BankStatement.file))
            )
        ).all()
    )
    if len(lines) != 1:
        return tx_id, None

    line = lines[0]
    stmt_file = line.statement.file if line.statement is not None else None
    if stmt_file is None or stmt_file.camt_version != "ztl-v2":
        return tx_id, None

    line_id = line.id
    line_dedup_key = line.dedup_key
    stmt_file_id = stmt_file.id
    storage_key = stmt_file.storage_key
    await release_db_before_io(db)
    try:
        raw_bytes = await storage.load(storage_key)
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        logger.warning(
            "Could not load archived ZTL snapshot %s while resolving truncated transaction ID",
            stmt_file_id,
        )
        return tx_id, None

    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return tx_id, None

    candidates = sorted(
        {
            raw_id.strip()
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(raw_id := entry.get("transactionId"), str)
            and len(raw_id.strip()) > len(tx_id)
            and raw_id.strip().startswith(tx_id)
        }
    )
    if len(candidates) > 1:
        candidates = [c for c in candidates if f"ref:{c}"[:160] == line_dedup_key]
    if len(candidates) != 1:
        return tx_id, None

    return candidates[0], line_id


def _format_entry_details_payload(
    *,
    acct: BankConnectedAccount,
    raw: dict[str, Any],
    fallback_tx_id: str,
) -> dict[str, Any]:
    """Normalise nested ASPSP and flat ``myntos.psd2.statement.v1`` entry dicts."""
    posted_raw = raw.get("postedAmount")
    posted: dict[str, Any] = posted_raw if isinstance(posted_raw, dict) else {}
    remit_raw = raw.get("remittanceInformation")
    remit: dict[str, Any] = remit_raw if isinstance(remit_raw, dict) else {}
    amount_val = ztl._parse_decimal(posted["amount"] if "amount" in posted else raw.get("amount"))
    unstructured_raw = (
        remit.get("unstructured") if "unstructured" in remit else raw.get("unstructured")
    )
    if isinstance(unstructured_raw, list):
        unstructured = [str(item) for item in unstructured_raw if item is not None]
    elif isinstance(unstructured_raw, str) and unstructured_raw.strip():
        unstructured = [unstructured_raw.strip()]
    else:
        unstructured = []

    def _party(nested_key: str, flat_key: str) -> dict[str, Any] | None:
        nested = raw.get(nested_key)
        if isinstance(nested, dict):
            return nested
        name = raw.get(flat_key)
        return {"name": name.strip()} if isinstance(name, str) and name.strip() else None

    return {
        "connected_account_id": acct.id,
        "transaction_id": str(raw.get("transactionId") or fallback_tx_id),
        "status": str(raw.get("status") or "").strip() or None,
        "type": str(raw.get("type") or "").strip() or None,
        "amount": str(amount_val) if amount_val is not None else None,
        "currency": str(posted.get("currency") or raw.get("currency") or acct.currency or "NOK")
        .strip()
        .upper(),
        "booking_date": str(raw.get("bookingDateTime") or raw.get("bookingDate") or "").strip()
        or None,
        "value_date": str(raw.get("valueDateTime") or raw.get("valueDate") or "").strip() or None,
        "purpose_text": str(raw.get("purposeText") or "").strip() or None,
        "remittance_reference": str(remit.get("reference") or raw.get("reference") or "").strip()
        or None,
        "remittance_unstructured": unstructured,
        "creditor": _party("creditor", "creditorName"),
        "debtor": _party("debtor", "debtorName"),
        "end_to_end_id": str(raw.get("endToEndId") or "").strip() or None,
        "details": raw,
    }


async def get_stored_connected_account_entry_details(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    transaction_id: str,
    storage: DocumentStorage | None = None,
    post_io_verify: PostIoVerify | None = None,
) -> dict[str, Any]:
    """Read stored bank transaction details from DB / archived sync snapshot (strictly read-only).

    Never calls the live PSD2/ZTL API and never writes to the database.
    """
    await require_plan_access(db, company=company)
    tx_id = _validate_transaction_id(transaction_id)
    acct = await _load_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    if acct.company_bank_account_id is None:
        raise OpenBankingNotFoundError("Fant ikke banktransaksjonen i lagrede kontoutskrifter.")

    line = await db.scalar(
        select(BankStatementLine)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == acct.company_bank_account_id,
            or_(
                BankStatementLine.bank_reference == tx_id,
                BankStatementLine.dedup_key == f"ref:{tx_id}"[:160],
                BankStatementLine.end_to_end_id == tx_id,
            ),
        )
        .options(selectinload(BankStatementLine.statement).selectinload(BankStatement.file))
        .order_by(BankStatementLine.id.desc())
        .limit(1)
    )
    if line is None:
        raise OpenBankingNotFoundError("Fant ikke banktransaksjonen i lagrede kontoutskrifter.")

    stmt_file = line.statement.file if line.statement is not None else None
    if (
        storage is not None
        and stmt_file is not None
        and open_banking.is_psd2_statement_format(stmt_file.camt_version)
    ):
        storage_key = stmt_file.storage_key
        await release_db_before_io(db)
        try:
            raw_bytes = await storage.load(storage_key)
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            payload = None
        if post_io_verify is not None:
            await post_io_verify(False)
        entries = payload.get("entries") if isinstance(payload, dict) else None
        if isinstance(entries, list):
            exact = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and isinstance(raw_id := entry.get("transactionId"), str)
                    and raw_id.strip() == tx_id
                ),
                None,
            )
            if exact is None and len(tx_id) == LEGACY_BANK_REFERENCE_LENGTH:
                prefix_matches = [
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and isinstance(raw_id := entry.get("transactionId"), str)
                    and raw_id.strip().startswith(tx_id)
                ]
                if len(prefix_matches) > 1:
                    prefix_matches = [
                        entry
                        for entry in prefix_matches
                        if f"ref:{str(entry.get('transactionId', '')).strip()}"[:160]
                        == line.dedup_key
                    ]
                if len(prefix_matches) == 1:
                    exact = prefix_matches[0]
            if exact is not None:
                return _format_entry_details_payload(
                    acct=acct,
                    raw=exact,
                    fallback_tx_id=tx_id,
                )

    is_credit = line.direction is CashFlowDirection.INN
    counterparty_obj = {"name": line.counterparty_name} if line.counterparty_name else None
    stored_raw: dict[str, Any] = {
        "source": "stored",
        "bank_statement_line_id": line.id,
        "transactionId": line.bank_reference or tx_id,
        "status": "Booked",
        "type": "Credit" if is_credit else "Debit",
        "bookingDateTime": line.booking_date.isoformat(),
        "valueDateTime": line.value_date.isoformat() if line.value_date is not None else None,
        "postedAmount": {
            "amount": str(line.amount),
            "currency": (line.currency or acct.currency or "NOK").strip().upper(),
        },
    }
    return {
        "connected_account_id": acct.id,
        "transaction_id": line.bank_reference or tx_id,
        "status": "Booked",
        "type": "Credit" if is_credit else "Debit",
        "amount": str(line.amount),
        "currency": (line.currency or acct.currency or "NOK").strip().upper(),
        "booking_date": line.booking_date.isoformat(),
        "value_date": line.value_date.isoformat() if line.value_date is not None else None,
        "purpose_text": line.additional_info,
        "remittance_reference": line.kid,
        "remittance_unstructured": [line.remittance] if line.remittance else [],
        "creditor": counterparty_obj if not is_credit else None,
        "debtor": counterparty_obj if is_credit else None,
        "end_to_end_id": line.end_to_end_id,
        "details": stored_raw,
    }


async def fetch_connected_account_entry_details(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    transaction_id: str,
    psu: PsuContext | None = None,
    storage: DocumentStorage | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> dict[str, Any]:
    """Fetch extended ASPSP details for one bank transaction on a connected PSD2 account."""
    await require_plan_access(db, company=company)
    tx_id = _validate_transaction_id(transaction_id)
    acct = await _load_connected_account(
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
    ext_consent_id = consent.external_consent_id
    ext_account_id = acct.external_account_id
    resolved_tx_id, line_id_to_heal = await _resolve_truncated_entry_reference(
        db,
        storage,
        company=company,
        acct=acct,
        tx_id=tx_id,
    )
    if post_io_verify is not None and line_id_to_heal is not None:
        await post_io_verify(False)
    await release_db_before_io(db)
    raw = await client.get_account_entry_details(
        consent_id=ext_consent_id,
        account_id=ext_account_id,
        transaction_id=resolved_tx_id,
        psu=psu,
    )
    will_heal = line_id_to_heal is not None and resolved_tx_id != tx_id
    if post_io_verify is not None:
        await post_io_verify(will_heal)
    if will_heal:
        heal_line = await db.scalar(
            select(BankStatementLine)
            .where(
                BankStatementLine.id == line_id_to_heal,
                BankStatementLine.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if heal_line is not None and heal_line.bank_reference == tx_id:
            heal_line.bank_reference = _cut(resolved_tx_id, MAX_BANK_REFERENCE_LENGTH)
            await db.flush()
    return _format_entry_details_payload(
        acct=acct,
        raw=raw,
        fallback_tx_id=resolved_tx_id,
    )
