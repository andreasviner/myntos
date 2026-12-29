"""Multi-client API key administration for accountants and multi-company owners.

Every key in Myntos remains strictly pinned to **one** company and one person
(docs/agents-and-api.md rules 3 and 9, docs/company-isolation.md). This service
never creates a cross-company token. Instead, it gives a signed-in human one
batched overview and lifecycle workflow across the open companies where they
already hold an active ``CompanyMembership`` with ``ledger:read``:

- Inspect ``agent_access_enabled``, active/waiting/expiring/stopped keys (both
  OAuth 2.1 and manual connection keys), and pending ``/godkjenning/`` counts
  in a constant number of SQL queries.
- Mint independent, company-pinned ``myntos_ck_...`` connection keys across
  selected clients in one atomic transaction (optionally enabling
  ``agent_access_enabled`` where the caller holds ``member:manage`` and
  explicitly confirmed consent).
- Revoke one or many live keys across selected clients in one request while
  enforcing per-company membership, ``member:manage`` / ownership, and
  mandatory company 2FA policies (SEC-02).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth import agent_keys
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AgentAccessDisabledError,
    AgentKeyNotFoundError,
    BankidAccountError,
    InvalidAgentScopeError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyKind,
    AgentKeyScope,
    AgentKeyStop,
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.identity.service import is_bankid_account
from myntos.domain.klienter.service import _filter_2fa_compliant_pairs
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company

MAX_BATCH_COMPANIES = 100
_MAX_PG_INT32 = 2_147_483_647
YEAR_EXPIRY_WARNING_DAYS = 30
IDLE_EXPIRY_WARNING_DAYS = 7


@dataclass(frozen=True)
class ClientAgentKeyItem:
    """One agent or OAuth key belonging to a single client company."""

    id: int
    company_id: int
    name: str
    scopes: list[str]
    approval_scopes: list[str]
    state: agent_keys.KeyState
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


@dataclass(frozen=True)
class ClientApiKeysRow:
    """API-key posture and visible keys for one client company."""

    company_id: int
    name: str
    orgnr: str | None
    organisation_form: str | None
    role: OrganizationRole
    is_test: bool
    agent_access_enabled: bool
    can_manage_access: bool
    can_create_key: bool
    can_write_books: bool
    pending_approvals_count: int
    keys: list[ClientAgentKeyItem]


@dataclass(frozen=True)
class ClientApiKeysSummary:
    """Compact portfolio totals across every returned client company."""

    total_clients: int
    access_enabled_clients: int
    active_keys_count: int
    waiting_keys_count: int
    expiring_soon_keys_count: int
    pending_approvals_total: int


@dataclass(frozen=True)
class ClientApiKeysOverview:
    """Full cross-client API-key overview for the signed-in human user."""

    is_bankid_account: bool
    summary: ClientApiKeysSummary
    clients: list[ClientApiKeysRow]


@dataclass(frozen=True)
class BatchIssuedClientKey:
    """One newly minted company-pinned connection key in a batch creation result."""

    company_id: int
    company_name: str
    orgnr: str | None
    key: ClientAgentKeyItem
    connection_key: str


@dataclass(frozen=True)
class BatchIssueResult:
    """Atomic result of minting independent connection keys across N clients."""

    issued: list[BatchIssuedClientKey]
    enabled_access_company_ids: list[int]


def is_key_expiring_soon(key: AgentKey, *, state: agent_keys.KeyState, now: datetime) -> bool:
    """Flag active keys approaching either their 1-year cap or idle timeout."""
    if state != "active":
        return False
    if agent_keys.year_end(key) - now <= timedelta(days=YEAR_EXPIRY_WARNING_DAYS):
        return True
    idle_days = get_settings().agent_refresh_idle_days
    last_activity = as_utc(key.last_used_at or key.exchanged_at or key.created_at)
    idle_deadline = last_activity + timedelta(days=idle_days)
    return idle_deadline - now <= timedelta(days=IDLE_EXPIRY_WARNING_DAYS)


def _to_key_item(
    key: AgentKey,
    *,
    viewer_user_id: int,
    can_manage_company: bool,
    now: datetime,
) -> ClientAgentKeyItem:
    state = agent_keys.key_state(key, now=now)
    is_own = key.user_id == viewer_user_id
    return ClientAgentKeyItem(
        id=key.id,
        company_id=key.company_id,
        name=key.name,
        scopes=sorted(scope.value for scope in key.scope_set),
        approval_scopes=sorted(scope.value for scope in key.approval_scope_set),
        state=state,
        is_oauth=key.oauth_client_id is not None,
        person_name=key.user.full_name,
        is_own=is_own,
        can_stop=(is_own or can_manage_company) and state in {"waiting", "active"},
        created_at=as_utc(key.created_at),
        expires_at=agent_keys.year_end(key),
        expiring_soon=is_key_expiring_soon(key, state=state, now=now),
        last_used_at=None if key.last_used_at is None else as_utc(key.last_used_at),
        last_used_client=agent_keys.client_name(key.last_used_client),
        revoked_at=None if key.revoked_at is None else as_utc(key.revoked_at),
        revoked_reason=None if key.revoked_reason is None else key.revoked_reason.value,
    )


async def _pending_approvals_by_company(
    db: AsyncSession,
    *,
    company_ids: Sequence[int],
    manageable_ids: set[int],
    user_id: int,
    now: datetime,
) -> dict[int, int]:
    """Count live pending approvals visible to ``user_id`` per company."""
    if not company_ids:
        return {}
    rows = (
        await db.execute(
            select(
                AgentApproval.company_id,
                AgentKey.user_id,
                func.count(AgentApproval.id),
            )
            .join(AgentKey, AgentKey.id == AgentApproval.key_id)
            .where(
                AgentApproval.company_id.in_(list(company_ids)),
                AgentApproval.status == AgentApprovalStatus.PENDING,
                AgentApproval.expires_at > now,
                AgentKey.revoked_at.is_(None),
                AgentKey.kind == AgentKeyKind.AGENT,
                or_(AgentKey.expires_at.is_(None), AgentKey.expires_at > now),
            )
            .group_by(AgentApproval.company_id, AgentKey.user_id)
        )
    ).all()
    counts: dict[int, int] = {}
    for cid, key_owner_id, count in rows:
        company_id = int(cid)
        if int(key_owner_id) == user_id or company_id in manageable_ids:
            counts[company_id] = counts.get(company_id, 0) + int(count)
    return counts


async def api_keys_overview_for_user(
    db: AsyncSession,
    *,
    user: User,
    session: UserSession | None = None,
) -> ClientApiKeysOverview:
    """List API-key status and visible keys across all books companies for ``user``."""
    now = utc_now()
    bankid = await is_bankid_account(db, user.id)
    all_pairs: list[tuple[Company, CompanyMembership]] = await ledger_service.list_companies(
        db, user_id=user.id
    )
    # Strictly exclude zero-books ``ansatt`` memberships and companies whose
    # mandatory 2FA policy the caller's session does not yet satisfy.
    pairs = [
        (company, membership)
        for company, membership in all_pairs
        if has_permission(membership.role, Permission.LEDGER_READ)
    ]
    if pairs:
        pairs = await _filter_2fa_compliant_pairs(db, user_id=user.id, pairs=pairs, session=session)
    if not pairs:
        return ClientApiKeysOverview(
            is_bankid_account=bankid,
            summary=ClientApiKeysSummary(
                total_clients=0,
                access_enabled_clients=0,
                active_keys_count=0,
                waiting_keys_count=0,
                expiring_soon_keys_count=0,
                pending_approvals_total=0,
            ),
            clients=[],
        )

    pairs.sort(key=lambda item: item[0].name.casefold())
    company_ids = [company.id for company, _ in pairs]
    manageable_ids = {
        company.id
        for company, membership in pairs
        if has_permission(membership.role, Permission.MEMBER_MANAGE)
    }

    raw_keys = list(
        (
            await db.scalars(
                select(AgentKey)
                .where(
                    AgentKey.company_id.in_(company_ids),
                    AgentKey.kind == AgentKeyKind.AGENT,
                )
                .options(selectinload(AgentKey.user))
                .order_by(AgentKey.created_at.desc(), AgentKey.id.desc())
            )
        ).all()
    )
    keys_by_company: dict[int, list[ClientAgentKeyItem]] = {cid: [] for cid in company_ids}
    for key in raw_keys:
        can_manage = key.company_id in manageable_ids
        if not can_manage and key.user_id != user.id:
            continue
        keys_by_company[key.company_id].append(
            _to_key_item(key, viewer_user_id=user.id, can_manage_company=can_manage, now=now)
        )

    pending_by_company = await _pending_approvals_by_company(
        db,
        company_ids=company_ids,
        manageable_ids=manageable_ids,
        user_id=user.id,
        now=now,
    )

    rows: list[ClientApiKeysRow] = []
    active_total = 0
    waiting_total = 0
    expiring_total = 0
    enabled_total = 0
    pending_total = 0

    for company, membership in pairs:
        items = keys_by_company.get(company.id, [])
        if company.agent_access_enabled:
            enabled_total += 1
        for item in items:
            if item.state == "active":
                active_total += 1
            elif item.state == "waiting":
                waiting_total += 1
            if item.expiring_soon:
                expiring_total += 1
        pending_count = pending_by_company.get(company.id, 0)
        pending_total += pending_count
        rows.append(
            ClientApiKeysRow(
                company_id=company.id,
                name=company.name,
                orgnr=company.orgnr,
                organisation_form=company.organisation_form,
                role=membership.role,
                is_test=bool(getattr(company, "is_test", False)),
                agent_access_enabled=bool(company.agent_access_enabled),
                can_manage_access=company.id in manageable_ids,
                can_create_key=has_permission(membership.role, Permission.AGENT_KEY_CREATE),
                can_write_books=has_permission(membership.role, Permission.LEDGER_WRITE),
                pending_approvals_count=pending_count,
                keys=items,
            )
        )

    return ClientApiKeysOverview(
        is_bankid_account=bankid,
        summary=ClientApiKeysSummary(
            total_clients=len(rows),
            access_enabled_clients=enabled_total,
            active_keys_count=active_total,
            waiting_keys_count=waiting_total,
            expiring_soon_keys_count=expiring_total,
            pending_approvals_total=pending_total,
        ),
        clients=rows,
    )


async def batch_issue_client_keys(
    db: AsyncSession,
    *,
    user: User,
    session: UserSession,
    company_ids: Sequence[int],
    name: str,
    scopes: frozenset[AgentKeyScope],
    approval_scopes: frozenset[AgentKeyScope],
    enable_agent_access: bool = False,
) -> BatchIssueResult:
    """Atomically validate and mint one company-pinned connection key per chosen client.

    Validation runs across every requested company before any row is mutated so
    a single ineligible company never leaves partial keys behind.
    """
    unique_ids = list(dict.fromkeys(int(cid) for cid in company_ids))
    if not unique_ids:
        raise InvalidAgentScopeError("velg minst ett selskap å opprette nøkkel for")
    if len(unique_ids) > MAX_BATCH_COMPANIES:
        raise InvalidAgentScopeError(
            f"du kan opprette nøkler for høyst {MAX_BATCH_COMPANIES} selskaper om gangen"
        )
    if "\x00" in name:
        raise InvalidAgentScopeError("feltet inneholder ugyldige tegn")
    for cid in unique_ids:
        if cid < 1 or cid > _MAX_PG_INT32:
            raise CompanyNotFoundError("finner ikke selskapet")

    # Acquire canonical User -> Company lock order BEFORE checking BankID status
    # or locking companies, so concurrent BankID switches, password resets,
    # session revocations, or account erasure cannot race past batch issuance.
    locked_user, live_session = await agent_keys.lock_active_user_and_session(
        db, user_id=user.id, session=session, action="opprette en API-nøkkel"
    )
    if await is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "en konto som logger inn med BankID kan ikke lage nøkler ennå. Vi har spurt BankID "
            "om vilkårene deres tillater det, og slår det på hvis svaret er ja."
        )

    # Lock target (Company, CompanyMembership) rows in ascending company_id order
    # BEFORE checking agent_access_enabled, role, 2FA, or mutating any row.
    # Filtering by CompanyMembership.user_id and Company.closed_at IS NULL ensures
    # we never acquire locks on unowned or closed companies, while deterministic
    # ordering prevents PostgreSQL deadlocks across concurrent batch calls and
    # serializes with PUT /agent-access and membership changes.
    sorted_ids = sorted(unique_ids)
    locked_rows = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id.in_(sorted_ids),
                Company.closed_at.is_(None),
                CompanyMembership.user_id == locked_user.id,
            )
            .order_by(Company.id.asc())
            .with_for_update(of=(Company, CompanyMembership))
            .execution_options(populate_existing=True)
        )
    ).all()
    locked_by_id: dict[int, tuple[Company, CompanyMembership]] = {
        company.id: (company, membership) for company, membership in locked_rows
    }

    resolved_by_id: dict[int, tuple[Company, CompanyMembership]] = {}
    to_enable: list[Company] = []

    for cid in unique_ids:
        pair = locked_by_id.get(cid)
        if pair is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        company, membership = pair
        if not has_permission(membership.role, Permission.LEDGER_READ):
            raise PermissionDeniedError("du har ikke regnskapstilgang i alle valgte selskaper.")
        await agent_keys.assert_fresh_company_2fa(
            db, company=company, user=locked_user, session=live_session
        )
        require_permission(membership.role, Permission.AGENT_KEY_CREATE)
        agent_keys.require_role_allows(membership.role, scopes | approval_scopes)

        if not company.agent_access_enabled:
            if enable_agent_access and has_permission(membership.role, Permission.MEMBER_MANAGE):
                to_enable.append(company)
            elif not has_permission(membership.role, Permission.MEMBER_MANAGE):
                raise AgentAccessDisabledError(
                    f"nøkler for KI-agenter og API er slått av for {company.name}, og bare en "
                    "eier eller administrator kan slå dem på."
                )
            else:
                raise AgentAccessDisabledError(
                    f"nøkler for KI-agenter og API er slått av for {company.name}. "
                    "Bekreft at du vil slå på nøkler for de valgte selskapene før du oppretter."
                )
        resolved_by_id[cid] = (company, membership)

    enabled_ids: list[int] = []
    for company in sorted(to_enable, key=lambda c: c.id):
        company.agent_access_enabled = True
        enabled_ids.append(company.id)
    if enabled_ids:
        await db.flush()

    now = utc_now()
    issued_by_company: dict[int, BatchIssuedClientKey] = {}
    for cid in sorted_ids:
        company, membership = resolved_by_id[cid]
        issued = await agent_keys.issue_key(
            db,
            company=company,
            membership=membership,
            user=locked_user,
            name=name,
            scopes=scopes,
            approval_scopes=approval_scopes,
            lock_user=False,
            session=live_session,
        )
        issued.key.user = locked_user
        can_manage = has_permission(membership.role, Permission.MEMBER_MANAGE)
        issued_by_company[cid] = BatchIssuedClientKey(
            company_id=company.id,
            company_name=company.name,
            orgnr=company.orgnr,
            key=_to_key_item(
                issued.key,
                viewer_user_id=locked_user.id,
                can_manage_company=can_manage,
                now=now,
            ),
            connection_key=issued.connection_key,
        )

    issued_items = [issued_by_company[cid] for cid in unique_ids]
    ordered_enabled = [cid for cid in unique_ids if cid in set(enabled_ids)]
    return BatchIssueResult(issued=issued_items, enabled_access_company_ids=ordered_enabled)


async def batch_stop_client_keys(
    db: AsyncSession,
    *,
    user: User,
    session: UserSession,
    key_refs: Sequence[tuple[int, int]],
) -> list[int]:
    """Atomically verify and stop one or more live agent keys across client companies."""
    unique_refs = list(dict.fromkeys((int(cid), int(kid)) for cid, kid in key_refs))
    if not unique_refs:
        raise InvalidAgentScopeError("velg minst en nøkkel å stoppe")
    if len(unique_refs) > MAX_BATCH_COMPANIES:
        raise InvalidAgentScopeError(f"du kan stoppe høyst {MAX_BATCH_COMPANIES} nøkler om gangen")
    for cid, kid in unique_refs:
        if cid < 1 or cid > _MAX_PG_INT32:
            raise CompanyNotFoundError("finner ikke selskapet")
        if kid < 1 or kid > _MAX_PG_INT32:
            raise AgentKeyNotFoundError("fant ingen slik nøkkel")

    # Acquire canonical User -> Company -> AgentKey lock order so concurrent
    # session revocation, role demotion, member removal, or 2FA tightening
    # cannot race with revoking keys across clients.
    locked_user, live_session = await agent_keys.lock_active_user_and_session(
        db, user_id=user.id, session=session, action="stoppe en API-nøkkel"
    )

    sorted_company_ids = sorted({cid for cid, _ in unique_refs})
    locked_company_rows = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id.in_(sorted_company_ids),
                Company.closed_at.is_(None),
                CompanyMembership.user_id == locked_user.id,
            )
            .order_by(Company.id.asc())
            .with_for_update(of=(Company, CompanyMembership))
            .execution_options(populate_existing=True)
        )
    ).all()
    company_cache: dict[int, tuple[Company, CompanyMembership]] = {
        company.id: (company, membership) for company, membership in locked_company_rows
    }
    for cid in sorted_company_ids:
        pair = company_cache.get(cid)
        if pair is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        company, membership = pair
        if not has_permission(membership.role, Permission.LEDGER_READ):
            raise PermissionDeniedError("du har ikke regnskapstilgang i alle valgte selskaper.")
        await agent_keys.assert_fresh_company_2fa(
            db, company=company, user=locked_user, session=live_session
        )

    # Lock only agent keys belonging to already-verified companies in ascending
    # key id order so concurrent batch revokes cannot deadlock and key revocation
    # serializes cleanly with exchange_connection_key() and refresh().
    sorted_key_ids = sorted({kid for _, kid in unique_refs})
    locked_keys = list(
        (
            await db.scalars(
                select(AgentKey)
                .where(
                    AgentKey.id.in_(sorted_key_ids),
                    AgentKey.company_id.in_(sorted_company_ids),
                    AgentKey.kind == AgentKeyKind.AGENT,
                )
                .order_by(AgentKey.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    keys_by_pair: dict[tuple[int, int], AgentKey] = {
        (key.company_id, key.id): key for key in locked_keys
    }

    # Validate every target before mutating any row so a bad reference never
    # leaves a partial stop behind.
    targets: list[AgentKey] = []
    for cid, kid in unique_refs:
        _, membership = company_cache[cid]
        key = keys_by_pair.get((cid, kid))
        if key is None:
            raise AgentKeyNotFoundError("fant ingen slik nøkkel")
        if key.user_id != locked_user.id and not has_permission(
            membership.role, Permission.MEMBER_MANAGE
        ):
            raise AgentKeyNotFoundError("fant ingen slik nøkkel")
        targets.append(key)

    stopped_ids: list[int] = []
    for key in targets:
        if key.revoked_at is None:
            agent_keys.stop_key(key, AgentKeyStop.PERSON)
            stopped_ids.append(key.id)
    await db.flush()
    return stopped_ids
