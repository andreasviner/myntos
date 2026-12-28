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

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import delete, func, or_, select, update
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
from myntos.domain.identity.errors import ErasureBlockedError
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
from myntos.skattemelding.models import (
    SkattemeldingValidationJob,
)
from myntos.storage.base import DocumentStorage

# The address a tombstone is left with. ``.invalid`` is reserved (RFC 2606), so
# it can never be delivered to, and pydantic's EmailStr refuses it, so nobody
# can register it ahead of us and make an erasure collide on the unique index.
# The id makes it unique; the original address is freed for a new signup.
TOMBSTONE_EMAIL = "deleted-{id}@erased.invalid"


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
    owners, members = (
        await db.execute(
            select(
                func.count().filter(CompanyMembership.role == OrganizationRole.OWNER),
                func.count(),
            ).where(CompanyMembership.company_id == membership.company_id)
        )
    ).one()
    if owners > 1:
        return CompanyFate.LEAVES
    if members > 1:
        return CompanyFate.BLOCKS_MEMBERS
    if getattr(company, "is_test", False):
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


async def strip_personal_data(db: AsyncSession, user: User) -> list[int]:
    """Delete ``user``'s personal credentials, sessions, identities, and memberships.

    Shared by :func:`erase_account` and :mod:`myntos.domain.identity.pitr_scrub`
    so a PITR restore scrub clears the exact same set of personal tables and
    operational actor FKs as live GDPR erasure. Returns the organization IDs
    whose memberships were removed so the caller can settle empty or
    placeholder-named organizations.
    """
    from myntos.auth import idempotency

    user_id = user.id
    # Purge cached idempotency responses created by this user across all companies (SEC-30).
    await idempotency.purge_for_user(db, user_id=user_id)

    # Invitations addressed to this person, pending or taken up. The address is
    # theirs, and the access it led to is going anyway. Invitations they *sent*
    # stay: each was given on behalf of a company to somebody else, and that
    # person's way in is not the sender's to withdraw by leaving. The link to
    # the sender is cut on the pending ones, so a stranger opening the link is
    # not told the name of somebody who has left.
    await db.execute(
        delete(OrganizationInvitation).where(
            or_(
                OrganizationInvitation.email == normalise_email(user.email),
                OrganizationInvitation.accepted_by_user_id == user_id,
            )
        )
    )
    await db.execute(
        update(OrganizationInvitation)
        .where(
            OrganizationInvitation.invited_by_user_id == user_id,
            OrganizationInvitation.accepted_at.is_(None),
        )
        .values(invited_by_user_id=None)
    )

    # Every key the person made stops, and its tokens go. The key rows stay,
    # with the name the person gave them and nothing that identifies a device,
    # because a voucher registered through a key says which one, and that is
    # part of the books' record. On an account deleted outright the rows go
    # with it by cascade, and no voucher can be pointing at them: one made
    # through a key names the key's person too, who would be a tombstone.
    await db.execute(
        update(AgentKey)
        .where(AgentKey.user_id == user_id, AgentKey.revoked_at.is_(None))
        .values(revoked_at=utc_now(), revoked_reason=AgentKeyStop.ACCOUNT_DELETED)
    )
    await db.execute(
        update(AgentKey).where(AgentKey.user_id == user_id).values(last_used_client=None)
    )
    await db.execute(
        delete(AgentToken).where(
            AgentToken.key_id.in_(select(AgentKey.id).where(AgentKey.user_id == user_id))
        )
    )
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

    # Let installed plugins erase personal records and detach operational actor FKs.
    await ext.on_user_erasure(db, user_id=user_id)

    # Operational configuration, quotes, rules, time tracking, approvals, HR,
    # payment, portal, and transient actor FKs: detach cleanly on erasure
    # (including tombstones where ON DELETE SET NULL would not fire).
    for model_cls, fk_col in (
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
    ):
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
        # WebAuthn passkeys, challenges and ephemeral OAuth 2.1 authorization codes
        # belong strictly to the person and must be gone on tombstones too.
        (PasskeyChallenge, PasskeyChallenge.user_id),
        (PasskeyCredential, PasskeyCredential.user_id),
        (OAuthAuthCode, OAuthAuthCode.user_id),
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
        (CompanyMembership, CompanyMembership.user_id),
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

    plan = await plan_erasure(db, user)
    if plan.blocked:
        raise ErasureBlockedError(_refusal(plan))

    # Anything the request already changed (the session's sliding window, at
    # least) is written now, while the rows still exist. Otherwise the commit
    # at the end would try to update a session deleted below and fail on it.
    await db.flush()
    user_id = user.id

    # Books nobody else is on that delete immediately: empty real companies
    # and practice test companies (exempt from bokføringsloven § 13). Purge
    # through closure.purge_company_now so RESTRICT FKs on populated test books
    # and plugin-owned storage blobs are cleaned up without error or orphans.
    empty = [o.company_id for o in plan.companies if o.fate is CompanyFate.DELETED]
    orphan_storage_keys: list[str] = []
    if empty:
        from myntos.domain.identity import closure

        collected: list[str] = []
        for cid in empty:
            collected.extend(await closure.purge_company_now(db, cid))
        orphan_storage_keys = list(dict.fromkeys(collected))
        # Re-evaluate tombstone need now that deleted test companies (and any
        # practice vouchers authored in them) are gone, so users who only tried
        # a test company get full erasure without a false statutory tombstone.
        keeps_name = await _is_named_by_records(db, user_id)
        plan = ErasurePlan(companies=plan.companies, keeps_name=keeps_name)

    organization_ids = await strip_personal_data(db, user)
    await _settle_organizations(db, organization_ids)

    if plan.keeps_name:
        _leave_tombstone(user)
    else:
        await db.execute(delete(User).where(User.id == user_id))
        db.expunge(user)
    await db.flush()
    if storage is not None:
        for key in orphan_storage_keys:
            await storage.delete(key)
    if record_ledger:
        for cid in empty:
            pitr_ledger.schedule_company_purge(db, company_id=cid, storage=storage)
        pitr_ledger.schedule_user_erasure(
            db, user_id=user_id, keeps_name=plan.keeps_name, storage=storage
        )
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
    for organization_id in organization_ids:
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
            select(Organization).where(Organization.id == organization_id)
        )
        if organization is not None and organization.name_is_placeholder:
            # The slug was made from the same name, so it goes too. Through
            # _unique_slug, because "konto-12" is also what a person who named
            # their account "Konto 12" would have.
            organization.name = f"Konto {organization_id}"
            organization.slug = await _unique_slug(db, organization.name)


def _leave_tombstone(user: User) -> None:
    """Strip ``user`` down to what the books need: the id and the name."""
    user.email = TOMBSTONE_EMAIL.format(id=user.id)
    user.email_verified_at = None
    user.password_hash = None
    user.is_active = False
    user.last_login_at = None
    user.failed_login_attempts = 0
    user.locked_until = None
    user.hide_agent_invite_warning = False
    user.hide_psd2_payment_fee_confirm = False
    user.mottak_direct_account = False
    user.favorite_nav_paths = None
    user.deleted_at = utc_now()
