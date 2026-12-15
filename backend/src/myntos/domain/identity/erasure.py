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

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.aarsregnskap.models import AarsregnskapDraft, AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling, ShareClass, ShareEvent
from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient, SandboxCompany
from myntos.auth.passkey_models import (
    CompanySecurityPolicy,
    PasskeyChallenge,
    PasskeyCredential,
)
from myntos.core.clock import utc_now
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetOpening,
)
from myntos.domain.arsoppgjor.landbruk_models import FarmCount, FarmTaxCard, FarmWithdrawal
from myntos.domain.arsoppgjor.models import FinancialYearEvent
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
    AttesteringStep,
)
from myntos.domain.avtaler.models import CompanyContract, ControlChecklist
from myntos.domain.bank.models import (
    BankLineVoucherMatch,
    BankRule,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankOnboarding,
    BankPaymentFeeAgreement,
    BankPaymentInstruction,
    BankVoucherSplitLine,
    OcrImportFile,
    PaymentBatch,
)
from myntos.domain.bilag.models import Attachment
from myntos.domain.budsjett.models import Budget
from myntos.domain.byraa.models import (
    AmlKycCheck,
    ClientChecklist,
    ClientChecklistItem,
    EngagementLetter,
    VoucherComment,
)
from myntos.domain.crm.models import CrmActivity, CrmDeal
from myntos.domain.data_sharing.models import DataSharingChoice, DataSharingLevel
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.models import InvoiceReminder, RecurringInvoice, SalesDocument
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
from myntos.domain.konsern.models import (
    AdvancedTaxSchedule,
    CompanyGroup,
    IntercompanyElimination,
)

