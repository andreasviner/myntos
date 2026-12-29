"""Deleting a company from Myntos without deleting books the law says to keep.

An owner who is done with Myntos (the business wound up, or moved to another
program) wants the company gone. Bokføringsloven § 13 second paragraph says
the books may not be gone yet: the vouchers, the bilag, the filings and the
annual accounts are kept for five years after the end of the financial year
they belong to, and agreements and correspondence for three and a half. The
duty is the company's, and it outlives the business: aksjeloven § 16-10
fourth paragraph puts it on whoever winds a company up, and Skatteetaten's
principle statement on retention after winding-up and bankruptcy says there
is no general exemption. The reasoning is written out in docs/gdpr.md under
«Deleting a company»; the short version:

- **Nothing entered: deleted now.** Books holding only what setup seeded have
  nothing to keep, exactly as the account erasure decides (:func:`has_books`).
- **Anything entered: locked away, then deleted.** ``closed_at`` takes the
  company out of every list and every route (``get_company_for_user`` refuses
  it), everybody but its owners loses their membership, every key stops,
  every invitation goes, and the confirmed claim on the orgnr stops counting,
  so nobody confirming it later is warned about books nobody works in.
  ``retain_until`` is the last day it is kept. :func:`purge_expired` deletes
  it, stored files included, the day after.

The owner is told to download a SAF-T file for every year first, because that
is the company's own copy of the entries. It is not the whole of the books:
SAF-T carries no bilag. So the books stay here, locked, rather than going the
moment the owner asks, and an owner can open them again (:func:`reopen_company`)
for as long as they are kept, which is how the company produces a receipt for
a bokettersyn three years after it left.

Like the rest of the identity domain this module does not commit. The proof
that the owner is at the keyboard is the account erasure's
(:func:`myntos.domain.identity.service.confirm_identity`), asked by the route.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

# Models only, never services, for the reason erasure gives: deleting books
# means naming every table that holds them.
from myntos import ext
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingDocument
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingDocument
from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
from myntos.auth.oauth_models import OAuthAuthCode
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.avtaler.models import PropertyLease
from myntos.domain.bank.models import BankStatementFile
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentFeeAgreement,
    OcrImportFile,
    PaymentBatch,
)
from myntos.domain.bilag.models import Attachment
from myntos.domain.data_sharing.models import DataSharingChoice, DataSharingLevel
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.models import InvoiceReminder, RecurringInvoice, SalesDocument
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentShareLink,
    InvoiceExtraAttachment,
)
from myntos.domain.frister.models import CompanyCalendarFeed
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.erasure import has_books
from myntos.domain.identity.errors import (
    CompanyClosureBlockedError,
    CompanyNameMismatchError,
    ReauthenticationRequiredError,
    ReopenBlockedError,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyStop,
    AgentToken,
    CompanyMembership,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceOAuthAttempt
from myntos.domain.lager.models import PurchaseOrder, StockMovement
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, Journal, Party, Transaction, TransactionLine
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    FeriepengerAdjustment,
    NavRefundClaim,
    PayrollRun,
    PayrollRunBenefitLine,
    PayrollRunDeductionLine,
    PayrollRunLine,
    PayrollSettings,
    PayrollVariableLine,
)
from myntos.domain.mottak.autopost_models import AutopostSettings
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
)
from myntos.domain.mva.models import MvaFiling, MvaFilingDocument
from myntos.domain.notifications.models import NotificationCompanyMute
from myntos.domain.peppol.models import PeppolRegistration
from myntos.domain.timer.models import ActiveClockIn, ProjectMember
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.saft.models import ImportedDocument, ImportStatus, SaftImport, SaftImportFile
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingFilingDocument,
)
from myntos.storage.base import DocumentStorage
from myntos.storage.keys import KEY_PATTERN, thumbnail_key

logger = logging.getLogger(__name__)
_MAX_PG_INT32 = 2_147_483_647  # PostgreSQL int4 max; out-of-range ids answer 404.

#: Bokføringsloven § 13 second paragraph: five years after the end of the
#: financial year, for nr. 1 to 4 of the first paragraph (the annual accounts
#: and other mandatory reporting, specifications, documentation of what was
#: entered, the auditor's letters). Nr. 5 to 8 need three and a half, so five
#: covers everything Myntos holds. Unchanged by lov 19. juni 2026 nr. 39.
RETENTION_YEARS = 5

# The date in Norway, which is the date the financial year is reckoned in.
# Not the UTC date: a company deleted at half past midnight on 1 January,
# Norwegian time, has entered something in the new year, and UTC would
# still say the old one and end its retention a year early.
today_in_norway = oslo_today


class ClosureOutcome(StrEnum):
    """What deleting the company does to its books."""

    # Nothing entered: gone at once, with the account erasure's reasoning.
    DELETED = "deleted"
    # Something entered: locked away until ``retain_until``, then gone.
    KEPT = "kept"


@dataclass(frozen=True)
class ClosurePlan:
    """What deleting this company would do, worked out before doing any of it.

    The same value answers the page and gates the deletion, as the account
    erasure's plan does, so the page cannot promise what the deletion would
    not do.
    """

    outcome: ClosureOutcome
    # The last day the books are kept. None when they are deleted at once.
    retain_until: date | None
    # The financial years with vouchers in them, oldest first: one SAF-T file
    # each, which is what the page asks the owner to download first.
    years: list[int]
    # People other than the caller whose access ends: everyone but the owners
    # leaves at once, and the owners keep only the right to open it again.
    members_leaving: int
    # Keys for agents that stop for good.
    live_keys: int
    # Whether this is a practice test company (exempt from 5-year retention lock).
    is_test: bool = False


def _normalised(name: str) -> str:
    return " ".join(name.split()).casefold()


def require_name(company: Company, typed: str) -> None:
    """Refuse unless ``typed`` is the company's name, give or take case and spaces.

    Asked of everyone, whatever proof of identity they give: it says which
    books they meant, which a password does not. Lenient on case and spacing
    only, because «nordmann consulting as» is plainly the same answer and a
    refusal over a capital letter teaches nothing.
    """
    if _normalised(typed) != _normalised(company.name):
        raise CompanyNameMismatchError(
            f"skriv navnet på selskapet akkurat slik det står: {company.name}"
        )


def retention_end(last_year: int) -> date:
    """The last day books whose latest entry is in ``last_year`` must be kept.

    Financial years in Myntos are calendar years (myntos.saft.move), so
    "five years after the end of the financial year" is 31 December five
    years on.
    """
    return date(last_year + RETENTION_YEARS, 12, 31)


async def _years_with_vouchers(db: AsyncSession, company_id: int) -> list[int]:
    rows = await db.scalars(
        select(Transaction.financial_year)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company_id)
        .distinct()
        .order_by(Transaction.financial_year)
    )
    return list(rows)


async def plan_closure(
    db: AsyncSession, company: Company, *, user_id: int, today: date | None = None
) -> ClosurePlan:
    """Work out what deleting ``company`` would do, without doing it.

    The retention runs from the later of this year and the last year with a
    voucher in it. This year, because anything entered up to today (a bilag,
    a draft, a filing) belongs to a year no later than this one; the last
    voucher year, because a voucher may be dated ahead, and its year is the one
    whose end the law counts from.
    """
    today = today or today_in_norway()
    years = await _years_with_vouchers(db, company.id)
    is_test = bool(getattr(company, "is_test", False))
    kept = (not is_test) and await has_books(db, company.id)
    members_leaving = await db.scalar(
        select(func.count())
        .select_from(CompanyMembership)
        .where(
            CompanyMembership.company_id == company.id,
            CompanyMembership.user_id != user_id,
        )
    )
    live_keys = await db.scalar(
        select(func.count())
        .select_from(AgentKey)
        .where(AgentKey.company_id == company.id, AgentKey.revoked_at.is_(None))
    )
    return ClosurePlan(
        outcome=ClosureOutcome.KEPT if kept else ClosureOutcome.DELETED,
        retain_until=retention_end(max([today.year, *years])) if kept else None,
        years=years,
        members_leaving=members_leaving or 0,
        live_keys=live_keys or 0,
        is_test=is_test,
    )


async def _delete_storage_objects(
    storage: DocumentStorage,
    keys: tuple[str, ...] | list[str],
    *,
    company_id: int,
    phase: str,
) -> None:
    """Best-effort deletion of R2 objects strictly outside any DB lock/transaction."""
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:
            logger.error(
                "Failed to delete R2 object during %s (company_id=%s)",
                phase,
                company_id,
            )


async def _assert_fresh_company_2fa(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    session: UserSession,
    action: str,
) -> None:
    """Re-verify session liveness and mandatory company 2FA under Company FOR UPDATE.

    Refreshes any pre-loaded ``CompanySecurityPolicy`` and ``UserSession`` in the
    SQLAlchemy identity map so a concurrent policy enablement (UPDATE ``False``
    -> ``True``), session revocation/deletion, or MFA drop cannot be masked by
    cached ORM state. Fails closed if a persisted session row is missing,
    belongs to another user, or is no longer live.
    """
    from myntos.auth import passkeys as passkey_auth
    from myntos.auth.passkey_models import CompanySecurityPolicy
    from myntos.auth.sessions import is_live as session_is_live

    await db.scalar(
        select(CompanySecurityPolicy)
        .where(CompanySecurityPolicy.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if session.id is not None:
        live_session = await db.scalar(
            select(UserSession)
            .where(UserSession.id == session.id, UserSession.user_id == user.id)
            .execution_options(populate_existing=True)
        )
    else:
        live_session = session if session.user_id == user.id else None
    if live_session is None or not session_is_live(live_session, now=utc_now()):
        raise ReauthenticationRequiredError(
            f"innloggingen er utløpt eller avsluttet. Logg inn på nytt for å {action}"
        )
    await passkey_auth.assert_company_2fa_satisfied(db, company, user, session=live_session)


async def close_company(
    db: AsyncSession,
    company: Company,
    *,
    user_id: int,
    today: date | None = None,
    storage: DocumentStorage | None = None,
    session: UserSession | None = None,
) -> ClosurePlan:
    """Delete ``company`` from Myntos: at once when empty, after its retention otherwise.

    Re-plans rather than trusting the plan the page showed, for the reason
    the account erasure does: somebody may have posted something in between,
    and an empty company that stopped being empty must be kept, not deleted.
    """
    # Lock Organization -> Company (canonical order, matching reopen_company
    # and erase_account) so immediate purge deleting an empty Organization
    # never deadlocks against concurrent reopen or company creation.
    await db.execute(
        select(Organization.id).where(Organization.id == company.organization_id).with_for_update()
    )
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.closed_at is not None:
        raise CompanyNotFoundError("finner ikke selskapet")
    # Re-verify caller ownership, active account, and company 2FA policy under
    # Company FOR UPDATE with ``populate_existing=True`` so a co-owner who
    # concurrently demoted/removed the caller or enabled mandatory 2FA (e.g.
    # during Argon2 reauthentication) cannot be bypassed via stale ORM state.
    actor_row = (
        await db.execute(
            select(CompanyMembership, User)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.company_id == locked.id,
                CompanyMembership.user_id == user_id,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    ).first()
    if actor_row is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    actor_membership, actor_user = actor_row
    require_permission(actor_membership.role, Permission.ORGANIZATION_DELETE)
    if session is not None:
        await _assert_fresh_company_2fa(
            db, company=locked, user=actor_user, session=session, action="slette selskapet"
        )
    busy = await db.scalar(
        select(SaftImport.id).where(
            SaftImport.company_id == locked.id,
            SaftImport.status.in_((ImportStatus.READING.value, ImportStatus.POSTING.value)),
        )
    )
    if busy is not None:
        raise CompanyClosureBlockedError(
            "en SAF-T-innlesing leses eller føres akkurat nå. Vent til den er ferdig, og prøv igjen"
        )
    plan = await plan_closure(db, locked, user_id=user_id, today=today)
    # Anything this request already changed is written while the rows exist,
    # as in the erasure: the commit at the end must not chase deleted rows.
    await db.flush()
    from myntos.domain.identity import pitr_ledger

    company_id = locked.id
    sub_targets: list[tuple[str, str, str]] = []
    if not getattr(locked, "is_test", False):
        from myntos.integrations import open_banking

        sub_targets = await open_banking.collect_company_subscription_targets(db, company_id)

    def _schedule_ob_cancel() -> None:
        if not sub_targets:
            return
        from myntos.integrations import open_banking

        bound_targets = list(sub_targets)

        async def _cancel_subs() -> None:
            await open_banking.cancel_subscription_targets(bound_targets, company_id=company_id)

        pitr_ledger.schedule_post_commit(db, _cancel_subs)

    if plan.outcome is ClosureOutcome.DELETED:
        storage_keys = await purge_company_now(db, company_id)
        if locked in db:
            db.expunge(locked)
        if company is not locked and company in db:
            db.expunge(company)
        # Queue the GDPR PITR purge marker FIRST so a crash/timeout during slow
        # external Open Banking calls or multi-object R2 blob deletions never
        # leaves a committed company purge unrecorded in the external ledger.
        pitr_ledger.schedule_company_purge(db, company_id=company_id, storage=storage)
        _schedule_ob_cancel()
        if storage is not None and storage_keys:
            bound_storage, keys_to_delete = storage, tuple(storage_keys)

            async def _delete_blobs() -> None:
                await _delete_storage_objects(
                    bound_storage, keys_to_delete, company_id=company_id, phase="immediate purge"
                )

            pitr_ledger.schedule_post_commit(db, _delete_blobs)
        return plan

    _schedule_ob_cancel()

    from myntos.auth import idempotency

    now_closed = utc_now()
    locked.closed_at = now_closed
    locked.retain_until = plan.retain_until
    # The switch goes off as well as every key stopping, so opening the books
    # again later does not bring an agent back with them (agents-and-api.md
    # rule 3: turning access off stops keys for good).
    locked.agent_access_enabled = False
    # Sharing goes back to nothing for the same reason, and logged like any
    # other change: these books are no longer being worked in, so there is
    # nothing to improve Myntos with, and a reopening should not quietly resume
    # a choice made for books that were in use (docs/data-sharing.md).
    if locked.data_sharing != DataSharingLevel.NONE.value:
        locked.data_sharing = DataSharingLevel.NONE.value
        db.add(
            DataSharingChoice(
                company_id=company_id, level=DataSharingLevel.NONE.value, chosen_by_user_id=user_id
            )
        )
    # Closed books must not hold the company's Peppol receiving inbox in Myntos,
    # so incoming invoices cannot land in locked books or block another active
    # set of books from taking over receiving for the same orgnr.
    await db.execute(
        update(PeppolRegistration)
        .where(
            PeppolRegistration.company_id == company_id,
            PeppolRegistration.receiving_enabled.is_(True),
        )
        .values(receiving_enabled=False, receiving_enabled_at=None)
        .execution_options(synchronize_session="fetch")
    )
    # Closed books must not accept new emailed invoices (or keep temporary
    # bulk-import bypasses), emit webhooks, or run recurring/auto-purring/autopost
    # jobs (SEC-30).
    await db.execute(
        update(CompanyInboxAddress)
        .where(CompanyInboxAddress.company_id == company_id)
        .values(enabled=False, bulk_import_until=None)
        .execution_options(synchronize_session="fetch")
    )
    for toggle_model, flag_col in (
        (RecurringInvoice, RecurringInvoice.active),
        (AutoPurringPlan, AutoPurringPlan.enabled),
        (AutopostSettings, AutopostSettings.enabled),
        (WebhookEndpoint, WebhookEndpoint.active),
    ):
        await db.execute(
            update(toggle_model)
            .where(toggle_model.company_id == company_id, flag_col.is_(True))
            .values({flag_col.key: False})
            .execution_options(synchronize_session="fetch")
        )
    # Closed books stop serving their public iCal deadline subscription URL,
    # discard unfinished OAuth flows/codes, cancel active clock-ins, and fail
    # queued webhook deliveries so reopening cannot fire stale events.
    await _delete_company_rows(
        db, company_id, (CompanyCalendarFeed, CommerceOAuthAttempt, OAuthAuthCode, ActiveClockIn)
    )
    await db.execute(
        update(WebhookDelivery)
        .where(WebhookDelivery.company_id == company_id, WebhookDelivery.status == "queued")
        .values(status="failed", error_code="company_closed")
        .execution_options(synchronize_session="fetch")
    )
    # Revoke active/pending Open Banking consents, cancel non-terminal
    # onboardings, and revoke the per-payment fee agreement so reopening never
    # resumes abandoned KYC flows or silently bills fees accepted pre-closure.
    live_consent_statuses = (
        BankConsentStatus.VENTER.value,
        BankConsentStatus.AKTIV.value,
        BankConsentStatus.UTLOP_SNART.value,
    )
    await db.execute(
        update(BankConsent)
        .where(BankConsent.company_id == company_id, BankConsent.status.in_(live_consent_statuses))
        .values(
            status=BankConsentStatus.TILBAKEKALT.value,
            revoked_at=now_closed,
            auto_sync_enabled=False,
        )
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(BankOnboarding)
        .where(
            BankOnboarding.company_id == company_id,
            BankOnboarding.status.notin_(("Rejected", "Cancelled")),
        )
        .values(status="Cancelled", updated_at=now_closed)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(BankPaymentFeeAgreement)
        .where(
            BankPaymentFeeAgreement.company_id == company_id,
            BankPaymentFeeAgreement.accepted.is_(True),
        )
        .values(accepted=False, revoked_at=now_closed, updated_at=now_closed)
        .execution_options(synchronize_session="fetch")
    )
    # Closed books immediately pause third-party commerce connections, wipe
    # stored API keys/OAuth tokens/webhook secrets (GDPR art. 5(1)(e) & art. 32),
    # while keeping historical CommerceEvent rows linked for 5-year retention.
    await db.execute(
        update(CommerceConnection)
        .where(CommerceConnection.company_id == company_id)
        .values(
            status="paused",
            auto_post=False,
            sync_interval_minutes=0,
            credentials_encrypted=None,
            webhook_secret_encrypted=None,
            webhook_secret_prefix=None,
            updated_at=now_closed,
        )
        .execution_options(synchronize_session="fetch")
    )
    # Let installed plugins disable integrations, discard credentials, and stop subscriptions.
    await ext.on_company_close(db, company_id=company_id, now=now_closed)
    # Lock AgentKey rows in ascending ID order AFTER deleting OAuthAuthCode and
    # BEFORE deleting AgentToken / IdempotencyRecord (canonical Company ->
    # OAuthAuthCode -> AgentKey ASC -> AgentToken -> IdempotencyRecord order,
    # matching revoke_oauth_client).
    locked_key_ids = list(
        await db.scalars(
            select(AgentKey.id)
            .where(AgentKey.company_id == company_id)
            .order_by(AgentKey.id.asc())
            .with_for_update()
        )
    )
    await db.execute(
        update(AgentKey)
        .where(AgentKey.company_id == company_id, AgentKey.revoked_at.is_(None))
        .values(
            revoked_at=now_closed,
            revoked_reason=AgentKeyStop.COMPANY_CLOSED,
            psd2_read_allowed=False,
            mottak_mail_read_allowed=False,
        )
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        delete(AgentToken).where(
            AgentToken.key_id.in_(select(AgentKey.id).where(AgentKey.company_id == company_id))
        )
    )
    await idempotency.purge_for_company(db, company_id)
    if locked_key_ids:
        await idempotency.purge_for_keys(db, key_ids=locked_key_ids)
    # Revoke active public document share links so closed books cannot be viewed
    # unauthenticated while locked away (pending OAuth codes cleared above).
    await db.execute(
        update(DocumentShareLink)
        .where(
            DocumentShareLink.company_id == company_id,
            DocumentShareLink.revoked_at.is_(None),
        )
        .values(revoked_at=now_closed)
    )
    # A request waiting for approval can never run now. Its row stays as the
    # record of what was asked, as on the erasure; its files and unexecuted
    # request payloads go (SEC-30).
    await db.execute(
        update(AgentApprovalFile)
        .where(
            AgentApprovalFile.approval_id.in_(
                select(AgentApproval.id).where(AgentApproval.company_id == company_id)
            )
        )
        .values(content=None)
    )
    await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.company_id == company_id,
            AgentApproval.status != AgentApprovalStatus.DONE,
        )
        .values(body=None, form=None)
    )
    # Everybody but the owners leaves. Delete non-owner CompanyMembership rows
    # FIRST (canonical lock order matching ``remove_member``), then unlink
    # Employee.user_id and clear non-owner project memberships, mutes, and
    # active clock-ins so reopening never inherits stale ex-member bindings.
    owner_ids = list(
        await db.scalars(
            select(CompanyMembership.user_id).where(
                CompanyMembership.company_id == company_id,
                CompanyMembership.role == OrganizationRole.OWNER,
            )
        )
    )
    await db.execute(
        delete(CompanyMembership).where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.role != OrganizationRole.OWNER,
        )
    )
    await db.flush()
    await db.execute(
        update(Employee)
        .where(
            Employee.company_id == company_id,
            Employee.user_id.is_not(None),
            Employee.user_id.not_in(owner_ids),
        )
        .values(user_id=None, updated_at=now_closed)
        .execution_options(synchronize_session="fetch")
    )
    for member_model in (ProjectMember, NotificationCompanyMute):
        await db.execute(
            delete(member_model).where(
                member_model.company_id == company_id, member_model.user_id.not_in(owner_ids)
            )
        )
    # A pending invitation is a way in, to books nobody may enter, so it goes.
    # An accepted one leads nowhere any more and stays as what it was: the
    # record of who let whom in.
    await db.execute(
        delete(OrganizationInvitation).where(
            OrganizationInvitation.company_id == company_id,
            OrganizationInvitation.accepted_at.is_(None),
        )
    )
    # The uploaded files of an import are a working copy, let go of after 14
    # days when somebody next reads the import. Nobody will read it now. The
    # stored objects go with the next daily sweep (saft.jobs.sweep), which
    # deletes whatever no row points at.
    await db.execute(
        update(SaftImportFile)
        .where(
            SaftImportFile.import_id.in_(
                select(SaftImport.id).where(SaftImport.company_id == company_id)
            ),
            SaftImportFile.content.is_not(None) | SaftImportFile.storage_key.is_not(None),
        )
        .values(content=None, storage_key=None)
    )
    await db.flush()
    return plan


async def list_closed(db: AsyncSession, *, user_id: int) -> list[Company]:
    """The deleted companies this person owns, soonest gone first.

    Owners only, and only their own: the membership is what is left of their
    access, and it is not a way to learn about anybody else's books.
    """
    rows = await db.scalars(
        select(Company)
        .join(CompanyMembership, CompanyMembership.company_id == Company.id)
        .where(
            CompanyMembership.user_id == user_id,
            CompanyMembership.role == OrganizationRole.OWNER,
            Company.closed_at.is_not(None),
        )
        .order_by(Company.retain_until, Company.name)
    )
    return list(rows)


async def get_closed(
    db: AsyncSession, *, company_id: int, user_id: int
) -> tuple[Company, CompanyMembership]:
    """A deleted company this person owns, or the same 404 as any other id.

    The one lookup of a company outside ``get_company_for_user``, and it keeps
    that function's rule: an id that does not exist, one the caller is not an
    owner of, and one that is not deleted all get one answer.
    """
    if company_id < 1 or company_id > _MAX_PG_INT32:
        raise CompanyNotFoundError("finner ikke selskapet")
    row = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id == company_id,
                CompanyMembership.user_id == user_id,
                CompanyMembership.role == OrganizationRole.OWNER,
                Company.closed_at.is_not(None),
            )
        )
    ).first()
    if row is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company, membership = row
    return company, membership


async def reopen_company(
    db: AsyncSession,
    company: Company,
    *,
    user_id: int | None = None,
    session: UserSession | None = None,
) -> Company:
    """Open deleted books again, as they were, for the owners still on them.

    Refused while new books for the same orgnr have been set up in this
    account since. A confirmed claim made elsewhere in the meantime does not
    stop it: a second confirmed claim on an orgnr is allowed (migration
    c3e7a1f95d20), and these books were confirmed through Altinn before they
    were deleted.

    What closing took is not given back: the colleagues re-join by
    invitation, keys are made anew, and access for agents and sharing with
    Myntos are switched on again by somebody who reads what they mean. Only the
    books return.
    """
    # Lock Organization -> Company (canonical order) so concurrent reopen/create
    # on the same orgnr serializes cleanly before checking uq_company_open_orgnr.
    await db.execute(
        select(Organization.id).where(Organization.id == company.organization_id).with_for_update()
    )
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.closed_at is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    if user_id is not None:
        # Re-verify owner membership, active account, and mandatory company 2FA
        # policy under Company FOR UPDATE so concurrent erasure, demotion, or
        # 2FA policy enablement cannot be bypassed (matching close_company).
        owner_row = (
            await db.execute(
                select(CompanyMembership, User)
                .join(User, User.id == CompanyMembership.user_id)
                .where(
                    CompanyMembership.company_id == locked.id,
                    CompanyMembership.user_id == user_id,
                    CompanyMembership.role == OrganizationRole.OWNER,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
                .execution_options(populate_existing=True)
            )
        ).first()
        if owner_row is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        _, actor_user = owner_row
        if session is not None:
            await _assert_fresh_company_2fa(
                db, company=locked, user=actor_user, session=session, action="gjenåpne selskapet"
            )
    if locked.retain_until is not None and locked.retain_until < today_in_norway():
        raise ReopenBlockedError(
            "oppbevaringsfristen for dette selskapet er utløpt, og selskapet kan ikke lenger "
            "gjenåpnes"
        )
    # New books for the same orgnr set up in this account since: two open sets
    # is what uq_company_open_orgnr forbids, and the person decides which goes.
    # Private-person books have ``orgnr = NULL`` and never collide on it.
    conflict_msg = (
        f"det er satt opp et nytt regnskap for {locked.orgnr} etter at dette ble slettet. "
        "Slett det nye først hvis du vil åpne dette igjen"
    )
    if locked.orgnr is not None:
        newer = await db.scalar(
            select(Company.id).where(
                Company.organization_id == locked.organization_id,
                Company.orgnr == locked.orgnr,
                Company.closed_at.is_(None),
                Company.id != locked.id,
            )
        )
        if newer is not None:
            raise ReopenBlockedError(conflict_msg)
    locked.closed_at = None
    locked.retain_until = None
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ReopenBlockedError(conflict_msg) from exc
    return locked


async def _stored_keys(db: AsyncSession, company_id: int) -> list[str]:
    """Every object in the document store that belongs to these books."""
    keys: list[str] = []
    # Direct company-scoped storage keys (bilag, bank statements, migrated docs,
    # reminders, payslips, A-melding A02/A03, extra invoice attachments, OCR,
    # archive, and Mottatt attachments / raw .eml originals).
    direct_cols: tuple[tuple[Any, Any], ...] = (
        (Attachment, Attachment.storage_key),
        (BankStatementFile, BankStatementFile.storage_key),
        (SkattemeldingAttachment, SkattemeldingAttachment.storage_key),
        (ImportedDocument, ImportedDocument.storage_key),
        (InvoiceReminder, InvoiceReminder.pdf_storage_key),
        (PayrollRunLine, PayrollRunLine.payslip_storage_key),
        (AmeldingSubmission, AmeldingSubmission.a02_xml_storage_key),
        (AmeldingSubmission, AmeldingSubmission.a03_storage_key),
        (InvoiceExtraAttachment, InvoiceExtraAttachment.storage_key),
        (OcrImportFile, OcrImportFile.storage_key),
        (CompanyDocument, CompanyDocument.storage_key),
        (IncomingMailDocument, IncomingMailDocument.storage_key),
        (IncomingMailDocument, IncomingMailDocument.raw_eml_storage_key),
    )
    for model, col in direct_cols:
        rows = await db.scalars(select(col).where(model.company_id == company_id, col.is_not(None)))
        keys.extend(k for k in rows if k)
    # Filing document tables hang off their filing row rather than company directly.
    filing_doc_tables: tuple[tuple[Any, Any, Any], ...] = (
        (MvaFilingDocument, MvaFiling, MvaFilingDocument.storage_key),
        (SkattemeldingFilingDocument, SkattemeldingFiling, SkattemeldingFilingDocument.storage_key),
        (AksjonaerFilingDocument, AksjonaerFiling, AksjonaerFilingDocument.storage_key),
        (AarsregnskapFilingDocument, AarsregnskapFiling, AarsregnskapFilingDocument.storage_key),
    )
    for doc_model, filing_model, key_col in filing_doc_tables:
        rows = await db.scalars(
            select(key_col)
            .join(filing_model, filing_model.id == doc_model.filing_id)
            .where(filing_model.company_id == company_id, key_col.is_not(None))
        )
        keys.extend(k for k in rows if k)
    logo_key = await db.scalar(
        select(Company.logo_storage_key).where(
            Company.id == company_id, Company.logo_storage_key.is_not(None)
        )
    )
    if logo_key:
        keys.append(logo_key)
    keys = list(dict.fromkeys(keys))
    # A thumbnail may or may not have been made; deleting one that was not is
    # nothing (DocumentStorage.delete).
    thumbnails = [thumbnail_key(key) for key in keys if KEY_PATTERN.match(key)]
    return keys + thumbnails


async def _delete_company_rows(db: AsyncSession, company_id: int, models: tuple[Any, ...]) -> None:
    for model in models:
        await db.execute(delete(model).where(model.company_id == company_id))


async def _delete_books(
    db: AsyncSession,
    company_id: int,
    *,
    _oauth_and_keys_locked: bool = False,
    _defer_idempotency_purge: bool = False,
) -> None:
    """Delete every row of these books, in an order no RESTRICT can stop.

    The company's foreign keys all cascade, but a few links inside the books
    are RESTRICT on purpose (an invoice's voucher, a voucher line's account,
    a party's balance account), so that nothing in the application can delete
    one half of a pair. One DELETE on the company would leave the order of the
    cascades to the database, and PostgreSQL checks RESTRICT at once. So the
    halves go explicitly, referrers first.
    """
    from myntos.auth import idempotency

    documents = SalesDocument.company_id == company_id
    # Reminders reference both the sales document and (when fee/interest was
    # booked) the ledger voucher via RESTRICT, so they go before either.
    await db.execute(delete(InvoiceReminder).where(InvoiceReminder.company_id == company_id))
    # A customer's payment names the invoice it paid on its 1500 line, and the
    # invoice names its own voucher: RESTRICT both ways, so neither the
    # invoices nor the vouchers could go first. The payment's link goes, then
    # the invoices, then every voucher with its lines.
    await db.execute(
        update(TransactionLine)
        .where(TransactionLine.settles_document_pk.in_(select(SalesDocument.id).where(documents)))
        .values(settles_document_pk=None)
    )
    # A kreditnota names the faktura it reverses, so kreditnotaer first.
    await db.execute(
        delete(SalesDocument).where(documents, SalesDocument.credits_document_pk.is_not(None))
    )
    await db.execute(delete(SalesDocument).where(documents))
    # Supplier prepayments, their applications, and offset credit notes reference
    # supplier invoices, parties, and KJOP vouchers via RESTRICT, so they go before
    # SupplierInvoice and Transaction.
    await _delete_company_rows(
        db,
        company_id,
        (SupplierCreditNoteApplication, SupplierPrepaymentApplication, SupplierPrepayment),
    )
    # Supplier invoice payments name the supplier invoice on their 2400 line,
    # and the supplier invoice names its purchase voucher (RESTRICT both ways).
    # Clear the payment link, delete supplier invoices, then delete vouchers.
    supplier_invoices = SupplierInvoice.company_id == company_id
    await db.execute(
        update(TransactionLine)
        .where(
            TransactionLine.settles_supplier_invoice_pk.in_(
                select(SupplierInvoice.id).where(supplier_invoices)
            )
        )
        .values(settles_supplier_invoice_pk=None)
    )
    await db.execute(delete(SupplierInvoice).where(supplier_invoices))
    # Payroll runs reference posted/reversed LONN vouchers via RESTRICT, and
    # payroll lines, variable lines, and NAV refund claims reference employees
    # via RESTRICT. Payment batches reference CompanyBankAccount via RESTRICT.
    # Clear payroll, A-melding, and payment batch tables in referrer-first order
    # before deleting vouchers.
    await _delete_company_rows(
        db,
        company_id,
        (
            AmeldingReconciliation,
            AmeldingSubmission,
            NavRefundClaim,
            FeriepengerAdjustment,
            PayrollVariableLine,
            PayrollRunBenefitLine,
            PayrollRunDeductionLine,
            PayrollRunLine,
            PayrollRun,
            Employment,
            Employee,
            PayrollSettings,
            PaymentBatch,
        ),
    )
    # Lines, their dimensions and attachments cascade from the voucher.
    await db.execute(
        delete(Transaction).where(
            Transaction.journal_id.in_(select(Journal.id).where(Journal.company_id == company_id))
        )
    )
    # Recurring templates, purchase orders, stock movements, and property leases
    # reference Party, Warehouse, or Product via RESTRICT, so they go before
    # Party / Company.
    await _delete_company_rows(
        db, company_id, (RecurringInvoice, PurchaseOrder, StockMovement, PropertyLease, Party)
    )
    organization_id = await db.scalar(
        select(Company.organization_id).where(Company.id == company_id)
    )
    # Canonical Company -> OAuthAuthCode -> AgentKey ASC -> AgentToken ->
    # IdempotencyRecord order before deleting the company row. Callers that
    # already cleared OAuthAuthCode and locked the full union of AgentKeys in
    # ascending order (erase_account) pass _oauth_and_keys_locked=True.
    locked_key_ids: list[int] = []
    if not _oauth_and_keys_locked:
        await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.company_id == company_id))
        locked_key_ids = list(
            await db.scalars(
                select(AgentKey.id)
                .where(AgentKey.company_id == company_id)
                .order_by(AgentKey.id.asc())
                .with_for_update()
            )
        )
    await db.execute(delete(Company).where(Company.id == company_id))
    if not _defer_idempotency_purge:
        await idempotency.purge_for_company(db, company_id)
        if locked_key_ids:
            await idempotency.purge_for_keys(db, key_ids=locked_key_ids)
    # An account left with nobody in it and nothing under it answered "whose
    # companies are these" and now answers nothing, as on the erasure. One
    # with members is somebody's account and stays.
    if organization_id is not None:
        members = await db.scalar(
            select(func.count())
            .select_from(OrganizationMembership)
            .where(OrganizationMembership.organization_id == organization_id)
        )
        companies = await db.scalar(
            select(func.count())
            .select_from(Company)
            .where(Company.organization_id == organization_id)
        )
        if not members and not companies:
            await db.execute(delete(Organization).where(Organization.id == organization_id))


async def _all_storage_keys(db: AsyncSession, company_id: int) -> list[str]:
    """Collect deduplicated core and plugin-owned storage keys for ``company_id``."""
    core = await _stored_keys(db, company_id)
    plugin = await ext.collect_company_storage_keys(db, company_id=company_id)
    return list(dict.fromkeys([*core, *plugin]))


async def purge_company_now(
    db: AsyncSession,
    company_id: int,
    *,
    _oauth_and_keys_locked: bool = False,
    _defer_idempotency_purge: bool = False,
) -> list[str]:
    """Permanently delete a company and return all storage keys to remove.

    Used for immediate deletion of empty companies and test companies (*testforetak*),
    both from :func:`close_company` and from GDPR account erasure. Collects core
    and plugin-owned storage blobs, invokes plugin close hooks, clears OAuth /
    sandbox / idempotency rows, and deletes every RESTRICT-linked bookkeeping
    table in referrer-first order via :func:`_delete_books`.
    """
    from myntos.auth.oauth_models import SandboxCompany

    storage_keys = await _all_storage_keys(db, company_id)
    await ext.on_company_close(db, company_id=company_id, now=utc_now())
    await db.execute(delete(SandboxCompany).where(SandboxCompany.company_id == company_id))
    await _delete_books(
        db,
        company_id,
        _oauth_and_keys_locked=_oauth_and_keys_locked,
        _defer_idempotency_purge=_defer_idempotency_purge,
    )
    return storage_keys


async def due_for_purge(db: AsyncSession, *, today: date | None = None) -> list[int]:
    """The deleted companies whose last day of retention is behind us."""
    today = today or today_in_norway()
    return list(
        await db.scalars(
            select(Company.id).where(
                Company.closed_at.is_not(None),
                Company.retain_until.is_not(None),
                Company.retain_until < today,
            )
        )
    )


async def purge_expired(
    db: AsyncSession, storage: DocumentStorage, *, today: date | None = None
) -> list[int]:
    """Delete, for good, deleted companies whose retention has run out.

    Locks ``Organization -> Company FOR UPDATE`` and re-verifies ``closed_at``
    and ``retain_until < today`` before deleting rows and committing each
    company in its own transaction. Stored objects are deleted strictly after
    the DB commit so a failed DB deletion never destroys bilag for books that
    still exist and external R2 HTTP never runs under ``Company FOR UPDATE``.

    Commits, unlike the rest of this module: it is called by the daily job in
    :mod:`myntos.main`, not by a request.
    """
    from myntos.domain.identity import pitr_ledger

    cutoff = today or today_in_norway()
    purged: list[int] = []
    for company_id in await due_for_purge(db, today=cutoff):
        try:
            # Lock Organization -> Company (canonical order) and re-verify the
            # company is STILL closed and past retention so concurrent
            # reopen_company can neither deadlock nor lose R2 bilag or books.
            org_id = await db.scalar(
                select(Company.organization_id).where(Company.id == company_id)
            )
            if org_id is None:
                await db.rollback()
                continue
            await db.execute(
                select(Organization.id).where(Organization.id == org_id).with_for_update()
            )
            locked = await db.scalar(
                select(Company)
                .where(Company.id == company_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if (
                locked is None
                or locked.closed_at is None
                or locked.retain_until is None
                or locked.retain_until >= cutoff
            ):
                await db.rollback()
                continue
            keys = await _all_storage_keys(db, company_id)
            # Commit DB book deletion FIRST while holding Company FOR UPDATE so
            # failed R2 deletion can never leave reopenable books with missing
            # bilag, and zero external R2 HTTP runs under Company FOR UPDATE.
            await _delete_books(db, company_id)
            if locked in db:
                db.expunge(locked)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception("Failed to purge expired closed company %s", company_id)
            continue
        # Record the tiny PITR erasure ledger marker immediately after commit,
        # BEFORE deleting potentially thousands of R2 objects, so a mid-loop
        # restart or cancellation never leaves a committed purge unrecorded.
        await pitr_ledger.record_company_purge(company_id=company_id, storage=storage)
        await _delete_storage_objects(
            storage, keys, company_id=company_id, phase="expired company purge"
        )
        logger.warning("Purged company %s: deleted from Myntos and past its retention", company_id)
        purged.append(company_id)
    return purged
