"""CLI and service to scrub resurrected GDPR-erased data after a Neon PITR restore.

Usage::

    python -m myntos.domain.identity.pitr_scrub --dry-run
    python -m myntos.domain.identity.pitr_scrub --apply

Reads active zero-PII entries from the external erasure ledger
(:mod:`myntos.domain.identity.pitr_ledger`), checks the target database for any
resurrected ``User`` (active account, dirty tombstone, or leftover sessions /
credentials / memberships) or resurrected ``Company`` (past statutory retention
purge), and when ``--apply`` is passed replays clean erasure / tombstone
stripping / company purge idempotently.

Output is strictly zero-PII: only numeric IDs, action labels, and counts are
printed to stdout. Never prints emails, names, organisation numbers, or books.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import delete, event, exists, or_, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos import ext
from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge, PasskeyCredential
from myntos.core.config import Settings, get_settings
from myntos.db.session import database_engine_kwargs, install_closed_connection_guard
from myntos.domain.identity import closure, erasure, pitr_ledger, pruning
from myntos.domain.identity.models import (
    AgentKey,
    AgentToken,
    BiometricDevice,
    BiometricLoginChallenge,
    CompanyMembership,
    GovernmentLoginAttempt,
    OAuthLoginAttempt,
    OrganizationInvitation,
    OrganizationMembership,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserGovernmentIdentity,
    UserIdentity,
    UserRecoveryCode,
    UserSession,
    UserTotp,
)
from myntos.domain.identity.service import normalise_email
from myntos.domain.koblinger.models import CommerceOAuthAttempt
from myntos.domain.ledger.models import Company
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.timer.models import ProjectMember
from myntos.storage import DocumentStorage, get_storage

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

ScrubActionKind = Literal[
    "would_purge_company",
    "purged_company",
    "would_erase_user",
    "erased_user",
    "would_tombstone_blocked_user",
    "tombstoned_blocked_user",
    "would_delete_blocked_user",
    "deleted_blocked_user",
    "would_strip_tombstone",
    "stripped_tombstone",
    "would_delete_tombstone",
    "deleted_tombstone",
]


@dataclass(frozen=True)
class ScrubAction:
    """One zero-PII finding or applied scrub action for a resurrected record."""

    kind: pitr_ledger.LedgerEntryKind
    target_id: int
    action: ScrubActionKind


@dataclass(frozen=True)
class ScrubReport:
    """Zero-PII summary of one PITR restore scrub pass."""

    entries_read: int
    user_entries: int
    company_entries: int
    applied: bool
    actions: tuple[ScrubAction, ...]
    pruned_tombstones: int = 0

    @property
    def resurrected_count(self) -> int:
        return len(self.actions)


async def _user_has_personal_remnants(db: AsyncSession, user: User) -> bool:
    """Whether any personal credential, session, identity, or membership row exists."""
    user_id = user.id
    checks = (
        exists().where(UserSession.user_id == user_id),
        exists().where(UserEmailToken.user_id == user_id),
        exists().where(TotpLoginChallenge.user_id == user_id),
        exists().where(UserRecoveryCode.user_id == user_id),
        exists().where(UserTotp.user_id == user_id),
        exists().where(BiometricLoginChallenge.user_id == user_id),
        exists().where(BiometricDevice.user_id == user_id),
        exists().where(PushDevice.user_id == user_id),
        exists().where(NotificationPreference.user_id == user_id),
        exists().where(NotificationCompanyMute.user_id == user_id),
        exists().where(NotificationDeliveryLog.user_id == user_id),
        exists().where(PasskeyChallenge.user_id == user_id),
        exists().where(PasskeyCredential.user_id == user_id),
        exists().where(OAuthAuthCode.user_id == user_id),
        exists().where(UserIdentity.user_id == user_id),
        exists().where(OAuthLoginAttempt.user_id == user_id),
        exists().where(CommerceOAuthAttempt.user_id == user_id),
        exists().where(UserGovernmentIdentity.user_id == user_id),
        exists().where(GovernmentLoginAttempt.user_id == user_id),
        exists().where(ProjectMember.user_id == user_id),
        exists().where(CompanyMembership.user_id == user_id),
        exists().where(OrganizationMembership.user_id == user_id),
        exists().where(AgentKey.user_id == user_id, AgentKey.revoked_at.is_(None)),
        exists().where(
            AgentToken.key_id.in_(select(AgentKey.id).where(AgentKey.user_id == user_id))
        ),
        exists().where(
            or_(
                OrganizationInvitation.email == normalise_email(user.email),
                OrganizationInvitation.accepted_by_user_id == user_id,
            )
        ),
    )
    for check in checks:
        if await db.scalar(select(check)):
            return True
    return False


def _is_dirty_tombstone_row(user: User) -> bool:
    """Whether a tombstone user row still carries non-tombstone credential or email fields."""
    expected_email = erasure.TOMBSTONE_EMAIL.format(id=user.id)
    return (
        user.email != expected_email
        or user.password_hash is not None
        or user.is_active
        or user.email_verified_at is not None
        or user.last_login_at is not None
        or user.failed_login_attempts != 0
        or user.locked_until is not None
        or user.favorite_nav_paths is not None
    )


async def _scrub_company(
    sessions: SessionFactory,
    company_id: int,
    *,
    storage: DocumentStorage | None,
    apply: bool,
) -> ScrubAction | None:
    async with sessions() as db:
        exists_company = await db.scalar(select(Company.id).where(Company.id == company_id))
        if exists_company is None:
            return None
        if not apply:
            return ScrubAction(
                kind="company_purge",
                target_id=company_id,
                action="would_purge_company",
            )
        storage_keys = await closure.purge_company_now(db, company_id)
        if storage is not None:
            for key in storage_keys:
                await storage.delete(key)
        await db.commit()
        return ScrubAction(
            kind="company_purge",
            target_id=company_id,
            action="purged_company",
        )


async def _scrub_user(
    sessions: SessionFactory,
    user_id: int,
    *,
    storage: DocumentStorage | None,
    apply: bool,
) -> ScrubAction | None:
    async with sessions() as db:
        user = await db.scalar(select(User).where(User.id == user_id))
        if user is None:
            return None

        # Case 1: Resurrected active account (deleted_at is NULL).
        if user.deleted_at is None:
            plan = await erasure.plan_erasure(db, user)
            if not plan.blocked:
                if not apply:
                    return ScrubAction(
                        kind="user_erasure",
                        target_id=user_id,
                        action="would_erase_user",
                    )
                await erasure.erase_account(db, user, storage=storage, record_ledger=False)
                await db.commit()
                return ScrubAction(
                    kind="user_erasure",
                    target_id=user_id,
                    action="erased_user",
                )

            # Edge case: PITR rolled back an ownership transfer or company
            # closure that originally unblocked erasure. Never leave erased
            # personal credentials alive; strip personal data and keep a clean
            # tombstone only if retained books still name this user.
            keeps_name = await erasure.is_named_by_records(db, user_id)
            if not apply:
                return ScrubAction(
                    kind="user_erasure",
                    target_id=user_id,
                    action=(
                        "would_tombstone_blocked_user"
                        if keeps_name
                        else "would_delete_blocked_user"
                    ),
                )
            org_ids = await erasure.strip_personal_data(db, user)
            await erasure._settle_organizations(db, org_ids)
            if keeps_name:
                erasure._leave_tombstone(user)
            else:
                await db.execute(delete(User).where(User.id == user_id))
                db.expunge(user)
            await db.commit()
            return ScrubAction(
                kind="user_erasure",
                target_id=user_id,
                action="tombstoned_blocked_user" if keeps_name else "deleted_blocked_user",
            )

        # Case 2: Existing tombstone row: verify no unreferenced tombstone or
        # leftover personal credentials/sessions survived the restore.
        named = await erasure.is_named_by_records(db, user_id)
        dirty = _is_dirty_tombstone_row(user) or await _user_has_personal_remnants(db, user)
        if not named:
            if not apply:
                return ScrubAction(
                    kind="user_erasure",
                    target_id=user_id,
                    action="would_delete_tombstone",
                )
            org_ids = await erasure.strip_personal_data(db, user)
            await erasure._settle_organizations(db, org_ids)
            await db.execute(delete(User).where(User.id == user_id))
            db.expunge(user)
            await db.commit()
            return ScrubAction(
                kind="user_erasure",
                target_id=user_id,
                action="deleted_tombstone",
            )
        if dirty:
            if not apply:
                return ScrubAction(
                    kind="user_erasure",
                    target_id=user_id,
                    action="would_strip_tombstone",
                )
            org_ids = await erasure.strip_personal_data(db, user)
            await erasure._settle_organizations(db, org_ids)
            erasure._leave_tombstone(user)
            await db.commit()
            return ScrubAction(
                kind="user_erasure",
                target_id=user_id,
                action="stripped_tombstone",
            )
        return None


async def scrub_database(
    sessions: SessionFactory,
    *,
    storage: DocumentStorage | None = None,
    ledger_store: pitr_ledger.ErasureLedgerStore | None = None,
    settings: Settings | None = None,
    apply: bool = False,
    retention_days: int | None = None,
    now: datetime | None = None,
) -> ScrubReport:
    """Inspect (and with ``apply=True`` scrub) resurrected records named in the PITR ledger.

    Purges resurrected companies **before** scrubbing users so a user whose only
    retained records lived inside a purged company is deleted outright rather
    than left behind as an orphaned tombstone.
    """
    entries = await pitr_ledger.read_entries(
        storage=storage,
        ledger_store=ledger_store,
        settings=settings,
        retention_days=retention_days,
        now=now,
    )
    company_ids: list[int] = []
    seen_companies: set[int] = set()
    user_ids: list[int] = []
    seen_users: set[int] = set()
    for entry in entries:
        if entry.kind == "company_purge" and entry.company_id is not None:
            if entry.company_id not in seen_companies:
                seen_companies.add(entry.company_id)
                company_ids.append(entry.company_id)
        elif (
            entry.kind == "user_erasure"
            and entry.user_id is not None
            and entry.user_id not in seen_users
        ):
            seen_users.add(entry.user_id)
            user_ids.append(entry.user_id)

    actions: list[ScrubAction] = []
    for company_id in company_ids:
        action = await _scrub_company(sessions, company_id, storage=storage, apply=apply)
        if action is not None:
            actions.append(action)

    for user_id in user_ids:
        action = await _scrub_user(sessions, user_id, storage=storage, apply=apply)
        if action is not None:
            actions.append(action)

    pruned_tombstones = 0
    if apply and any(a.kind == "company_purge" for a in actions):
        async with sessions() as db:
            pruned_tombstones = await pruning.prune_expired_tombstones(db)
            await db.commit()

    return ScrubReport(
        entries_read=len(entries),
        user_entries=len(user_ids),
        company_entries=len(company_ids),
        applied=apply,
        actions=tuple(actions),
        pruned_tombstones=pruned_tombstones,
    )


def format_report(report: ScrubReport) -> str:
    """Format a strictly zero-PII human-readable summary for CLI output."""
    mode = "APPLY" if report.applied else "DRY-RUN"
    lines = [
        f"PITR GDPR scrub ({mode})",
        f"  Ledger entries read: {report.entries_read} "
        f"(users={report.user_entries}, companies={report.company_entries})",
        f"  Resurrected targets: {report.resurrected_count}",
    ]
    for item in report.actions:
        lines.append(f"  - [{item.action}] {item.kind} id={item.target_id}")
    if report.pruned_tombstones:
        lines.append(f"  Pruned unreferenced tombstones: {report.pruned_tombstones}")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m myntos.domain.identity.pitr_scrub",
        description=(
            "Re-apply GDPR account erasures and post-retention company purges recorded "
            "in the external PITR erasure ledger after restoring a PostgreSQL backup."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect the database and report resurrected IDs without modifying anything.",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Replay erasure, tombstone stripping, and company purge for resurrected IDs.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Target async SQLAlchemy DATABASE_URL (defaults to configured DATABASE_URL).",
    )
    parser.add_argument(
        "--ledger-dir",
        type=Path,
        default=None,
        help=(
            "Explicit local ledger directory override "
            "(otherwise uses ERASURE_LEDGER_DIR or storage)."
        ),
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help="Optional age window in days; omit to replay every entry present in the ledger.",
    )
    return parser


async def _run_cli(args: argparse.Namespace) -> ScrubReport:
    import myntos.db.models  # noqa: F401  # ensure all ORM models are registered

    ext.load_plugins()
    settings = get_settings()
    url = (args.database_url or settings.database_url).strip()
    engine: AsyncEngine = create_async_engine(url, **database_engine_kwargs(url))
    if url.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: object, _record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    install_closed_connection_guard(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    ledger_store: pitr_ledger.ErasureLedgerStore | None = None
    if args.ledger_dir is not None:
        ledger_store = pitr_ledger.LocalErasureLedgerStore(args.ledger_dir, include_prefix=False)

    storage: DocumentStorage | None = None
    try:
        storage = get_storage()
    except Exception:
        logger.warning(
            "Document storage unavailable during PITR scrub; proceeding without blob delete"
        )

    try:
        return await scrub_database(
            session_factory,
            storage=storage,
            ledger_store=ledger_store,
            settings=settings,
            apply=bool(args.apply),
            retention_days=args.retention_days,
        )
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    report = asyncio.run(_run_cli(args))
    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
