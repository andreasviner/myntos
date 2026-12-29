"""Deleting an account (GDPR art. 17) without deleting anybody's books.

Two laws pull in opposite directions here, and the line between them is the
whole design. The reasoning is written out in docs/gdpr.md; the short version:

- **The person is theirs to erase.** Credentials, linked Google, Microsoft
  and BankID identities, the ID-porten link and its fødselsnummer, the government login
  attempts that carry a pid and a sealed token, every session with its IP and
  user agent, every membership, and every invitation addressed to them.
- **The books are the company's to keep.** A posted voucher, a bilag, an
  MVA-melding: bokføringsloven § 13 makes the company keep them for five years,
  and art. 17(3)(b) exempts exactly that. Part of what the company must keep is
  *who registered each entry*; that is what ``created_by_user_id`` and the SAF-T
  ``SourceID`` built from it are for.

So the account row has two possible ends. When nothing the books keep points at
it, it is deleted outright. When something does, it stays as a **tombstone**:
the same id (so every voucher, bilag and SAF-T file keeps naming the same
person), the name (so the register can still say who), and nothing else. No
address, no password, no identities, no way in. Pseudonymising the name instead
("Slettet bruker 41") was considered and rejected: it would satisfy the letter
of keeping an actor while defeating its purpose, because the company could no
longer answer an auditor asking who booked an entry, and the books are the
company's record, not ours to make less true.

Erasure is refused, rather than half-done, while the person is the last owner
of open books that somebody still needs: books other people work in (they would be
left with no owner, which nothing else in Myntos allows either), or books with
anything entered in them (they must stay readable for five years, and only an
owner can hand them on). Books with nothing in them and nobody else on them are
deleted with the account, because there is nothing to keep and an orphaned
confirmed claim on an orgnr would stop its real owner setting up books. Books
an owner already deleted from Myntos (myntos.domain.identity.closure) block
nothing: they are kept until their retention ends whoever owns them, and the
owner decided what happens to them when they deleted the company.

Like the rest of the identity domain this module does not commit. Proving that
the owner is at the keyboard comes first, and lives in
:func:`myntos.domain.identity.service.confirm_identity` because the switch to
BankID asks the same question; that function is the one that does commit, so a
wrong password is counted even though the request then fails.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.amelding.models import AmeldingReconciliation
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient, SandboxCompany
from myntos.auth.passkey_models import (
    CompanySecurityPolicy,
    PasskeyChallenge,
    PasskeyCredential,
)
from myntos.core.clock import utc_now
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.attestering.models import (
    AttesteringRule,
)
from myntos.domain.avtaler.models import CompanyContract, ControlChecklist
from myntos.domain.bank.models import (
    BankRule,
)
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankOnboarding,
    BankPaymentFeeAgreement,
)
from myntos.domain.budsjett.models import Budget
from myntos.domain.byraa.models import (
    ClientChecklist,
    ClientChecklistItem,
    EngagementLetter,
    VoucherComment,
)
from myntos.domain.crm.models import CrmActivity, CrmDeal
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.models import RecurringInvoice
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentEmailLog,
    DocumentShareLink,
    InvoiceExtraAttachment,
)
from myntos.domain.firmakort.models import CardTransaction, CorporateCard
from myntos.domain.forening.models import DonorGift
from myntos.domain.fravaer.models import (
    AbsenceRecord,
    InntektsmeldingDraft,
    VacationEntitlement,
)
from myntos.domain.frister.models import CompanyCalendarFeed
from myntos.domain.hr.models import (
    HrChecklistItem,
    HrContract,
    HrEmployeeProfile,
)
from myntos.domain.identity._erasure_checks import (
    has_books as has_books,
)
from myntos.domain.identity._erasure_checks import (
    is_named_by_records as is_named_by_records,
)
from myntos.domain.identity.errors import CompanyClosureBlockedError, ErasureBlockedError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyStop,
    AgentToken,
    BiometricDevice,
    BiometricLoginChallenge,
    CompanyMembership,
    GovernmentLoginAttempt,
    OAuthLoginAttempt,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    OrganizationRole,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserGovernmentIdentity,
    UserIdentity,
    UserRecoveryCode,
    UserSession,
    UserTotp,
)
from myntos.domain.identity.service import _unique_slug, normalise_email
from myntos.domain.klima.models import ClimateActivityOverride
from myntos.domain.koblinger.models import (
    CommerceConnection,
    CommerceEvent,
    CommerceOAuthAttempt,
)
from myntos.domain.konsern.models import (
    AdvancedTaxSchedule,
    CompanyGroup,
    IntercompanyElimination,
)

# Models only, never services, for the reason identity.service gives for
# importing Company: whether an account may go is a question about which books
# still point at it, so this module has to be able to name those tables.
from myntos.domain.lager.models import PurchaseOrder, StockMovement
from myntos.domain.ledger.models import (
    Company,
)
from myntos.domain.lonn.models import (
    Employee,
    PayrollSettings,
)
from myntos.domain.mottak.autopost_models import AutopostSettings, SupplierCodingRule
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.skatt_ekstra.models import (
    LineQuantity,
    LiquidationCase,
)
from myntos.domain.tilbud.models import Quote
from myntos.domain.timer.models import (
    ActiveClockIn,
    EmployeeTimeSettings,
    Project,
    ProjectMember,
    ProjectMilestoneInvoice,
    ProjectRebillExpense,
    TimeEntry,
    TimesheetPeriod,
)
from myntos.domain.vaktplan.models import (
    ResourceAllocation,
    ShiftSwapRequest,
    WorkShift,
)
from myntos.domain.webhooks.models import WebhookEndpoint
from myntos.saft.models import ImportStatus, SaftImport
from myntos.skattemelding.models import (
    SkattemeldingValidationJob,
)
from myntos.storage.base import DocumentStorage

# The address a tombstone is left with. ``.invalid`` is reserved (RFC 2606), so
# it can never be delivered to, and pydantic's EmailStr refuses it, so nobody
# can register it ahead of us and make an erasure collide on the unique index.
# The id makes it unique; the original address is freed for a new signup.
TOMBSTONE_EMAIL = "deleted-{id}@erased.invalid"


# Operational configuration, quotes, rules, time tracking, approvals, HR,
# payment, portal, and transient actor FKs detached cleanly on erasure
# (including tombstones where ON DELETE SET NULL would not fire). Shared with
# :mod:`myntos.domain.identity.pitr_scrub` so PITR dirty-tombstone detection
# stays in exact parity with :func:`strip_personal_data`.
_DETACHED_USER_FKS: tuple[tuple[type[Any], Any], ...] = (
    (RecurringInvoice, RecurringInvoice.created_by_user_id),
    (Quote, Quote.created_by_user_id),
    (BankRule, BankRule.created_by_user_id),
    (Project, Project.created_by_user_id),
    (TimeEntry, TimeEntry.user_id),
    (ProjectRebillExpense, ProjectRebillExpense.created_by_user_id),
    (WebhookEndpoint, WebhookEndpoint.created_by_user_id),
    (PayrollSettings, PayrollSettings.updated_by_user_id),
    (AmeldingReconciliation, AmeldingReconciliation.created_by_user_id),
    (AttesteringRule, AttesteringRule.created_by_user_id),
    (AttesteringRule, AttesteringRule.approver_user_id),
    # PaymentBatch, BankPaymentInstruction, and OcrImportFile actor FKs are
    # statutory § 13 primary documentation attribution and trigger a tombstone.
    (BankConsent, BankConsent.created_by_user_id),
    (BankOnboarding, BankOnboarding.created_by_user_id),
    (BankPaymentFeeAgreement, BankPaymentFeeAgreement.accepted_by_user_id),
    # BankVoucherSplitLine and BankLineTransferPair reconciliation attribution
    # triggers a tombstone alongside BankStatementLine / BankLineVoucherMatch.
    (EmployeeTimeSettings, EmployeeTimeSettings.updated_by_user_id),
    (ActiveClockIn, ActiveClockIn.user_id),
    (TimesheetPeriod, TimesheetPeriod.user_id),
    (TimesheetPeriod, TimesheetPeriod.submitted_by_user_id),
    (TimesheetPeriod, TimesheetPeriod.approved_by_user_id),
    (ProjectMilestoneInvoice, ProjectMilestoneInvoice.created_by_user_id),
    (VacationEntitlement, VacationEntitlement.updated_by_user_id),
    (AbsenceRecord, AbsenceRecord.requested_by_user_id),
    (AbsenceRecord, AbsenceRecord.approved_by_user_id),
    (InntektsmeldingDraft, InntektsmeldingDraft.created_by_user_id),
    # InntektsmeldingDraft.submitted_by_user_id is statutory NAV filing attribution
    # and triggers a tombstone rather than being detached here.
    (Employee, Employee.user_id),
    (HrEmployeeProfile, HrEmployeeProfile.updated_by_user_id),
    (HrContract, HrContract.created_by_user_id),
    (HrChecklistItem, HrChecklistItem.completed_by_user_id),
    (DocumentShareLink, DocumentShareLink.created_by_user_id),
    (DocumentEmailLog, DocumentEmailLog.sent_by_user_id),
    (InvoiceExtraAttachment, InvoiceExtraAttachment.uploaded_by_user_id),
    (AutoPurringPlan, AutoPurringPlan.updated_by_user_id),
    # Wave 7-9 operational actor FKs: detach cleanly on erasure.
    (CorporateCard, CorporateCard.created_by_user_id),
    (CardTransaction, CardTransaction.created_by_user_id),
    (AutopostSettings, AutopostSettings.updated_by_user_id),
    (SupplierCodingRule, SupplierCodingRule.created_by_user_id),
    # AmlKycCheck.reviewed_by_user_id is statutory AML/KYC attribution
    # (hvitvaskingsloven § 30) and triggers a tombstone.
    (EngagementLetter, EngagementLetter.created_by_user_id),
    (ClientChecklist, ClientChecklist.created_by_user_id),
    (ClientChecklistItem, ClientChecklistItem.completed_by_user_id),
    (VoucherComment, VoucherComment.author_user_id),
    (VoucherComment, VoucherComment.resolved_by_user_id),
    (CompanySecurityPolicy, CompanySecurityPolicy.updated_by_user_id),
    (OAuthClient, OAuthClient.created_by_user_id),
    (SandboxCompany, SandboxCompany.created_by_user_id),
    # CustomsDeclaration.created_by_user_id is statutory § 13 import-VAT
    # documentation attribution and triggers a tombstone.
    (LiquidationCase, LiquidationCase.updated_by_user_id),
    (LineQuantity, LineQuantity.created_by_user_id),
    (PurchaseOrder, PurchaseOrder.created_by_user_id),
    (StockMovement, StockMovement.created_by_user_id),
    # StockCount is statutory § 6-1 documentation and triggers a tombstone above
    # rather than being detached here.
    (CrmDeal, CrmDeal.owner_user_id),
    (CrmActivity, CrmActivity.created_by_user_id),
    (WorkShift, WorkShift.created_by_user_id),
    (ShiftSwapRequest, ShiftSwapRequest.decided_by_user_id),
    (ResourceAllocation, ResourceAllocation.created_by_user_id),
    (CompanyGroup, CompanyGroup.created_by_user_id),
    (IntercompanyElimination, IntercompanyElimination.created_by_user_id),
    (AdvancedTaxSchedule, AdvancedTaxSchedule.updated_by_user_id),
    (DonorGift, DonorGift.created_by_user_id),
    (CompanyContract, CompanyContract.created_by_user_id),
    # Who filed a paper in the document archive: the company's filing
    # cabinet, not a record the books must keep, so no tombstone.
    (CompanyDocument, CompanyDocument.uploaded_by_user_id),
    (ControlChecklist, ControlChecklist.created_by_user_id),
    (ClimateActivityOverride, ClimateActivityOverride.created_by_user_id),
    # Remaining operational, budget, calendar, and transient actor FKs (SEC-30).
    (CompanySystemUser, CompanySystemUser.requested_by_user_id),
    (Budget, Budget.created_by_user_id),
    (CompanyCalendarFeed, CompanyCalendarFeed.created_by_user_id),
    (AgentApproval, AgentApproval.decided_by_user_id),
    (SkattemeldingValidationJob, SkattemeldingValidationJob.created_by_user_id),
    # SkattemeldingGrunnlag.updated_by_user_id is statutory tax basis attribution
    # (like AarsregnskapDraft.updated_by_user_id) and triggers a tombstone above
    # rather than being detached here.
    (CommerceConnection, CommerceConnection.created_by_user_id),
    (CommerceEvent, CommerceEvent.booked_by_user_id),
)


class CompanyFate(StrEnum):
    """What deleting the account does to one set of books the person is on."""

    # Their membership goes; the books carry on with the people still on them.
    LEAVES = "leaves"
    # Nothing entered and nobody else on them: deleted with the account.
    DELETED = "deleted"
    # Already deleted from Myntos and kept until its retention ends. The
    # membership goes, and with it the last way to open the books again.
    CLOSED = "closed"
    # They are the last owner, and somebody still needs the books.
    BLOCKS_MEMBERS = "blocks_members"
    BLOCKS_BOOKS = "blocks_books"


@dataclass(frozen=True)
class CompanyOutcome:
    company_id: int
    company_name: str
    fate: CompanyFate

    @property
    def blocks(self) -> bool:
        return self.fate in (CompanyFate.BLOCKS_MEMBERS, CompanyFate.BLOCKS_BOOKS)


@dataclass(frozen=True)
class ErasurePlan:
    """What deleting this account would do, worked out before doing any of it.

    The same value answers the confirmation page and gates the deletion, so the
    page can never promise an outcome the deletion would not deliver.
    """

    companies: list[CompanyOutcome]
    # True when retained records name this person, so the row stays as a
    # tombstone with their name on it rather than disappearing.
    keeps_name: bool

    @property
    def blocked(self) -> bool:
        return any(outcome.blocks for outcome in self.companies)


# Kept under the original private name so callers and tests that import it keep working.
_is_named_by_records = is_named_by_records


async def plan_erasure(db: AsyncSession, user: User) -> ErasurePlan:
    """Work out what deleting ``user`` would do, without doing it."""
    rows = await db.execute(
        select(CompanyMembership, Company)
        .join(Company, Company.id == CompanyMembership.company_id)
        .where(CompanyMembership.user_id == user.id)
        .order_by(Company.name, Company.id)
        .execution_options(populate_existing=True)
    )
    outcomes: list[CompanyOutcome] = []
    for membership, company in rows.tuples():
        outcomes.append(
            CompanyOutcome(
                company_id=company.id,
                company_name=company.name,
                fate=await _fate(db, membership, company),
            )
        )
    deleted_company_ids = frozenset(
        outcome.company_id for outcome in outcomes if outcome.fate is CompanyFate.DELETED
    )
    keeps_name = await _is_named_by_records(db, user.id, exclude_company_ids=deleted_company_ids)
    return ErasurePlan(companies=outcomes, keeps_name=keeps_name)


async def _fate(db: AsyncSession, membership: CompanyMembership, company: Company) -> CompanyFate:
    if company.closed_at is not None:
        return CompanyFate.CLOSED
    if membership.role != OrganizationRole.OWNER:
        return CompanyFate.LEAVES
    # Count *other* owners/members against live User rows (matching
    # ``count_company_owners``): a deactivated (``is_active=False``) or
    # soft-deleted owner cannot satisfy the last-owner invariant, while a
    # deactivated owner being erased does not falsely block when another active
    # owner remains.
    other_active_owners, other_active_members, other_non_deleted_members = (
        await db.execute(
            select(
                func.count().filter(
                    CompanyMembership.role == OrganizationRole.OWNER,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                ),
                func.count().filter(
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                ),
                func.count().filter(User.deleted_at.is_(None)),
            )
            .select_from(CompanyMembership)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.company_id == membership.company_id,
                CompanyMembership.user_id != membership.user_id,
            )
        )
    ).one()
    if other_active_owners > 0:
        return CompanyFate.LEAVES
    if other_active_members > 0:
        return CompanyFate.BLOCKS_MEMBERS
    is_test = bool(getattr(company, "is_test", False))
    if other_non_deleted_members > 0:
        # Only deactivated non-deleted account(s) remain alongside this owner:
        # for books with entries, ask to invite a replacement owner (or close);
        # for empty/test books, block rather than silently deleting a company
        # another non-deleted user still holds a membership on.
        if (not is_test) and await has_books(db, membership.company_id):
            return CompanyFate.BLOCKS_BOOKS
        return CompanyFate.BLOCKS_MEMBERS
    if is_test:
        return CompanyFate.DELETED
    if await has_books(db, membership.company_id):
        return CompanyFate.BLOCKS_BOOKS
    return CompanyFate.DELETED


def _refusal(plan: ErasurePlan) -> str:
    """The prose the refusal carries: each company, and what to do about it."""
    sentences = []
    for outcome in plan.companies:
        if outcome.fate is CompanyFate.BLOCKS_MEMBERS:
            sentences.append(
                f"Du er eneste eier av {outcome.company_name}, og andre har tilgang til "
                "regnskapet. Gjør en av dem til eier først."
            )
        elif outcome.fate is CompanyFate.BLOCKS_BOOKS:
            sentences.append(
                f"Du er eneste eier av {outcome.company_name}, og regnskapet har bilag som "
                "skal oppbevares i fem år. Inviter den som skal ta over regnskapet som eier "
                "først."
            )
    return " ".join(sentences)


async def strip_personal_data(
    db: AsyncSession,
    user: User,
    *,
    _oauth_clients_locked: bool = False,
    _oauth_and_keys_prepared: bool = False,
    _plugins_erased: bool = False,
    extra_idempotency_company_ids: tuple[int, ...] = (),
    extra_idempotency_key_ids: tuple[int, ...] = (),
) -> list[int]:
    """Delete ``user``'s personal credentials, sessions, identities, and memberships.

    Shared by :func:`erase_account` and :mod:`myntos.domain.identity.pitr_scrub`
    so a PITR restore scrub clears the exact same set of personal tables and
    operational actor FKs as live GDPR erasure. Returns the organization IDs
    whose memberships were removed so the caller can settle empty or
    placeholder-named organizations.
    """
    from myntos.auth import idempotency

    user_id = user.id

    if not _oauth_and_keys_prepared:
        # Detach OAuthClient BEFORE OAuthAuthCode -> AgentKey -> AgentToken ->
        # IdempotencyRecord (canonical lock order matching authorize_oauth,
        # exchange_oauth_code, and revoke_oauth_client). When called from
        # erase_account, OAuthClient rows owned by user_id were already locked in
        # ascending ID order before Organization / Company; locking here covers
        # standalone callers (pitr_scrub) without risking AB-BA inversion.
        if not _oauth_clients_locked:
            await db.execute(
                select(OAuthClient.id)
                .where(OAuthClient.created_by_user_id == user_id)
                .order_by(OAuthClient.id.asc())
                .with_for_update()
            )
        await db.execute(
            update(OAuthClient)
            .where(OAuthClient.created_by_user_id == user_id)
            .values(created_by_user_id=None)
        )

        # Delete pending OAuth 2.1 authorization codes BEFORE locking/revoking
        # AgentKey (canonical OAuthClient -> Company -> OAuthAuthCode -> AgentKey
        # -> AgentToken -> IdempotencyRecord order).
        await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user_id))

        # Every key the person made stops, and its tokens go. Lock AgentKey rows in
        # ascending ID order first (matching revoke_oauth_client) so concurrent
        # OAuth client revocation and erasure never AB-BA deadlock on multiple keys.
        # The key rows stay, with the name the person gave them and nothing that
        # identifies a device, because a voucher registered through a key says
        # which one, and that is part of the books' record. On an account deleted
        # outright the rows go with it by cascade, and no voucher can be pointing
        # at them: one made through a key names the key's person too, who would be
        # a tombstone.
        await db.execute(
            select(AgentKey.id)
            .where(AgentKey.user_id == user_id)
            .order_by(AgentKey.id.asc())
            .with_for_update()
        )
    await db.execute(
        update(AgentKey)
        .where(AgentKey.user_id == user_id, AgentKey.revoked_at.is_(None))
        .values(
            revoked_at=utc_now(),
            revoked_reason=AgentKeyStop.ACCOUNT_DELETED,
            psd2_read_allowed=False,
            mottak_mail_read_allowed=False,
        )
    )
    await db.execute(
        update(AgentKey)
        .where(AgentKey.user_id == user_id)
        .values(
            last_used_client=None,
            psd2_read_allowed=False,
            mottak_mail_read_allowed=False,
        )
    )
    await db.execute(
        delete(AgentToken).where(
            AgentToken.key_id.in_(select(AgentKey.id).where(AgentKey.user_id == user_id))
        )
    )
    # Purge cached idempotency responses AFTER AgentKey / AgentToken so
    # canonical AgentKey -> AgentToken -> IdempotencyRecord lock order matches
    # revoke_oauth_client (SEC-30), including keys and company scopes purged
    # earlier in erase_account.
    await idempotency.purge_for_user(db, user_id=user_id)
    if extra_idempotency_key_ids:
        await idempotency.purge_for_keys(db, key_ids=extra_idempotency_key_ids)
    for extra_cid in extra_idempotency_company_ids:
        await idempotency.purge_for_company(db, extra_cid)
    # What those keys were waiting to have approved can never run now, so the
    # files and unexecuted request payloads sent with it go too (SEC-30). The
    # requests stay as a record of what was asked, like the keys; a request that
    # ran left its files in the bilag archive, which is where the books keep them.
    user_key_ids = select(AgentKey.id).where(AgentKey.user_id == user_id)
    await db.execute(
        update(AgentApprovalFile)
        .where(
            AgentApprovalFile.approval_id.in_(
                select(AgentApproval.id).where(AgentApproval.key_id.in_(user_key_ids))
            )
        )
        .values(content=None)
    )
    await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.key_id.in_(user_key_ids),
            AgentApproval.status != AgentApprovalStatus.DONE,
        )
        .values(body=None, form=None)
    )

    # Invitations addressed to this person, pending or taken up. The address is
    # theirs, and the access it led to is going anyway. Invitations they *sent*
    # stay when the sender was still authorized to grant them on open books:
    # each was given on behalf of a company to somebody else, and the link to
    # the sender is cut on pending ones so a stranger opening the link is not
    # told the name of somebody who has left. Pending invitations sent by a
    # deactivated, removed, or demoted user (already rejected by
    # ``_inviter_can_still_grant``) are deleted rather than detached so clearing
    # ``invited_by_user_id`` (or ``ON DELETE SET NULL``) never resurrects them.
    await db.execute(
        delete(OrganizationInvitation).where(
            or_(
                OrganizationInvitation.email == normalise_email(user.email),
                OrganizationInvitation.accepted_by_user_id == user_id,
            )
        )
    )
    await _settle_sent_invitations(db, user)

    # Let installed plugins erase personal records and detach operational actor FKs
    # while UserIdentity rows are still present for trial/allowance snapshotting.
    if not _plugins_erased:
        await ext.on_user_erasure(db, user_id=user_id)

    # Delete CompanyMembership rows FIRST (and flush) BEFORE detaching
    # operational FKs such as Employee.user_id, matching the canonical
    # CompanyMembership -> Employee lock order in link_employee_user,
    # remove_member, and closure.close_company so concurrent employee linking
    # cannot AB-BA deadlock or re-bind a tombstoned user.
    await db.execute(delete(CompanyMembership).where(CompanyMembership.user_id == user_id))
    await db.flush()

    # Detach operational actor FKs cleanly on erasure (including tombstones
    # where ON DELETE SET NULL would not fire). OAuthClient was already
    # detached above in canonical lock order.
    for model_cls, fk_col in _DETACHED_USER_FKS:
        if model_cls is OAuthClient:
            continue
        await db.execute(update(model_cls).where(fk_col == user_id).values({fk_col.key: None}))

    # Everything that is the person rather than the books. Sessions go
    # entirely, not merely revoked: "when was I logged out, and from where" is
    # a question only the person could ask, and the person is leaving.
    for table, column in (
        (UserSession, UserSession.user_id),
        # Confirmation and reset links carry the address they were sent to. The
        # foreign key cascades, but a tombstone keeps the user row, so without
        # this the old address would outlive the account in the token table.
        (UserEmailToken, UserEmailToken.user_id),
        # Two-factor secrets, recovery codes and in-flight login challenges are
        # purely credentials of the person and must be gone on tombstones too.
        (TotpLoginChallenge, TotpLoginChallenge.user_id),
        (UserRecoveryCode, UserRecoveryCode.user_id),
        (UserTotp, UserTotp.user_id),
        # Enrolled mobile biometric device keys and in-flight login challenges
        # belong strictly to the person and must be gone on tombstones too.
        (BiometricLoginChallenge, BiometricLoginChallenge.user_id),
        (BiometricDevice, BiometricDevice.user_id),
        # Mobile push device tokens, per-user notification preferences, company
        # mutes, and delivery logs belong strictly to the person.
        (PushDevice, PushDevice.user_id),
        (NotificationPreference, NotificationPreference.user_id),
        (NotificationCompanyMute, NotificationCompanyMute.user_id),
        (NotificationDeliveryLog, NotificationDeliveryLog.user_id),
        # WebAuthn passkeys and challenges belong strictly to the person and
        # must be gone on tombstones too (OAuthAuthCode was already deleted above).
        (PasskeyChallenge, PasskeyChallenge.user_id),
        (PasskeyCredential, PasskeyCredential.user_id),
        # Every provider alike, BankID included: the row is the person's way
        # in, and for BankID it is also the broker's pseudonym for them.
        (UserIdentity, UserIdentity.user_id),
        # A link to a provider started from /konto/ and never finished still
        # names the account. Cascades on a deleted row, but not on a tombstone.
        (OAuthLoginAttempt, OAuthLoginAttempt.user_id),
        (CommerceOAuthAttempt, CommerceOAuthAttempt.user_id),
        (UserGovernmentIdentity, UserGovernmentIdentity.user_id),
        (GovernmentLoginAttempt, GovernmentLoginAttempt.user_id),
        (ProjectMember, ProjectMember.user_id),
    ):
        await db.execute(delete(table).where(column == user_id))

    organization_ids = list(
        await db.scalars(
            select(OrganizationMembership.organization_id).where(
                OrganizationMembership.user_id == user_id
            )
        )
    )
    await db.execute(
        delete(OrganizationMembership).where(OrganizationMembership.user_id == user_id)
    )
    return organization_ids


async def erase_account(
    db: AsyncSession,
    user: User,
    *,
    storage: DocumentStorage | None = None,
    record_ledger: bool = True,
) -> ErasurePlan:
    """Delete ``user``'s personal data, keeping only what the books must.

    Re-plans rather than trusting a plan the caller holds: membership can
    change between the confirmation page and the button, and the refusal has to
    be about the state the deletion would actually act on.
    """
    from myntos.domain.identity import pitr_ledger

    # Lock User -> OAuthClient ASC -> Organization ASC -> Company ASC (canonical
    # order matching oauth.register_oauth_client, authorize_oauth,
    # exchange_oauth_code, revoke_oauth_client, and closure.py) BEFORE planning
    # erasure so concurrent OAuth flows, erasure, reopen, company creation, or
    # bookings serialize without AB-BA deadlocks.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or locked_user.deleted_at is not None:
        from myntos.domain.identity.errors import AccountDisabledError

        raise AccountDisabledError("kontoen er deaktivert")

    # Lock OAuthClient rows created by this user in ascending ID order BEFORE
    # Organization / Company locks. User FOR UPDATE already blocks
    # register_oauth_client from creating new rows for locked_user.id, so the
    # later UPDATE in strip_personal_data acquires zero new OAuthClient locks.
    await db.execute(
        select(OAuthClient.id)
        .where(OAuthClient.created_by_user_id == locked_user.id)
        .order_by(OAuthClient.id.asc())
        .with_for_update()
    )

    locked_org_ids: set[int] = set()
    for _ in range(3):
        org_member_ids = set(
            await db.scalars(
                select(OrganizationMembership.organization_id).where(
                    OrganizationMembership.user_id == locked_user.id
                )
            )
        )
        member_company_rows = (
            await db.execute(
                select(Company.id, Company.organization_id)
                .join(CompanyMembership, CompanyMembership.company_id == Company.id)
                .where(CompanyMembership.user_id == locked_user.id)
            )
        ).all()
        needed_org_ids = org_member_ids | {int(oid) for _, oid in member_company_rows}
        if needed_org_ids <= locked_org_ids:
            break
        # Lock every newly discovered Organization in ascending order before any Company lock.
        to_lock_orgs = sorted(needed_org_ids - locked_org_ids)
        await db.execute(
            select(Organization.id)
            .where(Organization.id.in_(to_lock_orgs))
            .order_by(Organization.id.asc())
            .with_for_update()
        )
        locked_org_ids |= needed_org_ids

    member_company_ids = sorted(
        set(
            await db.scalars(
                select(CompanyMembership.company_id).where(
                    CompanyMembership.user_id == locked_user.id
                )
            )
        )
    )
    locked_companies_by_id: dict[int, Company] = {}
    if member_company_ids:
        locked_rows = list(
            await db.scalars(
                select(Company)
                .where(Company.id.in_(member_company_ids))
                .order_by(Company.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        locked_companies_by_id = {c.id: c for c in locked_rows}

    plan = await plan_erasure(db, locked_user)
    if plan.blocked:
        raise ErasureBlockedError(_refusal(plan))

    # Books nobody else is on that delete immediately: empty real companies
    # and practice test companies (exempt from bokføringsloven § 13). Validate
    # in-flight SAF-T imports BEFORE mutating anything or calling plugin hooks.
    empty = sorted(o.company_id for o in plan.companies if o.fate is CompanyFate.DELETED)
    if empty:
        busy = await db.scalar(
            select(SaftImport.id).where(
                SaftImport.company_id.in_(empty),
                SaftImport.status.in_((ImportStatus.READING.value, ImportStatus.POSTING.value)),
            )
        )
        if busy is not None:
            raise CompanyClosureBlockedError(
                "en SAF-T-innlesing leses eller føres akkurat nå. Vent til den er ferdig, "
                "og prøv igjen"
            )

    # Anything the request already changed (the session's sliding window, at
    # least) is written now, while the rows still exist. Otherwise the commit
    # at the end would try to update a session deleted below and fail on it.
    await db.flush()
    user_id = locked_user.id

    # Invoke plugin erasure hooks BEFORE purging empty/test companies so trial
    # and allowance snapshots still observe company-scoped plugin rows (such as
    # legacy KiSubscription rows) as well as UserIdentity before cascade delete.
    await ext.on_user_erasure(db, user_id=user_id)

    orphan_storage_keys: list[str] = []
    ob_cancel_batches: list[tuple[int, list[tuple[str, str, str]]]] = []
    empty_locked_key_ids: list[int] = []
    if empty:
        # Enforce canonical OAuthClient -> OAuthAuthCode -> AgentKey (ASC) ->
        # AgentToken -> IdempotencyRecord lock order across BOTH the erased
        # user and every company about to be purged, preventing AB-BA deadlocks
        # with concurrent OAuth client revocation across multiple companies.
        await db.execute(
            update(OAuthClient)
            .where(OAuthClient.created_by_user_id == user_id)
            .values(created_by_user_id=None)
        )
        await db.execute(
            delete(OAuthAuthCode).where(
                or_(OAuthAuthCode.user_id == user_id, OAuthAuthCode.company_id.in_(empty))
            )
        )
        all_locked_key_ids = list(
            await db.scalars(
                select(AgentKey.id)
                .where(or_(AgentKey.user_id == user_id, AgentKey.company_id.in_(empty)))
                .order_by(AgentKey.id.asc())
                .with_for_update()
            )
        )
        empty_locked_key_ids = all_locked_key_ids

        from myntos.domain.identity import closure
        from myntos.integrations import open_banking

        collected: list[str] = []
        for cid in empty:
            comp_row = locked_companies_by_id.get(cid)
            if comp_row is not None and not getattr(comp_row, "is_test", False):
                targets = await open_banking.collect_company_subscription_targets(db, cid)
                if targets:
                    ob_cancel_batches.append((cid, targets))
            collected.extend(
                await closure.purge_company_now(
                    db,
                    cid,
                    _oauth_and_keys_locked=True,
                    _defer_idempotency_purge=True,
                )
            )
            if comp_row is not None and comp_row in db:
                db.expunge(comp_row)
        orphan_storage_keys = list(dict.fromkeys(collected))
        # Re-evaluate tombstone need now that deleted test companies (and any
        # practice vouchers authored in them) are gone, so users who only tried
        # a test company get full erasure without a false statutory tombstone.
        keeps_name = await _is_named_by_records(db, user_id)
        plan = ErasurePlan(companies=plan.companies, keeps_name=keeps_name)

    organization_ids = await strip_personal_data(
        db,
        locked_user,
        _oauth_clients_locked=True,
        _oauth_and_keys_prepared=bool(empty),
        _plugins_erased=True,
        extra_idempotency_company_ids=tuple(empty),
        extra_idempotency_key_ids=tuple(empty_locked_key_ids),
    )
    await _settle_organizations(db, organization_ids)

    if plan.keeps_name:
        _leave_tombstone(locked_user)
    else:
        await db.execute(delete(User).where(User.id == user_id))
        if locked_user in db:
            db.expunge(locked_user)
        if user is not locked_user and user in db:
            db.expunge(user)
    await db.flush()
    # Queue GDPR PITR ledger markers FIRST post-commit (before slow external
    # Open Banking cancellations and multi-object R2 blob deletions) so a crash
    # or timeout during external I/O never leaves a committed erasure unrecorded.
    if record_ledger:
        for cid in empty:
            pitr_ledger.schedule_company_purge(db, company_id=cid, storage=storage)
        pitr_ledger.schedule_user_erasure(
            db, user_id=user_id, keeps_name=plan.keeps_name, storage=storage
        )
    if ob_cancel_batches:
        from myntos.integrations import open_banking as ob_mod

        batches_copy = tuple((cid, list(targets)) for cid, targets in ob_cancel_batches)

        async def _cancel_ob_subs() -> None:
            for cid, targets in batches_copy:
                await ob_mod.cancel_subscription_targets(targets, company_id=cid)

        pitr_ledger.schedule_post_commit(db, _cancel_ob_subs)
    if storage is not None and orphan_storage_keys:
        bound_storage = storage
        keys_to_delete = tuple(orphan_storage_keys)

        async def _delete_erasure_blobs() -> None:
            for key in keys_to_delete:
                try:
                    await bound_storage.delete(key)
                except Exception:
                    logging.getLogger(__name__).error(
                        "Failed to delete R2 object after account erasure"
                    )

        pitr_ledger.schedule_post_commit(db, _delete_erasure_blobs)
    return plan


async def _settle_organizations(db: AsyncSession, organization_ids: list[int]) -> None:
    """Tidy the accounts the person belonged to, now that they do not.

    An account with no members and no companies is deleted: it answered "whose
    companies are these", and the answer is now nobody's and nothing. One that
    still holds companies stays, because those companies have owners of their
    own; its placeholder name was made from this person's name at signup
    ("Kari Nordmann (privat)"), so that is replaced. A name somebody chose is
    left alone, because nothing here knows whose it is.
    """
    for organization_id in sorted(set(organization_ids)):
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
            continue
        organization = await db.scalar(
            select(Organization)
            .where(Organization.id == organization_id)
            .execution_options(populate_existing=True)
        )
        if organization is not None and organization.name_is_placeholder:
            # The slug was made from the same name, so it goes too. Through
            # _unique_slug with a savepoint retry, because a concurrent signup
            # for "Konto 12" can race on the unique slug index. Clear
            # name_is_placeholder so a later erasure never re-slugifies it again.
            replacement_name = f"Konto {organization_id}"
            for _ in range(6):
                candidate_slug = await _unique_slug(db, replacement_name)
                try:
                    async with db.begin_nested():
                        organization.name = replacement_name
                        organization.slug = candidate_slug
                        organization.name_is_placeholder = False
                        await db.flush()
                    break
                except IntegrityError:
                    continue
            else:
                raise RuntimeError("could not find a free organization slug")


async def _settle_sent_invitations(db: AsyncSession, user: User) -> None:
    """Detach authorized pending invitations and delete dead/unauthorized ones.

    ``_inviter_can_still_grant`` treats ``invited_by_user_id IS NULL`` as valid
    so GDPR erasure preserves invitations from a departing authorized member;
    deleting invites a live user cannot currently grant prevents resurrection.
    """
    pending = list(
        await db.scalars(
            select(OrganizationInvitation).where(
                OrganizationInvitation.invited_by_user_id == user.id,
                OrganizationInvitation.accepted_at.is_(None),
            )
        )
    )
    if not pending:
        return
    if user.deleted_at is not None:
        await db.execute(
            update(OrganizationInvitation)
            .where(OrganizationInvitation.id.in_([inv.id for inv in pending]))
            .values(invited_by_user_id=None)
        )
        return

    from myntos.domain.identity.access import require_can_grant_role
    from myntos.domain.identity.errors import PermissionDeniedError

    open_roles: dict[int, OrganizationRole] = {}
    if user.is_active:
        rows = (
            await db.execute(
                select(CompanyMembership.company_id, CompanyMembership.role)
                .join(Company, Company.id == CompanyMembership.company_id)
                .where(CompanyMembership.user_id == user.id, Company.closed_at.is_(None))
            )
        ).all()
        open_roles = {int(cid): role for cid, role in rows}

    keep_ids: list[int] = []
    delete_ids: list[int] = []
    for inv in pending:
        role = open_roles.get(inv.company_id) if inv.company_id is not None else None
        try:
            if role is None:
                raise PermissionDeniedError("missing membership")
            require_can_grant_role(role, inv.role)
        except PermissionDeniedError:
            delete_ids.append(inv.id)
        else:
            keep_ids.append(inv.id)
    if delete_ids:
        await db.execute(
            delete(OrganizationInvitation).where(OrganizationInvitation.id.in_(delete_ids))
        )
    if keep_ids:
        await db.execute(
            update(OrganizationInvitation)
            .where(OrganizationInvitation.id.in_(keep_ids))
            .values(invited_by_user_id=None)
        )


def _leave_tombstone(user: User) -> None:
    """Strip ``user`` down to what the books need: the id and the name."""
    user.email = TOMBSTONE_EMAIL.format(id=user.id)
    user.email_verified_at = None
    user.preferred_language = "nb"
    user.password_hash = None
    user.is_active = False
    user.last_login_at = None
    user.failed_login_attempts = 0
    user.locked_until = None
    user.hide_agent_invite_warning = False
    user.hide_psd2_payment_fee_confirm = False
    user.mottak_direct_account = False
    user.favorite_nav_paths = None
    user.deleted_at = user.deleted_at or utc_now()
