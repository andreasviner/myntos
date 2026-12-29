"""Background GDPR pruning for short-lived login state and expired user tombstones.

Five kinds of rows accumulate without an expiry path of their own unless swept
on a schedule (docs/gdpr.md):

1. **Expired ``OAuthLoginAttempt`` rows.** Single-use OIDC state/nonce/PKCE
   rows that live for minutes. Once ``expires_at`` has passed they can never be
   redeemed, and keeping them serves no audit purpose.
2. **Expired ``GovernmentLoginAttempt`` rows.** ID-porten authorization attempts
   carry a fødselsnummer (``pid``) and a Fernet-sealed access token. A completed
   attempt whose token is still usable (``token_expires_at > now`` and
   ``used_at IS NULL``) is left untouched even if the shorter callback window
   ``expires_at`` has passed; once both windows are over (or the token is spent
   and the callback window has ended) the row is deleted so government
   identifiers do not linger in the database.
3. **Expired ``PendingProviderSignup`` rows.** Holds a person's name and BankID
   broker pseudonym for thirty minutes while they type an email address.
   :mod:`myntos.domain.identity.provider_signup` sweeps expired rows whenever
   another signup starts, which on a quiet installation can leave the last
   abandoned signup sitting past its deadline.
4. **Expired ``TotpLoginChallenge`` rows.** Short-lived (5-minute) second-factor
   challenges created after password login. Once ``expires_at`` has passed they
   can never be redeemed and serve no audit purpose.
5. **Expired erased-user tombstones.** When an account is deleted under GDPR
   art. 17 while retained bookkeeping records still name the person, the
   ``app_user`` row stays as a tombstone (``deleted_at IS NOT NULL``) with only
   the id and ``full_name``. Once the books naming them are purged past their
   five-year retention, :func:`~myntos.domain.identity.erasure.is_named_by_records`
   answers false and the tombstone row can finally be deleted too.

Like the rest of the identity domain this module does not commit: callers
(``myntos.main._purge_daily`` and tests) own the transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.auth import oauth_mcp
from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge
from myntos.core.clock import utc_now
from myntos.domain.identity import erasure
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalStatus,
    AgentKey,
    AgentToken,
    BiometricLoginChallenge,
    GovernmentLoginAttempt,
    OAuthLoginAttempt,
    PendingProviderSignup,
    TotpLoginChallenge,
    User,
    UserEmailToken,
)
from myntos.domain.koblinger.models import CommerceOAuthAttempt
from myntos.domain.notifications import service as notifications_service


@dataclass(frozen=True)
class PruneResult:
    """Counts of expired identity records removed in one pruning pass."""

    oauth_attempts: int = 0
    government_attempts: int = 0
    pending_signups: int = 0
    totp_challenges: int = 0
    biometric_challenges: int = 0
    passkey_challenges: int = 0
    oauth_auth_codes: int = 0
    oauth_dynamic_clients: int = 0
    commerce_oauth_attempts: int = 0
    ki_mailbox_oauth_attempts: int = 0
    notification_delivery_logs: int = 0
    agent_tokens: int = 0
    approval_payloads: int = 0
    email_tokens: int = 0
    tombstones: int = 0

    @property
    def total(self) -> int:
        return (
            self.oauth_attempts
            + self.government_attempts
            + self.pending_signups
            + self.totp_challenges
            + self.biometric_challenges
            + self.passkey_challenges
            + self.oauth_auth_codes
            + self.oauth_dynamic_clients
            + self.commerce_oauth_attempts
            + self.ki_mailbox_oauth_attempts
            + self.notification_delivery_logs
            + self.agent_tokens
            + self.approval_payloads
            + self.email_tokens
            + self.tombstones
        )


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


async def prune_oauth_login_attempts(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``OAuthLoginAttempt`` rows whose callback window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(
        delete(OAuthLoginAttempt).where(OAuthLoginAttempt.expires_at <= cutoff)
    )
    return _rowcount(result)


async def prune_government_login_attempts(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``GovernmentLoginAttempt`` rows that can no longer be completed or used.

    An ID-porten callback may have stored a sealed access token whose
    ``token_expires_at`` outlives the shorter callback ``expires_at`` window.
    Rows with an unspent, still-valid sealed token are preserved so pruning
    cannot invalidate an in-progress tax or VAT submission.
    """
    cutoff = now or utc_now()
    result = await db.execute(
        delete(GovernmentLoginAttempt).where(
            GovernmentLoginAttempt.expires_at <= cutoff,
            or_(
                GovernmentLoginAttempt.token_expires_at.is_(None),
                GovernmentLoginAttempt.token_expires_at <= cutoff,
                GovernmentLoginAttempt.used_at.is_not(None),
            ),
        )
    )
    return _rowcount(result)


