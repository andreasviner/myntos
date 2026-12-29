"""Multi-client API key administration routes for /klienter/#api-nokler.

Strictly human browser sessions only (closed to every API and integration key,
docs/agents-and-api.md rules 3, 5, and 9): no key may enumerate multiple
companies, mint keys, or stop other keys. Every key created here remains
strictly pinned to one company and obeys the exact same scopes, approvals,
rotation, and expiry rules as ``POST /api/v1/companies/{company_id}/agent-keys``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Request, status
from pydantic import BaseModel, Field, field_validator

from myntos.api.deps import CurrentSession, CurrentUser, DbSession, OutgoingMail
from myntos.api.v1.auth.helpers import send_mail_quietly as _send_quietly
from myntos.auth import agent_keys
from myntos.core.config import get_settings
from myntos.core.security import is_portal_origin
from myntos.domain.identity.agent_key_mail import batch_keys_created_mail, key_created_mail
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.klienter import keys_service

router = APIRouter(tags=["klienter"])
_MAX_PG_INT32 = 2_147_483_647


def _klienter_keys_url() -> str:
    return get_settings().frontend_base_url.rstrip("/") + "/klienter/#api-nokler"


class ClientAgentKeyItemResponse(BaseModel):
    id: int
    company_id: int
    name: str
    scopes: list[str]
    approval_scopes: list[str]
    state: Literal["waiting", "active", "stopped", "expired"]
    is_oauth: bool
    person_name: str
    is_own: bool
    can_stop: bool
    created_at: datetime
    expires_at: datetime
    expiring_soon: bool
    last_used_at: datetime | None
    last_used_client: str | None
    revoked_at: datetime | None
    revoked_reason: str | None


class ClientApiKeysRowResponse(BaseModel):
    company_id: int
    name: str
    orgnr: str | None
    organisation_form: str | None
    role: str
    is_test: bool = False
    agent_access_enabled: bool
    can_manage_access: bool
    can_create_key: bool
    can_write_books: bool
    pending_approvals_count: int
    keys: list[ClientAgentKeyItemResponse]


class ClientApiKeysSummaryResponse(BaseModel):
    total_clients: int
    access_enabled_clients: int
    active_keys_count: int
    waiting_keys_count: int
    expiring_soon_keys_count: int
    pending_approvals_total: int


class ClientApiKeysOverviewResponse(BaseModel):
    is_bankid_account: bool
    summary: ClientApiKeysSummaryResponse
    clients: list[ClientApiKeysRowResponse]


def _key_item_response(item: keys_service.ClientAgentKeyItem) -> ClientAgentKeyItemResponse:
    return ClientAgentKeyItemResponse(
        id=item.id,
        company_id=item.company_id,
        name=item.name,
        scopes=item.scopes,
        approval_scopes=item.approval_scopes,
        state=item.state,
        is_oauth=item.is_oauth,
        person_name=item.person_name,
        is_own=item.is_own,
        can_stop=item.can_stop,
        created_at=item.created_at,
        expires_at=item.expires_at,
        expiring_soon=item.expiring_soon,
        last_used_at=item.last_used_at,
        last_used_client=item.last_used_client,
        revoked_at=item.revoked_at,
        revoked_reason=item.revoked_reason,
    )


@router.get("/klienter/api-nokler")
async def list_client_api_keys(
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
) -> ClientApiKeysOverviewResponse:
    """Portfolio API-key overview across every open books company for the signed-in person.

    Returns each client's ``agent_access_enabled`` status, role capabilities,
    pending ``/godkjenning/`` count, and visible AI-agent and OAuth 2.1 keys
    (own keys for ``member``/``viewer``, all company keys for ``admin``/``owner``),
    flagging active keys that are within 30 days of yearly expiry or 7 days of
    inactivity expiry.

    Strictly closed to API and integration keys (403 ``not_for_agent_keys``)
    and employee portals (403 ``permission_denied``). Every key shown remains
    strictly pinned to its single company.
    """
    if is_portal_origin(request):
        raise PermissionDeniedError(
            "samlet nøkkeladministrasjon må åpnes i Myntos, ikke fra ansatt- eller "
            "timelisteportalen."
        )
    overview = await keys_service.api_keys_overview_for_user(db, user=user, session=session)
    return ClientApiKeysOverviewResponse(
        is_bankid_account=overview.is_bankid_account,
        summary=ClientApiKeysSummaryResponse(
            total_clients=overview.summary.total_clients,
            access_enabled_clients=overview.summary.access_enabled_clients,
            active_keys_count=overview.summary.active_keys_count,
            waiting_keys_count=overview.summary.waiting_keys_count,
            expiring_soon_keys_count=overview.summary.expiring_soon_keys_count,
            pending_approvals_total=overview.summary.pending_approvals_total,
        ),
        clients=[
            ClientApiKeysRowResponse(
                company_id=row.company_id,
                name=row.name,
                orgnr=row.orgnr,
                organisation_form=row.organisation_form,
                role=row.role.value,
                is_test=row.is_test,
                agent_access_enabled=row.agent_access_enabled,
                can_manage_access=row.can_manage_access,
                can_create_key=row.can_create_key,
                can_write_books=row.can_write_books,
                pending_approvals_count=row.pending_approvals_count,
                keys=[_key_item_response(item) for item in row.keys],
            )
            for row in overview.clients
        ],
    )


class BatchCreateClientKeysRequest(BaseModel):
    company_ids: list[int] = Field(min_length=1, max_length=keys_service.MAX_BATCH_COMPANIES)
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=16)
    approval_scopes: list[str] = Field(default_factory=list, max_length=16)
    enable_agent_access: bool = False

    @field_validator("name")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("feltet inneholder ugyldige tegn")
        tidy = " ".join(value.split())
        if not tidy:
            raise ValueError("nøkkelen må ha et navn")
        return tidy


class BatchIssuedClientKeyResponse(BaseModel):
    company_id: int
    company_name: str
    orgnr: str | None
    key: ClientAgentKeyItemResponse
    connection_key: str


class BatchCreateClientKeysResponse(BaseModel):
    issued: list[BatchIssuedClientKeyResponse]
    enabled_access_company_ids: list[int]


@router.post(
    "/klienter/api-nokler/opprett",
    status_code=status.HTTP_201_CREATED,
)
async def batch_create_client_api_keys(
    payload: BatchCreateClientKeysRequest,
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> BatchCreateClientKeysResponse:
    """Create independent company-pinned connection keys across selected clients in one step.

    Validates membership, mandatory company 2FA, ``agent_key:create``, requested
    scopes against the caller's role in every selected company, and
    ``agent_access_enabled`` atomically before issuing any key. Set
    ``enable_agent_access=true`` after displaying the mandatory privacy consent
    to switch on API access on selected clients where the caller holds
    ``member:manage``.

    Returns one single-use ``myntos_ck_...`` connection key per company (shown
    once, valid for 24 hours, exchanged via ``POST /api/v1/agent/token``).
    Closed to all API keys (403 ``not_for_agent_keys``) and employee portals.
    """
    if is_portal_origin(request):
        raise PermissionDeniedError(
            "samlet nøkkeladministrasjon må åpnes i Myntos, ikke fra ansatt- eller "
            "timelisteportalen."
        )
    scopes = agent_keys.parse_scopes(payload.scopes)
    approval_scopes = agent_keys.parse_approval_scopes(payload.approval_scopes, scopes=scopes)
    result = await keys_service.batch_issue_client_keys(
        db,
        user=user,
        session=session,
        company_ids=payload.company_ids,
        name=payload.name,
        scopes=scopes,
        approval_scopes=approval_scopes,
        enable_agent_access=payload.enable_agent_access,
    )
    if post.configured and result.issued:
        from myntos.core.i18n import pick_language

        lang = pick_language(user_language=user.preferred_language)
        if len(result.issued) == 1:
            one = result.issued[0]
            mail = key_created_mail(
                to=user.email,
                full_name=user.full_name,
                key_name=one.key.name,
                company_name=one.company_name,
                url=_klienter_keys_url(),
                language=lang,
            )
        else:
            mail = batch_keys_created_mail(
                to=user.email,
                full_name=user.full_name,
                key_name=payload.name,
                company_names=[item.company_name for item in result.issued],
                url=_klienter_keys_url(),
                language=lang,
            )
        background.add_task(_send_quietly, post, mail)

    response = BatchCreateClientKeysResponse(
        issued=[
            BatchIssuedClientKeyResponse(
                company_id=item.company_id,
                company_name=item.company_name,
                orgnr=item.orgnr,
                key=_key_item_response(item.key),
                connection_key=item.connection_key,
            )
            for item in result.issued
        ],
        enabled_access_company_ids=result.enabled_access_company_ids,
    )
    # Commit before returning so immediate token exchanges never race with BackgroundTasks mail.
    await db.commit()
    return response


class ClientKeyRefRequest(BaseModel):
    company_id: int = Field(ge=1, le=_MAX_PG_INT32)
    key_id: int = Field(ge=1, le=_MAX_PG_INT32)


class BatchStopClientKeysRequest(BaseModel):
    keys: list[ClientKeyRefRequest] = Field(
        min_length=1, max_length=keys_service.MAX_BATCH_COMPANIES
    )


class BatchStopClientKeysResponse(BaseModel):
    stopped_count: int
    stopped_key_ids: list[int]


@router.post("/klienter/api-nokler/stopp")
async def batch_stop_client_api_keys(
    payload: BatchStopClientKeysRequest,
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
) -> BatchStopClientKeysResponse:
    """Stop one or more live agent/OAuth keys across selected clients immediately.

    Each ``(company_id, key_id)`` pair is checked against the caller's company
    membership, mandatory company 2FA, and either key ownership or
    ``member:manage`` before any key is revoked. Closed to all API keys
    (403 ``not_for_agent_keys``) and employee portals.
    """
    if is_portal_origin(request):
        raise PermissionDeniedError(
            "samlet nøkkeladministrasjon må åpnes i Myntos, ikke fra ansatt- eller "
            "timelisteportalen."
        )
    stopped_ids = await keys_service.batch_stop_client_keys(
        db,
        user=user,
        session=session,
        key_refs=[(item.company_id, item.key_id) for item in payload.keys],
    )
    await db.commit()
    return BatchStopClientKeysResponse(
        stopped_count=len(stopped_ids),
        stopped_key_ids=stopped_ids,
    )
