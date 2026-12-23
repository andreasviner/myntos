"""Developer sandbox company routes (browser human-only)."""

from __future__ import annotations

from fastapi import APIRouter, status

from myntos.api.deps import CurrentSession, CurrentUser, DbSession, Storage
from myntos.auth import oauth_mcp

from .schemas import CreateSandboxRequest, SandboxCompanyResponse

router = APIRouter()


def _sandbox_response(row: oauth_mcp.SandboxSummary) -> SandboxCompanyResponse:
    return SandboxCompanyResponse(
        company_id=row.company_id,
        name=row.name,
        orgnr=row.orgnr,
        template=row.template,
        agent_access_enabled=row.agent_access_enabled,
        created_at=row.created_at,
        last_reset_at=row.last_reset_at,
    )


@router.get(
    "/sandbox",
    tags=["oauth-mcp"],
    summary="List caller's developer sandbox companies",
)
async def sandbox_list(user: CurrentUser, db: DbSession) -> list[SandboxCompanyResponse]:
    """List isolated synthetic developer sandbox companies belonging to the caller.

    Browser sessions only; closed to API keys.
    """
    rows = await oauth_mcp.list_sandbox_companies(db, user)
    return [_sandbox_response(row) for row in rows]


@router.post(
    "/sandbox",
    status_code=status.HTTP_201_CREATED,
    tags=["oauth-mcp"],
    summary="Create a pre-seeded developer sandbox company",
)
async def sandbox_create(
    payload: CreateSandboxRequest,
    user: CurrentUser,
    db: DbSession,
) -> SandboxCompanyResponse:
    """Create a real, isolated synthetic Norwegian AS sandbox company for API/MCP testing.

    Pre-populates starter NS 4102 kontoplan, VAT codes, synthetic 999xxxxxx org.nr.,
    3 customers/suppliers, 2 products, 5 posted cash-flow vouchers, and 2 invoice
    drafts, with API/agent access enabled. Browser sessions only; closed to API keys.
    """
    created = await oauth_mcp.create_sandbox_company(
        db,
        user,
        name=payload.name,
        template=payload.template,
    )
    return _sandbox_response(created)


@router.post(
    "/sandbox/{company_id}/nullstill",
    tags=["oauth-mcp"],
    summary="Reset a developer sandbox company to clean demo data",
)
async def sandbox_reset(
    company_id: int,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    storage: Storage,
) -> SandboxCompanyResponse:
    """Wipe transactional data in a sandbox company and re-seed deterministic demo data.

    Only companies marked in ``sandbox_company`` can be reset; real bookkeeping
    companies always answer 404 ``sandbox_not_found``. Browser sessions only.
    """
    refreshed = await oauth_mcp.reset_sandbox_company(
        db, user, company_id=company_id, storage=storage, session=session
    )
    return _sandbox_response(refreshed)


@router.delete(
    "/sandbox/{company_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["oauth-mcp"],
    summary="Delete a developer sandbox company",
)
async def sandbox_delete(
    company_id: int,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    storage: Storage,
) -> None:
    """Permanently delete a synthetic developer sandbox company and its demo data.

    Only companies marked in ``sandbox_company`` owned by the caller can be
    deleted here; real companies always answer 404 ``sandbox_not_found``.
    Browser sessions only; closed to API keys.
    """
    await oauth_mcp.delete_sandbox_company(
        db, user, company_id=company_id, storage=storage, session=session
    )
