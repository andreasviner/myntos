"""Dynamic Open Banking / PSD2 route detection for agent-key admission."""

from __future__ import annotations

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.integrations.open_banking import psd2_statement_formats

_TRUTHY_QUERY_VALUES = frozenset({"1", "true", "yes", "on", "t", "y"})
_PG_INT32_MAX = 2_147_483_647


def _is_pg_int32(value: int) -> bool:
    """Return True when ``value`` is within PostgreSQL positive ``INT4`` primary-key bounds."""
    return 1 <= value <= _PG_INT32_MAX


async def company_has_psd2_statements(db: AsyncSession, company_id: int) -> bool:
    """Whether this company has bank statements synced via Open Banking / PSD2."""
    formats = psd2_statement_formats()
    if not formats or not _is_pg_int32(company_id):
        return False
    found = await db.scalar(
        select(BankStatementFile.id)
        .where(
            BankStatementFile.company_id == company_id,
            BankStatementFile.camt_version.in_(formats),
        )
        .limit(1)
    )
    return found is not None


def parse_int_path_param(raw_value: object) -> int | None:
    """Parse a FastAPI integer path parameter identically to Pydantic/Starlette coercion.

    FastAPI coerces ``+5`` or whitespace-padded integers via ``int(...)``; checking
    ``.isdigit()`` alone would silently miss non-canonical integer path forms and
    fail open on dynamic PSD2 gating.
    """
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, str):
        try:
            return int(raw_value.strip())
        except ValueError:
            return None
    return None


async def statement_is_psd2(db: AsyncSession, company_id: int, raw_statement_id: object) -> bool:
    """Whether ``raw_statement_id`` belongs to this company and came from PSD2 sync."""
    stmt_id = parse_int_path_param(raw_statement_id)
    formats = psd2_statement_formats()
    if stmt_id is None or not _is_pg_int32(stmt_id) or not _is_pg_int32(company_id) or not formats:
        return False
    found = await db.scalar(
        select(BankStatement.id)
        .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
        .where(
            BankStatement.id == stmt_id,
            BankStatement.company_id == company_id,
            BankStatementFile.camt_version.in_(formats),
        )
        .limit(1)
    )
    return found is not None


async def line_is_psd2(db: AsyncSession, company_id: int, raw_line_id: object) -> bool:
    """Whether ``raw_line_id`` belongs to a PSD2-synced statement in this company."""
    line_id = parse_int_path_param(raw_line_id)
    formats = psd2_statement_formats()
    if line_id is None or not _is_pg_int32(line_id) or not _is_pg_int32(company_id) or not formats:
        return False
    found = await db.scalar(
        select(BankStatementLine.id)
        .join(BankStatement, BankStatement.id == BankStatementLine.statement_id)
        .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
        .where(
            BankStatementLine.id == line_id,
            BankStatementLine.company_id == company_id,
            BankStatementFile.camt_version.in_(formats),
        )
        .limit(1)
    )
    return found is not None


async def dynamic_psd2_label(request: Request, db: AsyncSession, company_id: int) -> str | None:
    """Approval label when a general bank/liquidity route would expose or mutate PSD2 bank data."""
    route = request.scope.get("route")
    raw_path = getattr(route, "path", None)
    if not isinstance(raw_path, str):
        return None
    normalized = raw_path.removeprefix("/api/v1")
    if normalized.startswith("/companies/{company_id}/bank/linjer/{line_id}"):
        if await line_is_psd2(db, company_id, request.path_params.get("line_id")):
            return "behandle banktransaksjon synkronisert fra Open Banking (PSD2)"
        return None
    if normalized in (
        "/companies/{company_id}/bank/overforinger",
        "/companies/{company_id}/bank/overforinger/masse",
        "/companies/{company_id}/bank/smartforslag/bokfor",
        "/companies/{company_id}/bank/regler/bokfor-forslag",
        "/companies/{company_id}/betalinger/splitt-bilag",
        "/companies/{company_id}/bank/ki-forslag",
        "/companies/{company_id}/bank/kontoutskrifter/forhandsvis-csv",
        "/companies/{company_id}/bank/pdf/forhandsvis",
    ):
        if await company_has_psd2_statements(db, company_id):
            return "bokføre banktransaksjoner synkronisert fra Open Banking (PSD2)"
        return None
    if request.method.upper() == "POST" and normalized in (
        "/companies/{company_id}/bank/kontoutskrifter",
        "/companies/{company_id}/bank/kontoutskrifter/csv",
        "/companies/{company_id}/bank/pdf",
    ):
        if await company_has_psd2_statements(db, company_id):
            return "importere kontoutskrift når selskapet har Open Banking (PSD2)"
        return None
    if request.method.upper() != "GET":
        return None
    if normalized == "/companies/{company_id}/bank/kontoutskrifter":
        if await company_has_psd2_statements(db, company_id):
            return "se kontoutskrifter synkronisert fra Open Banking (PSD2)"
        return None
    if normalized == "/companies/{company_id}/bank/linjer":
        if await company_has_psd2_statements(db, company_id):
            return "se banktransaksjoner synkronisert fra Open Banking (PSD2)"
        return None
    if normalized == "/companies/{company_id}/bank/regler/forslag":
        if await company_has_psd2_statements(db, company_id):
            return "se forslag basert på banktransaksjoner fra Open Banking (PSD2)"
        return None
    if normalized == "/companies/{company_id}/bank/kontoutskrifter/{statement_id}/fil":
        if await statement_is_psd2(db, company_id, request.path_params.get("statement_id")):
            return "laste ned kontoutskrift fra Open Banking (PSD2)"
        return None
    if normalized in (
        "/companies/{company_id}/likviditet",
        "/companies/{company_id}/likviditet/csv",
    ):
        raw_live = (request.query_params.get("bruk_banksaldo") or "").strip().lower()
        if raw_live in _TRUTHY_QUERY_VALUES:
            return "se likviditetsprognose med sanntidssaldo fra banken (PSD2)"
    return None