async def prune_pending_provider_signups(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``PendingProviderSignup`` rows past their deadline.

    Closes the quiet-installation gap where an abandoned BankID signup would
    otherwise wait until the next BankID signup triggered the on-write sweep.
    """
    cutoff = now or utc_now()
    result = await db.execute(
        delete(PendingProviderSignup).where(PendingProviderSignup.expires_at <= cutoff)
    )
    return _rowcount(result)


async def prune_totp_login_challenges(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``TotpLoginChallenge`` rows whose five-minute login window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(
        delete(TotpLoginChallenge).where(TotpLoginChallenge.expires_at <= cutoff)
    )
    return _rowcount(result)


async def prune_biometric_login_challenges(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``BiometricLoginChallenge`` rows whose two-minute login window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.expires_at <= cutoff)
    )
    return _rowcount(result)


async def prune_passkey_challenges(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``PasskeyChallenge`` rows whose five-minute WebAuthn window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.expires_at <= cutoff))
    return _rowcount(result)


async def prune_oauth_auth_codes(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``OAuthAuthCode`` rows whose short-lived PKCE exchange window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.expires_at <= cutoff))
    return _rowcount(result)


async def prune_commerce_oauth_attempts(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``CommerceOAuthAttempt`` rows whose callback window has expired."""
    cutoff = now or utc_now()
    result = await db.execute(
        delete(CommerceOAuthAttempt).where(CommerceOAuthAttempt.expires_at <= cutoff)
    )
    return _rowcount(result)


async def prune_ki_mailbox_oauth_attempts(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delegate plugin-owned OAuth attempt pruning to installed plugins."""
    cutoff = now or utc_now()
    return await ext.on_identity_prune(db, now=cutoff)


async def prune_expired_agent_tokens(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete ``AgentToken`` rows past ``expires_at``.

    Spent refresh tokens are kept until their own ``expires_at`` for reuse
    detection; past that, replay is rejected for expiry anyway, and abandoned
    or expired keys would otherwise leave stale rows behind indefinitely.
    """
    cutoff = now or utc_now()
    result = await db.execute(delete(AgentToken).where(AgentToken.expires_at <= cutoff))
    return _rowcount(result)


async def prune_expired_approval_payloads(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Empty stored files and unexecuted bodies on inactive/expired ``AgentApproval`` rows.

    Complements ``approvals.forget_files`` (which runs lazily when a company's
    approval list is opened) so abandoned receipt uploads and request payloads
    never linger in PostgreSQL on quiet companies. Never touches ``running``
    approvals or completed (``done``) records' metadata.
    """
    cutoff = now or utc_now()
    inactive_ids = (
        select(AgentApproval.id)
        .join(AgentKey, AgentKey.id == AgentApproval.key_id)
        .where(
            AgentApproval.status != AgentApprovalStatus.RUNNING,
            or_(
                AgentApproval.status != AgentApprovalStatus.PENDING,
                AgentApproval.expires_at <= cutoff,
                AgentKey.revoked_at.is_not(None),
                AgentKey.expires_at <= cutoff,
            ),
        )
    )
    files_cleared = await db.execute(
        update(AgentApprovalFile)
        .where(
            AgentApprovalFile.content.is_not(None),
            AgentApprovalFile.approval_id.in_(inactive_ids),
        )
        .values(content=None)
        .execution_options(synchronize_session=False)
    )
    bodies_cleared = await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id.in_(inactive_ids),
            AgentApproval.status != AgentApprovalStatus.DONE,
            or_(AgentApproval.body.is_not(None), AgentApproval.form.is_not(None)),
        )
        .values(body=None, form=None)
        .execution_options(synchronize_session=False)
    )
    return _rowcount(files_cleared) + _rowcount(bodies_cleared)


async def prune_expired_email_tokens(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete expired ``UserEmailToken`` rows safely outside the 1-hour mail rate cap.

    Preserves all rows created within the last two hours so hourly per-account
    mail throttling and verification resend cooldowns remain exact while ensuring
    abandoned ``email`` / ``new_email`` PII does not accumulate indefinitely.
    """
    cutoff = now or utc_now()
    rate_window_cutoff = cutoff - timedelta(hours=2)
    result = await db.execute(
        delete(UserEmailToken).where(
            UserEmailToken.expires_at <= cutoff,
            UserEmailToken.created_at <= rate_window_cutoff,
        )
    )
    return _rowcount(result)


async def prune_expired_tombstones(db: AsyncSession) -> int:
    """Delete erased-user tombstones no longer referenced by any retained record.

    Uses :func:`myntos.domain.identity.erasure.is_named_by_records` -- the exact
    same check erasure uses to decide whether a tombstone was required in the
    first place -- so a tombstone is never removed while a voucher, bilag,
    filing, bank import, grouping choice, or data-sharing choice still names it.
    """
    tombstone_ids = list(await db.scalars(select(User.id).where(User.deleted_at.is_not(None))))
    removed = 0
    for user_id in tombstone_ids:
        if await erasure.is_named_by_records(db, user_id):
            continue
        # Defense in depth: re-assert deleted_at IS NOT NULL on the DELETE itself
        # so an active user row can never be deleted even under a bug or race.
        result = await db.execute(
            delete(User).where(User.id == user_id, User.deleted_at.is_not(None))
        )
        removed += _rowcount(result)
    return removed


async def prune_expired(db: AsyncSession, *, now: datetime | None = None) -> PruneResult:
    """Run all GDPR identity pruning rules in one pass. Caller commits."""
    cutoff = now or utc_now()
    return PruneResult(
        oauth_attempts=await prune_oauth_login_attempts(db, now=cutoff),
        government_attempts=await prune_government_login_attempts(db, now=cutoff),
        pending_signups=await prune_pending_provider_signups(db, now=cutoff),
        totp_challenges=await prune_totp_login_challenges(db, now=cutoff),
        biometric_challenges=await prune_biometric_login_challenges(db, now=cutoff),
        passkey_challenges=await prune_passkey_challenges(db, now=cutoff),
        oauth_auth_codes=await prune_oauth_auth_codes(db, now=cutoff),
        oauth_dynamic_clients=await oauth_mcp.prune_unused_dynamic_oauth_clients(db, now=cutoff),
        commerce_oauth_attempts=await prune_commerce_oauth_attempts(db, now=cutoff),
        ki_mailbox_oauth_attempts=await prune_ki_mailbox_oauth_attempts(db, now=cutoff),
        notification_delivery_logs=await notifications_service.prune_old_delivery_logs(
            db, now=cutoff
        ),
        agent_tokens=await prune_expired_agent_tokens(db, now=cutoff),
        approval_payloads=await prune_expired_approval_payloads(db, now=cutoff),
        email_tokens=await prune_expired_email_tokens(db, now=cutoff),
        tombstones=await prune_expired_tombstones(db),
    )