# Models only, never services, for the reason identity.service gives for
# importing Company: whether an account may go is a question about which books
# still point at it, so this module has to be able to name those tables.
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    DividendDecision,
    DividendPayout,
)
from myntos.domain.lager.models import PurchaseOrder, StockMovement
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    AccountOpeningBalance,
    Company,
    Journal,
    Party,
    PartyOpeningBalance,
    PeriodLock,
    PeriodLockEvent,
    Transaction,
)
from myntos.domain.leverandor.models import (
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import (
    Employee,
    FeriepengerAdjustment,
    NavRefundClaim,
    PayrollRun,
    PayrollSettings,
)
from myntos.domain.mottak.autopost_models import AutopostSettings, SupplierCodingRule
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.domain.mva.models import MvaFiling, MvaFilingElsewhere
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.domain.periodisering.models import AccrualSchedule
from myntos.domain.reise.models import TravelClaim
from myntos.domain.skatt_ekstra.models import (
    CustomsDeclaration,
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
from myntos.domain.verdipapirer.models import FormueValuation, OwnedSecurity
from myntos.domain.webhooks.models import WebhookEndpoint
from myntos.saft.models import ImportedDocument, SaftImport
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingGrunnlag,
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


async def has_books(db: AsyncSession, company_id: int) -> bool:
    """Whether anything has been entered in these books that must be kept.

    Broad on purpose. A voucher and a bilag are the obvious ones; an issued or
    even a draft salgsdokument, an MVA or skattemelding filing, a party, an opening balance, an
    imported bank statement and a closed year are also somebody's bookkeeping,
    and deleting books that held any of them would need a judgement about which
    ones mattered. A company with none of
    them holds only what setup seeded (the chart, the VAT codes, the register
    snapshot, bank accounts), which nobody is obliged to keep.

    Deleting a company asks the same question (myntos.domain.identity.closure),
    because it is the same question: whether there is anything to keep.
    """
    checks = (
        exists().where(Journal.company_id == company_id, Transaction.journal_id == Journal.id),
        exists().where(Attachment.company_id == company_id),
        exists().where(SalesDocument.company_id == company_id),
        exists().where(SupplierInvoice.company_id == company_id),
        exists().where(SupplierPrepayment.company_id == company_id),
        exists().where(MvaFiling.company_id == company_id),
        exists().where(SkattemeldingFiling.company_id == company_id),
        exists().where(Party.company_id == company_id),
        exists().where(
            Account.company_id == company_id, AccountOpeningBalance.account_id == Account.id
        ),
        exists().where(Party.company_id == company_id, PartyOpeningBalance.party_id == Party.id),
        # An imported bank statement is archived primary documentation, and a
        # closed or reopened year or locked period is a record of what was done to the books.
        exists().where(BankStatementFile.company_id == company_id),
        exists().where(FinancialYearEvent.company_id == company_id),
        exists().where(PeriodLockEvent.company_id == company_id),
        # Received EHF invoices and emailed bilag are archived primary documentation (§ 13).
        exists().where(PeppolIncomingDocument.company_id == company_id),
        exists().where(IncomingMailDocument.company_id == company_id),
        # Aksjeeierbok (aksjeloven § 4-5) and RF-1086 filings are statutory company records.
        exists().where(ShareClass.company_id == company_id),
        exists().where(AksjonaerFiling.company_id == company_id),
        # Annual accounts (regnskapsloven § 3-1) and RR-0002 filings are statutory records.
        exists().where(AarsregnskapDraft.company_id == company_id),
        exists().where(AarsregnskapFiling.company_id == company_id),
        exists().where(SkattemeldingGrunnlag.company_id == company_id),
        # Accrual schedules document planned and posted periodisering allocations.
        exists().where(AccrualSchedule.company_id == company_id),
        # Recurring invoice templates reference a customer party and billing terms.
        exists().where(RecurringInvoice.company_id == company_id),
        # Travel claims, employee outlays and ENK kjørebok are primary expense documentation (§ 13).
        exists().where(TravelClaim.company_id == company_id),
        # Purchase and expense approval requests are part of internal financial control history.
        exists().where(AttesteringRequest.company_id == company_id),
        # Payroll employees, runs, and A-melding filings are statutory records (§ 13).
        exists().where(Employee.company_id == company_id),
        exists().where(PayrollRun.company_id == company_id),
        exists().where(NavRefundClaim.company_id == company_id),
        exists().where(FeriepengerAdjustment.company_id == company_id),
        exists().where(AmeldingSubmission.company_id == company_id),
        # Registered company loans, loan events, and AS dividend decisions/payouts.
        exists().where(CompanyLoan.company_id == company_id),
        exists().where(CompanyLoanEvent.company_id == company_id),
        exists().where(DividendDecision.company_id == company_id),
        exists().where(DividendPayout.company_id == company_id),
        # Payment batches, OCR/camt.054 files, migrated documents, and tax attachments (§ 13).
        exists().where(PaymentBatch.company_id == company_id),
        exists().where(OcrImportFile.company_id == company_id),
        exists().where(ImportedDocument.company_id == company_id),
        exists().where(SkattemeldingAttachment.company_id == company_id),
    )
    for check in checks:
        if await db.scalar(select(check)):
            return True
    return False


async def is_named_by_records(db: AsyncSession, user_id: int) -> bool:
    """Whether anything the books keep still points at this account.

    Across every company, not only the ones the person is on today: somebody
    removed from a client's books last year still entered the vouchers they
    entered, and those still need their name. Shared with
    :mod:`myntos.domain.identity.pruning` so tombstone expiry asks the exact
    same question erasure does.
    """
    checks = (
        exists().where(Transaction.created_by_user_id == user_id),
        exists().where(SupplierInvoice.created_by_user_id == user_id),
        exists().where(SupplierPrepayment.created_by_user_id == user_id),
        exists().where(SupplierPrepaymentApplication.created_by_user_id == user_id),
        exists().where(Attachment.uploaded_by_user_id == user_id),
        exists().where(
            or_(MvaFiling.created_by_user_id == user_id, MvaFiling.submitted_by_user_id == user_id)
        ),
        exists().where(
            or_(
                SkattemeldingFiling.created_by_user_id == user_id,
                SkattemeldingFiling.submitted_by_user_id == user_id,
            )
        ),
        # Who took back a «sendt fra et annet program» statement: the term's
        # history is who said it was filed elsewhere and who changed their mind.
        exists().where(MvaFilingElsewhere.withdrawn_by_user_id == user_id),
        # The confirmation of who a company belongs to is what its filings rest
        # on, so whoever made it is part of that record too.
        exists().where(Company.verified_by_user_id == user_id),
        # Who imported a bank statement, who agreed that a voucher explains a
        # movement, and who closed or reopened a year: each is part of the
        # audit trail, and SET NULL on deletion would leave it saying nobody.
        exists().where(BankStatementFile.uploaded_by_user_id == user_id),
        exists().where(BankStatementLine.matched_by_user_id == user_id),
        exists().where(BankLineVoucherMatch.matched_by_user_id == user_id),
        exists().where(FixedAssetAccountingEvent.created_by_user_id == user_id),
        exists().where(FinancialYearEvent.user_id == user_id),
        exists().where(PeriodLockEvent.user_id == user_id),
        exists().where(
            or_(
                PeriodLock.locked_by_user_id == user_id,
                PeriodLock.unlocked_by_user_id == user_id,
            )
        ),
        # Who chose a næringsspesifikasjon post: the skattemelding is filed from
        # it, and an account regrouped by "nobody" is one an auditor cannot ask
        # about.
        exists().where(AccountGrouping.chosen_by_user_id == user_id),
        # Who let Myntos use a company's books: Myntos keeps what it was given
        # on the strength of that choice, and has to be able to say who made
        # it. Choosing nothing is not part of that record.
        exists().where(
            DataSharingChoice.chosen_by_user_id == user_id,
            DataSharingChoice.level != DataSharingLevel.NONE.value,
        ),
        # Who recorded a shareholder event or filed RF-1086 to Skatteetaten.
        exists().where(ShareEvent.created_by_user_id == user_id),
        exists().where(AksjonaerFiling.submitted_by_user_id == user_id),
        # Who updated annual accounts drafts or prepared/signed RR-0002 filings.
        exists().where(AarsregnskapDraft.updated_by_user_id == user_id),
        exists().where(SkattemeldingGrunnlag.updated_by_user_id == user_id),
        exists().where(
            or_(
                AarsregnskapFiling.created_by_user_id == user_id,
                AarsregnskapFiling.signed_by_user_id == user_id,
            )
        ),
        # Who created an accrual schedule (periodiseringsplan).
        exists().where(AccrualSchedule.created_by_user_id == user_id),
        # Who issued a payment reminder, purring, or inkassovarsel (§ 13 archive).
        exists().where(InvoiceReminder.created_by_user_id == user_id),
        # Who created or approved a travel claim, outlay report, or ENK kjørebok.
        exists().where(
            or_(
                TravelClaim.created_by_user_id == user_id,
                TravelClaim.approved_by_user_id == user_id,
            )
        ),
        # Who submitted, approved, or rejected a purchase/expense approval request (attestering).
        exists().where(AttesteringRequest.requested_by_user_id == user_id),
        exists().where(AttesteringStep.actor_user_id == user_id),
        # Who created, posted, or reversed a payroll run, or submitted an A-melding.
        exists().where(
            or_(
                PayrollRun.created_by_user_id == user_id,
                PayrollRun.posted_by_user_id == user_id,
                PayrollRun.reversed_by_user_id == user_id,
            )
        ),
        exists().where(NavRefundClaim.created_by_user_id == user_id),
        exists().where(FeriepengerAdjustment.created_by_user_id == user_id),
        exists().where(
            or_(
                AmeldingSubmission.created_by_user_id == user_id,
                AmeldingSubmission.submitted_by_user_id == user_id,
                AmeldingSubmission.withdrawn_by_user_id == user_id,
            )
        ),
        # Who registered a loan, posted a loan event, or recorded/paid out an AS dividend.
        exists().where(CompanyLoan.created_by_user_id == user_id),
        exists().where(CompanyLoanEvent.created_by_user_id == user_id),
        exists().where(DividendDecision.created_by_user_id == user_id),
        exists().where(DividendPayout.created_by_user_id == user_id),
        # Fixed asset register, agricultural tax/count records, securities/wealth valuations,
        # SAF-T migration records, imported primary documents, and tax attachments (SEC-30).
        exists().where(FixedAsset.created_by_user_id == user_id),
        exists().where(FixedAssetOpening.created_by_user_id == user_id),
        exists().where(FarmCount.created_by_user_id == user_id),
        exists().where(FarmWithdrawal.created_by_user_id == user_id),
        exists().where(FarmTaxCard.updated_by_user_id == user_id),
        exists().where(OwnedSecurity.created_by_user_id == user_id),
        exists().where(FormueValuation.created_by_user_id == user_id),
        exists().where(ImportedDocument.kept_by_user_id == user_id),
        exists().where(
            or_(
                SaftImport.created_by_user_id == user_id,
                SaftImport.posted_by_user_id == user_id,
            )
        ),
        exists().where(SkattemeldingAttachment.created_by_user_id == user_id),
    )
    for check in checks:
        if await db.scalar(select(check)):
            return True
    return False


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
    keeps_name = await _is_named_by_records(db, user.id)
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


async def erase_account(
    db: AsyncSession,
    user: User,
    *,
    storage: DocumentStorage | None = None,
) -> ErasurePlan:
    """Delete ``user``'s personal data, keeping only what the books must.

    Re-plans rather than trusting a plan the caller holds: membership can
    change between the confirmation page and the button, and the refusal has to
    be about the state the deletion would actually act on.
    """
    from myntos.auth import idempotency

    plan = await plan_erasure(db, user)
    if plan.blocked:
        raise ErasureBlockedError(_refusal(plan))

    # Anything the request already changed (the session's sliding window, at
    # least) is written now, while the rows still exist. Otherwise the commit
    # at the end would try to update a session deleted below and fail on it.
    await db.flush()
    user_id = user.id

    # Books nobody else is on and nothing was entered in. Collect any uploaded
    # logos or extra attachments before cascade deletion so R2 objects are not
    # orphaned (SEC-30), and purge any cached idempotency responses.
    empty = [o.company_id for o in plan.companies if o.fate is CompanyFate.DELETED]
    orphan_storage_keys: list[str] = []
    if empty:
        logo_keys = [
            k
            for k in await db.scalars(
                select(Company.logo_storage_key).where(
                    Company.id.in_(empty), Company.logo_storage_key.is_not(None)
                )
            )
            if k
        ]
        extra_keys = list(
            await db.scalars(
                select(InvoiceExtraAttachment.storage_key).where(
                    InvoiceExtraAttachment.company_id.in_(empty)
                )
            )
        )
        # The document archive does not make books (has_books): a company with
        # nothing in it but a few uploaded papers is deleted at once, and so
        # are the papers' files.
        archive_keys = list(
            await db.scalars(
                select(CompanyDocument.storage_key).where(CompanyDocument.company_id.in_(empty))
            )
        )
        orphan_storage_keys = list(dict.fromkeys(logo_keys + extra_keys + archive_keys))
        for cid in empty:
            await idempotency.purge_for_company(db, cid)
        await db.execute(delete(Company).where(Company.id.in_(empty)))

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

    # Recurring invoice templates, commercial quotes, bank rules, time tracking
    # records, and webhook endpoints are operational configuration rather than
    # statutory history: detach user attribution on erasure (including for
    # tombstones where ON DELETE SET NULL would not run).
    await db.execute(
        update(RecurringInvoice)
        .where(RecurringInvoice.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    await db.execute(
        update(Quote).where(Quote.created_by_user_id == user_id).values(created_by_user_id=None)
    )
    await db.execute(
        update(BankRule)
        .where(BankRule.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    await db.execute(
        update(Project).where(Project.created_by_user_id == user_id).values(created_by_user_id=None)
    )
    await db.execute(update(TimeEntry).where(TimeEntry.user_id == user_id).values(user_id=None))
    await db.execute(
        update(ProjectRebillExpense)
        .where(ProjectRebillExpense.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    await db.execute(
        update(WebhookEndpoint)
        .where(WebhookEndpoint.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    # Payroll settings and A07 reconciliation snapshots carry operational actor
    # attribution rather than statutory voucher authorship; detach on erasure.
    await db.execute(
        update(PayrollSettings)
        .where(PayrollSettings.updated_by_user_id == user_id)
        .values(updated_by_user_id=None)
    )
    await db.execute(
        update(AmeldingReconciliation)
        .where(AmeldingReconciliation.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    # Approval rules are mutable operational configuration: detach rule creator
    # and designated approver on erasure without triggering a tombstone (approval
    # requests and steps retain their actors above).
    await db.execute(
        update(AttesteringRule)
        .where(AttesteringRule.created_by_user_id == user_id)
        .values(created_by_user_id=None)
    )
    await db.execute(
        update(AttesteringRule)
        .where(AttesteringRule.approver_user_id == user_id)
        .values(approver_user_id=None)
    )
    # Wave 5 & 6 operational/HR/absence/payment/portal actor FKs: detach cleanly
    # on erasure (including tombstones where ON DELETE SET NULL would not fire).
    for model_cls, fk_col in (
        (PaymentBatch, PaymentBatch.created_by_user_id),
        (PaymentBatch, PaymentBatch.approved_by_user_id),
        (PaymentBatch, PaymentBatch.second_approved_by_user_id),
        (PaymentBatch, PaymentBatch.exported_by_user_id),
        (BankConsent, BankConsent.created_by_user_id),
        (BankOnboarding, BankOnboarding.created_by_user_id),
        (BankPaymentFeeAgreement, BankPaymentFeeAgreement.accepted_by_user_id),
        (BankPaymentInstruction, BankPaymentInstruction.created_by_user_id),
        (OcrImportFile, OcrImportFile.uploaded_by_user_id),
        (OcrImportFile, OcrImportFile.settled_by_user_id),
        (BankVoucherSplitLine, BankVoucherSplitLine.matched_by_user_id),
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
        (InntektsmeldingDraft, InntektsmeldingDraft.submitted_by_user_id),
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
        (AmlKycCheck, AmlKycCheck.reviewed_by_user_id),
        (EngagementLetter, EngagementLetter.created_by_user_id),
        (ClientChecklist, ClientChecklist.created_by_user_id),
        (ClientChecklistItem, ClientChecklistItem.completed_by_user_id),
        (VoucherComment, VoucherComment.author_user_id),
        (VoucherComment, VoucherComment.resolved_by_user_id),
        (CompanySecurityPolicy, CompanySecurityPolicy.updated_by_user_id),
        (OAuthClient, OAuthClient.created_by_user_id),
        (SandboxCompany, SandboxCompany.created_by_user_id),
        (CustomsDeclaration, CustomsDeclaration.created_by_user_id),
        (LiquidationCase, LiquidationCase.updated_by_user_id),
        (LineQuantity, LineQuantity.created_by_user_id),
        (PurchaseOrder, PurchaseOrder.created_by_user_id),
        (StockMovement, StockMovement.created_by_user_id),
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
        (SkattemeldingGrunnlag, SkattemeldingGrunnlag.updated_by_user_id),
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
    user.deleted_at = utc_now()
